# -*- coding: utf-8 -*-
"""liblanguage grammar proofreader and native spell checker for LibreOffice.

Implements com.sun.star.linguistic2.XProofreader and
com.sun.star.linguistic2.XSpellChecker, calling the native liblanguage C
library through its ctypes bindings (liblanguage.py) bundled next to this
module.  Each proofreading callback checks one sentence range with
liblanguage's single-sentence entry point and reports UTF-16 based error spans
relative to the whole paragraph.  The spell checker exposes liblanguage's
bundled dictionaries.  German, Galician and Danish need libhunspell in the
system; without it they are not offered for spelling.

Supported languages are those with a language pack, either inside the extension
under data/<code>/ (language.llpack bundles produced with ll-data) or downloaded into the user's profile from the options page
(ll_languages.py, ll_options.py).  There are packs for English, Portuguese, German and Catalan with their
regional variants, Spanish, Galician, French, Italian, Romanian, Danish, Slovak,
Asturian and Breton.  Errors are coloured via the
LineColor property (red for
spelling/diacritics, blue for typography/punctuation, orange for grammar) and
errors overlapping field/footnote markers passed in aProperties are skipped.
The check uses liblanguage's CheckOptions(include_spelling=False,
max_suggestions=10): Writer already spell-checks with Hunspell, so the
synthetic spelling rule is neither run nor returned.  The user chooses the
other rules in the options page (ll_rules.py, ll_rules_page.py).

Environment:
    LIBLANGUAGE_LO_LOG=/path/to/file  append debug/exception logs to a file.
"""

from __future__ import annotations

import bisect
import os
import sys
import threading
import traceback
from collections import OrderedDict

import uno
import unohelper

from com.sun.star.lang import (
    EventObject,
    Locale,
    XServiceDisplayName,
    XServiceInfo,
    XServiceName,
)
from com.sun.star.linguistic2 import (
    LinguServiceEvent,
    SpellFailure,
    XLinguServiceEventBroadcaster,
    XProofreader,
    XSetSpellAlternatives,
    XSpellAlternatives,
    XSpellChecker,
)
from com.sun.star.linguistic2.LinguServiceEventFlags import PROOFREAD_AGAIN

IMPL_NAME = "org.liblanguage.LibreOfficeProofreader"
SERVICE_NAME = "com.sun.star.linguistic2.Proofreader"
IMPL_NAME_SPELL = "org.liblanguage.LibreOfficeSpellChecker"
SERVICE_NAME_SPELL = "com.sun.star.linguistic2.SpellChecker"
DISPLAY_NAMES = {"en": "Offline Grammar Checker", "es": "Corrector gramatical sin conexión"}

HERE = os.path.dirname(os.path.abspath(__file__))
LIBRARY_PATH = os.path.join(HERE, "liblanguage_native.so")
DATA_ROOT = os.path.join(HERE, "data")

if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import liblanguage as _ll
except Exception:  # pragma: no cover - report at call time via _log
    _ll = None

import ll_languages
import ll_options
import ll_rules

# Common region variants advertised to LibreOffice / Tools > Options >
# Language Settings > Writing Aids.  The set of languages itself comes from
# the installed packs (see _refresh_languages); hasLocale() accepts any
# country/region.
_LANGUAGE_REGIONS = {
    "es": (
        "ES", "MX", "AR", "CO", "CL", "PE", "VE", "US", "UY", "PY", "EC",
        "BO", "CR", "CU", "DO", "GT", "HN", "NI", "PA", "PR", "SV",
    ),
    "fr": ("FR", "BE", "CA", "CH", "LU", "MC"),
    "gl": ("ES",),
    "it": ("IT", "CH", "SM", "VA"),
    "da": ("DK", "GL"),
    "sk": ("SK",),
    "en": ("US", "GB", "AU", "CA", "NZ", "IE", "ZA", "IN", "SG"),
    "ro": ("RO", "MD"),
    "ast": ("ES",),
    "br": ("FR",),
    "pt": ("PT", "BR", "AO", "MZ", "CV", "GW", "ST", "TL"),
    "de": ("DE", "AT", "CH", "LU", "LI", "BE"),
    "ca": ("ES", "AD", "FR", "IT"),
}

# Regional variants loaded by liblanguage. Other locales use the base code
# (for English, the US rules and dictionary).
_LANGUAGE_VARIANTS = {
    "en": {
        "GB": "en-GB",
        "AU": "en-AU",
        "CA": "en-CA",
        "NZ": "en-NZ",
        "ZA": "en-ZA",
    },
    "pt": {
        "PT": "pt-PT",
        "BR": "pt-BR",
        "AO": "pt-AO",
        "MZ": "pt-MZ",
    },
    "de": {
        "DE": "de-DE",
        "AT": "de-AT",
        "CH": "de-CH",
        # Belgium and Luxembourg write like Germany, Liechtenstein uses the
        # Swiss spelling without "ß".
        "BE": "de-DE",
        "LU": "de-DE",
        "LI": "de-CH",
    },
}

# Locales that only a full BCP 47 tag can express: LibreOffice sets Language
# to "qlt" and Variant to the tag. Tag (lower case) -> (language, engine code).
_TAG_VARIANTS = {
    "ca-es-valencia": ("ca", "ca-ES-valencia"),
    "ca-valencia": ("ca", "ca-ES-valencia"),
    "ca-es-balear": ("ca", "ca-ES-balear"),
}
_TAG_LOCALES = {"ca": (Locale("qlt", "ES", "ca-ES-valencia"),)}


MAX_SUGGESTIONS = 10      # same cap as LibreOffice's built-in LanguageTool checker
CACHE_SIZE = 200          # cached sentence parses (code, sentence) -> matches
PROOFREADING_MARKUP = 2   # com.sun.star.text.TextMarkupType.PROOFREADING
STATE_FILENAME = "liblanguage_ignored_rules.json"

# Proofreading underline colors (RGB int32, TextMarkupDescriptor LineColor).
# Same palette as LibreOffice's built-in LanguageToolGrammarChecker.
_COLOR_MISSPELLING = 0xFF0000  # red: spelling, diacritics, confusions
_COLOR_TYPOGRAPHY = 0x0000FF   # blue: typography, casing, punctuation
_COLOR_GRAMMAR = 0xD16820      # orange: grammar and everything else

_SPELLING_CATEGORIES = frozenset({
    "MISSPELLING", "DIACRITICS", "CONFUSIONS", "CONFUSIONS2",
    "MULTITOKEN_SPELLING", "TYPOS",
})
_TYPOGRAPHY_CATEGORIES = frozenset({
    "CASING", "PUNCTUATION", "STYLE", "TYPOGRAPHY", "ACCURATE_TYPOGRAPHY",
})

_lock = threading.RLock()
_store = ll_languages.Store(
    DATA_ROOT, None, ll_languages.load_catalog(os.path.join(HERE, "languages.json")))
_languages = ()          # languages with data, see _refresh_languages()
_locales = ()
_spell_languages = ()    # those of _languages with a speller
_spell_locales = ()
_broken = set()          # languages whose data could not be loaded
_engine = None
_engine_error = ""       # why the native library could not be loaded
_loaded_languages = set()
_spellers = {}
_match_cache: "OrderedDict[tuple[str, str], tuple]" = OrderedDict()
_suggest_cache: "OrderedDict[tuple[str, str, int], tuple]" = OrderedDict()
_check_options = {}      # engine code -> CheckOptions
_settings = None         # ll_rules.Settings, see _find_settings()
_listeners = []          # told when the documents have to be checked again


def _log(message):
    path = os.environ.get("LIBLANGUAGE_LO_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(message.rstrip("\n") + "\n")
    except Exception:
        pass


def _language_locales(code):
    return (
        (Locale(code, "", ""),)
        + tuple(Locale(code, region, "") for region in _LANGUAGE_REGIONS.get(code, ()))
        + _TAG_LOCALES.get(code, ())
    )


def _has_speller(code):
    """Whether *code* can be spell checked: some languages need libhunspell."""
    try:
        return _new_engine().has_speller(code)
    except Exception:   # the library cannot be used, see _load_library()
        return False


def _refresh_languages():
    """Find out again which languages can be offered."""
    global _languages, _locales, _spell_languages, _spell_locales
    with _lock:
        _languages = () if _engine_error else tuple(
            code for code in _store.codes() if code not in _broken)
        _locales = tuple(
            locale for code in _languages for locale in _language_locales(code))
        _spell_languages = tuple(code for code in _languages if _has_speller(code))
        _spell_locales = tuple(
            locale for code in _spell_languages for locale in _language_locales(code))


def _load_library():
    """Load the native library; without it no language can be offered."""
    global _engine_error
    with _lock:
        try:
            _new_engine()
        except Exception as exc:
            _engine_error = str(exc)
            _log("the native library cannot be used:\n" + traceback.format_exc())
            _refresh_languages()


def _new_engine():
    global _engine
    if _ll is None:
        raise RuntimeError("Python binding liblanguage.py was not found next to the extension")
    if _engine is None:
        _engine = _ll.Engine(library_path=LIBRARY_PATH)
    return _engine


def _find_user_packs(ctx):
    """Look for the downloaded packs, the first time that there is a context."""
    if _store.user_root is not None:
        return
    _load_library()
    try:
        substitution = ctx.ServiceManager.createInstanceWithContext(
            "com.sun.star.util.PathSubstitution", ctx)
        user = uno.fileUrlToSystemPath(
            substitution.substituteVariables("$(user)", True))
    except Exception:
        _log("cannot find the user profile:\n" + traceback.format_exc())
        return
    _store.user_root = os.path.join(user, "liblanguage")
    _refresh_languages()


def _forget_engine():
    """Load everything again. The old engine lives while a speller is in use."""
    global _engine
    with _lock:
        _engine = None
        _loaded_languages.clear()
        _spellers.clear()
        _match_cache.clear()
        _suggest_cache.clear()
        _check_options.clear()


def _configure(manager, code, installed):
    """Select this extension for the locales of *code*, or deselect it.

    Like LibreOffice does with a new extension, it goes after the checkers that
    the user already has for the language.
    """
    services = [(SERVICE_NAME, IMPL_NAME)]
    if not installed or _has_speller(code):
        services.append((SERVICE_NAME_SPELL, IMPL_NAME_SPELL))
    for service, implementation in services:
        for locale in _language_locales(code):
            current = tuple(manager.getConfiguredServices(service, locale))
            if not installed:
                wanted = tuple(name for name in current if name != implementation)
            elif implementation in current:
                wanted = current
            else:
                wanted = current + (implementation,)
            if wanted != current:
                manager.setConfiguredServices(service, locale, wanted)


def _language_changed(ctx, code, installed):
    """Use a pack that was just downloaded, or stop using a deleted one."""
    manager = ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.linguistic2.LinguServiceManager", ctx)
    # LibreOffice only saves the choice for the locales that it knows a checker
    # for, so a language is deselected before it disappears and selected after
    # it appears.
    if not installed:
        _configure(manager, code, False)
    with _lock:
        _broken.discard(code)
        _forget_engine()
        _refresh_languages()
    try:
        # What the extension manager calls when extensions change: LibreOffice
        # asks again for the locales, which it otherwise does only at startup.
        manager.modified(EventObject())
    except Exception:
        _log("cannot announce the new languages:\n" + traceback.format_exc())
    if installed:
        _configure(manager, code, True)


def _display_name(locale):
    language = (getattr(locale, "Language", "") or "").lower()
    return DISPLAY_NAMES.get(language, DISPLAY_NAMES["en"])


def _tag_variant(locale):
    """Return (language, engine code) for a "qlt" locale, or None."""
    if (getattr(locale, "Language", "") or "").lower() != "qlt":
        return None
    return _TAG_VARIANTS.get((getattr(locale, "Variant", "") or "").lower())


def _locale_language(locale):
    """Return the base language of *locale* in lower case ("" if unknown)."""
    tagged = _tag_variant(locale)
    return tagged[0] if tagged else (getattr(locale, "Language", "") or "").lower()


def _language_code(locale):
    language = _locale_language(locale)
    return language if language in _languages else None


def _check_language_code(locale):
    """Return the engine language/variant code for *locale*."""
    language = _language_code(locale)
    if not language:
        return None
    tagged = _tag_variant(locale)
    if tagged:
        return tagged[1]
    country = (getattr(locale, "Country", "") or "").upper()
    variant = _LANGUAGE_VARIANTS.get(language, {}).get(country)
    return variant or language


def _utf16_length(text):
    """Length of *text* in UTF-16 code units (LibreOffice string indices)."""
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in text)


def _offset_tables(text):
    """Return cumulative UTF-8 byte and UTF-16 offsets per Python char index."""
    byte_offsets = [0]
    utf16_offsets = [0]
    for ch in text:
        code = ord(ch)
        nbytes = 1 if code < 0x80 else 2 if code < 0x800 else 3 if code < 0x10000 else 4
        byte_offsets.append(byte_offsets[-1] + nbytes)
        utf16_offsets.append(utf16_offsets[-1] + (2 if code > 0xFFFF else 1))
    return byte_offsets, utf16_offsets


def _get_engine(code):
    """Return the shared liblanguage Engine with *code* loaded (locked)."""
    _new_engine()
    if code not in _loaded_languages:
        language = code.split("-", 1)[0]
        try:
            data_dir = _store.data_dir(language)
            if data_dir is None:
                raise RuntimeError("the data of %r was deleted" % language)
            _engine.load_language(code, data_dir)
        except Exception:
            # Do not offer it any more, so that LibreOffice uses another checker.
            _broken.add(language)
            _refresh_languages()
            raise
        _loaded_languages.add(code)
        try:
            for diagnostic in _engine.diagnostics(code):
                _log("liblanguage %s diagnostic: %s" % (code, diagnostic))
        except Exception:
            _log("diagnostics failed for %r:\n%s" % (code, traceback.format_exc()))
    return _engine


def _get_speller(code):
    """Return the cached liblanguage Speller for *code* (locked)."""
    with _lock:
        speller = _spellers.get(code)
        if speller is None:
            engine = _get_engine(code)
            speller = engine.speller(code)
            _spellers[code] = speller
        return speller


def _state_file_path(ctx):
    """Return the per-user ignored-rules state file path, or None."""
    try:
        path_settings = ctx.ServiceManager.createInstanceWithContext(
            "com.sun.star.util.PathSettings", ctx)
        user_config_url = path_settings.UserConfig
        if user_config_url:
            base = uno.fileUrlToSystemPath(user_config_url)
            return os.path.join(base, STATE_FILENAME)
    except Exception:
        _log("cannot resolve user config path:\n" + traceback.format_exc())
    return None


def _find_settings(ctx):
    """Return the choices of rules, shared by all the instances."""
    global _settings
    with _lock:
        if _settings is None:
            _settings = ll_rules.Settings(_state_file_path(ctx), _log)
        return _settings


def _get_check_options(code):
    """Engine options for *code*, with the rules that the user chose (locked).

    The bundled speller is skipped because Writer checks the words."""
    options = _check_options.get(code)
    if options is None:
        chosen = {} if _settings is None else _settings.check_options(
            code.split("-", 1)[0], lambda: _get_engine(code).rules(code))
        options = _check_options[code] = _ll.CheckOptions(
            include_spelling=False, max_suggestions=MAX_SUGGESTIONS, **chosen)
    return options


def _check_again():
    """Ask Writer to check the open documents again."""
    for listener in list(_listeners):
        try:
            listener.processLinguServiceEvent(LinguServiceEvent(None, PROOFREAD_AGAIN))
        except Exception:
            _log("cannot ask to check again:\n" + traceback.format_exc())


def _check_matches(code, sentence):
    """Run liblanguage on one sentence; results are cached by (code, sentence)."""
    key = (code, sentence)
    with _lock:
        cached = _match_cache.get(key)
        if cached is not None:
            _match_cache.move_to_end(key)
            return cached
        engine = _get_engine(code)
        matches = tuple(engine.check_sentence(sentence, code, _get_check_options(code)))
        _match_cache[key] = matches
        if len(_match_cache) > CACHE_SIZE:
            _match_cache.popitem(last=False)
        return matches


def _line_color(match):
    """Return the RGB LineColor int32 for a liblanguage match."""
    match_type = (match.type or "").lower()
    category = (match.category_id or "").upper()
    if match_type in ("misspelling", "typo", "typos", "spelling") or category in _SPELLING_CATEGORIES:
        return _COLOR_MISSPELLING
    if (match_type in ("style", "typographical", "locale-violation")
            or category in _TYPOGRAPHY_CATEGORIES):
        return _COLOR_TYPOGRAPHY
    return _COLOR_GRAMMAR


def _protected_positions(properties):
    """Return sorted UTF-16 positions of field/footnote markers in aProperties."""
    positions = set()
    for property_value in properties or ():
        try:
            if property_value.Name in ("FieldPositions", "FootnotePositions"):
                value = property_value.Value
                if value:
                    positions.update(int(pos) for pos in value)
        except Exception:
            continue
    return tuple(sorted(positions))


def _make_line_color_property(color):
    property_value = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
    property_value.Name = "LineColor"
    # TextMarkupDescriptor documents LineColor as an int32 RGB value.
    property_value.Value = uno.Any("long", int(color))
    return property_value




def _char_index_for_utf16(utf16_offsets, pos):
    """Map a UTF-16 offset in *text* to the corresponding Python char index."""
    idx = bisect.bisect_left(utf16_offsets, pos)
    if idx < len(utf16_offsets) and utf16_offsets[idx] == pos:
        return idx
    # Offset inside a surrogate pair or out of range: clamp to the closest
    # character boundary.
    if idx <= 0:
        return 0
    if idx >= len(utf16_offsets):
        return len(utf16_offsets) - 1
    return idx - 1


def _skip_whitespace_char_index(text, index):
    length = len(text)
    while index < length and text[index].isspace():
        index += 1
    return index


def _build_errors(text, matches, ignored, protected_positions=(), base_u16=0):
    """Convert liblanguage Match objects to UNO SingleProofreadingError structs.

    Spans are offset by *base_u16* (UTF-16 units) because *text* can be the
    current sentence slice of a larger paragraph, while protected positions
    from Writer are absolute paragraph positions.
    """
    if not matches:
        return ()
    byte_offsets, utf16_offsets = _offset_tables(text)
    errors = []
    for match in matches:
        full_id = match.rule_id or ""
        base_id = full_id.split("[", 1)[0]
        if full_id in ignored or base_id in ignored:
            continue
        if match.start < 0 or match.end > byte_offsets[-1] or match.end <= match.start:
            continue
        start_char = bisect.bisect_left(byte_offsets, match.start)
        end_char = bisect.bisect_left(byte_offsets, match.end)
        if (start_char >= len(byte_offsets) or end_char >= len(byte_offsets)
                or byte_offsets[start_char] != match.start
                or byte_offsets[end_char] != match.end):
            continue
        start_u16 = base_u16 + utf16_offsets[start_char]
        end_u16 = base_u16 + utf16_offsets[end_char]
        if end_u16 <= start_u16:
            continue
        # Do not report errors that span a field/footnote marker: applying a
        # suggestion there could modify an expanded field or footnote anchor.
        if protected_positions and any(
                start_u16 <= pos < end_u16 for pos in protected_positions):
            continue

        error = uno.createUnoStruct("com.sun.star.linguistic2.SingleProofreadingError")
        error.nErrorStart = start_u16
        error.nErrorLength = end_u16 - start_u16
        error.nErrorType = PROOFREADING_MARKUP
        error.aRuleIdentifier = base_id
        full_message = match.message or match.rule_name or base_id
        short_message = match.short_message or match.message or match.rule_name or base_id
        error.aShortComment = short_message
        error.aFullComment = full_message
        error.aSuggestions = tuple(match.suggestions[:MAX_SUGGESTIONS])
        error.aProperties = (_make_line_color_property(_line_color(match)),)
        errors.append(error)
    return tuple(errors)


class LlProofreader(unohelper.Base, XProofreader, XLinguServiceEventBroadcaster,
                    XServiceInfo, XServiceName, XServiceDisplayName):
    """UNO proofreader component backed by liblanguage."""

    def __init__(self, ctx, *args):
        # LibreOffice passes extra constructor arguments when instantiating an
        # XProofreader service; swallowing them prevents UNO stack corruption.
        self.ctx = ctx
        _find_user_packs(ctx)
        self._settings = _find_settings(ctx)

    # --- XServiceInfo -----------------------------------------------------
    def getImplementationName(self):
        return IMPL_NAME

    def supportsService(self, service_name):
        return service_name == SERVICE_NAME

    def getSupportedServiceNames(self):
        return (SERVICE_NAME,)

    # --- XServiceName -----------------------------------------------------
    def getServiceName(self):
        return IMPL_NAME

    # --- XServiceDisplayName ---------------------------------------------
    def getServiceDisplayName(self, locale):
        return _display_name(locale)

    # --- XSupportedLocales (inherited by XProofreader) --------------------
    def hasLocale(self, locale):
        return _language_code(locale) is not None

    def getLocales(self):
        return _locales

    # --- XLinguServiceEventBroadcaster ------------------------------------
    def addLinguServiceEventListener(self, listener):
        with _lock:
            if listener is None or listener in _listeners:
                return False
            _listeners.append(listener)
            return True

    def removeLinguServiceEventListener(self, listener):
        with _lock:
            if listener not in _listeners:
                return False
            _listeners.remove(listener)
            return True

    # --- XProofreader -----------------------------------------------------
    def isSpellChecker(self):
        return False

    def doProofreading(self, document_id, text, locale,
                       start_of_sentence_pos, suggested_behind_end_pos, properties):
        result = uno.createUnoStruct("com.sun.star.linguistic2.ProofreadingResult")
        result.aDocumentIdentifier = document_id
        result.aText = text
        result.aLocale = locale
        result.nStartOfSentencePosition = start_of_sentence_pos
        result.nBehindEndOfSentencePosition = suggested_behind_end_pos
        result.nStartOfNextSentencePosition = suggested_behind_end_pos
        result.aErrors = ()
        result.aProperties = ()
        result.xProofreader = self

        text_len = _utf16_length(text)
        result.nBehindEndOfSentencePosition = text_len
        result.nStartOfNextSentencePosition = text_len

        code = _check_language_code(locale)
        if not code or not text:
            return result

        start_u16 = max(0, min(int(start_of_sentence_pos), text_len))
        if start_u16 >= text_len:
            return result

        try:
            _, utf16_offsets = _offset_tables(text)
            start_char = _char_index_for_utf16(utf16_offsets, start_u16)
            base_u16 = utf16_offsets[start_char]

            # LibreOffice passes a probable sentence end from its BreakIterator.
            # Check just that slice as a single sentence (ll_check_sentence) so
            # errors stay within the current sentence and mixed-language
            # paragraphs get each sentence's locale.
            suggested_end = int(suggested_behind_end_pos)
            if suggested_end <= start_u16 or suggested_end > text_len:
                suggested_end = text_len
            end_char = _char_index_for_utf16(utf16_offsets, suggested_end)
            if end_char <= start_char:
                end_char = len(text)
            sentence = text[start_char:end_char]
            end_u16 = utf16_offsets[end_char]
            next_char = _skip_whitespace_char_index(text, end_char)
            next_u16 = utf16_offsets[next_char]

            matches = _check_matches(code, sentence)
            ignored = self._ignored_for(locale)
            protected = _protected_positions(properties)
            result.aErrors = _build_errors(
                sentence, matches, ignored, protected, base_u16)
        except Exception:
            _log("doProofreading failed for %r:\n%s" % (locale.Language, traceback.format_exc()))
            end_u16 = text_len
            next_u16 = text_len

        result.nBehindEndOfSentencePosition = end_u16
        result.nStartOfNextSentencePosition = next_u16
        return result

    def ignoreRule(self, rule_identifier, locale):
        with _lock:
            self._settings.ignore(
                rule_identifier or "", _locale_language(locale) if locale is not None else "")

    def resetIgnoreRules(self):
        with _lock:
            self._settings.reset_ignored()

    def _ignored_for(self, locale):
        with _lock:
            return self._settings.ignored(_locale_language(locale))


class SpellAlternatives(unohelper.Base, XSpellAlternatives, XSetSpellAlternatives):
    """UNO XSpellAlternatives result for a misspelled word."""

    def __init__(self, word, locale, failure_type, alternatives=()):
        self._word = word or ""
        self._locale = locale
        self._failure_type = int(failure_type)
        self._alternatives = tuple(alternatives or ())

    def getWord(self):
        return self._word

    def getLocale(self):
        return self._locale

    def getFailureType(self):
        return self._failure_type

    def getAlternativesCount(self):
        return len(self._alternatives)

    def getAlternatives(self):
        return self._alternatives

    def setAlternatives(self, alternatives):
        self._alternatives = tuple(str(item) for item in (alternatives or ()))

    def setFailureType(self, failure_type):
        self._failure_type = int(failure_type)


def _properties_dict(properties):
    values = {}
    for item in properties or ():
        try:
            values[item.Name] = item.Value
        except Exception:
            continue
    return values


def _prop_bool(properties, name, default):
    if name not in properties:
        return default
    value = properties[name]
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no")
    return bool(value)


def _prop_int(properties, name, default):
    if name not in properties:
        return default
    try:
        value = int(properties[name])
    except Exception:
        return default
    return value if value > 0 else default


def _spelling_options(properties):
    values = _properties_dict(properties)
    return {
        "upper": _prop_bool(values, "IsSpellUpperCase", True),
        "digits": _prop_bool(values, "IsSpellWithDigits", False),
        "closed": _prop_bool(values, "IsSpellClosedCompound", True),
        "hyphen": _prop_bool(values, "IsSpellHyphenatedCompound", True),
        "max_suggestions": min(50, _prop_int(values, "MaxNumberOfSuggestions", MAX_SUGGESTIONS)),
    }


def _speller_word_misspelled(speller, word):
    """Return True if *word* is misspelled according to liblanguage."""
    return bool(speller.check(word))


def _base_word_valid(speller, code, word, options):
    if not word:
        return True
    if not any(ch.isalpha() for ch in word):
        return True
    if not options["upper"] and word.isupper():
        return True
    if not options["digits"] and any(ch.isdigit() for ch in word):
        return True
    candidates = [word]
    if "\u2019" in word:
        candidates.append(word.replace("\u2019", "'"))
    if "'" in word:  # the Breton dictionary only has "\u2019" (c\u2019hoar)
        candidates.append(word.replace("'", "\u2019"))
    for candidate in candidates:
        if not _speller_word_misspelled(speller, candidate):
            return True
    return False


def _word_is_valid(speller, code, word, options):
    if _base_word_valid(speller, code, word, options):
        return True
    if options["hyphen"] and "-" in word:
        parts = word.split("-")
        if len(parts) > 1 and all(parts):
            if all(_word_is_valid(speller, code, part, options) for part in parts):
                return True
    normalized = word.replace("\u2019", "'")
    if "'" in normalized:
        segments = normalized.split("'")
        if len(segments) > 1 and all(segments):
            if all(_base_word_valid(speller, code, part, options) for part in segments):
                return True
        # French elision: c'est, l'étudiant, qu'il, ...
        for index, char in enumerate(normalized):
            if char != "'":
                continue
            prefix = normalized[:index + 1]
            suffix = normalized[index + 1:]
            if (prefix and suffix
                    and not _speller_word_misspelled(speller, prefix)
                    and _base_word_valid(speller, code, suffix, options)):
                return True
    return False


def _word_suggestions(speller, code, word, limit, options):
    suggestions = []
    normalized = word.replace("\u2019", "'")

    def add(value):
        if not value or value == word or value in suggestions:
            return
        suggestions.append(value)

    # Prefer suggestions reconstructed from an elided/clitic suffix, e.g.
    # l'etudiant -> l'étudiant, prennent-il -> prennent-ils.
    if "'" in normalized:
        for index, char in enumerate(normalized):
            if char != "'":
                continue
            prefix = normalized[:index + 1]
            suffix = normalized[index + 1:]
            if not suffix:
                continue
            if _speller_word_misspelled(speller, suffix):
                for candidate in speller.suggest(suffix, limit):
                    add(prefix + candidate)
    if "-" in word:
        parts = word.split("-")
        if len(parts) > 1 and all(parts):
            for idx, part in enumerate(parts):
                if _speller_word_misspelled(speller, part):
                    for candidate in speller.suggest(part, limit):
                        replaced = list(parts)
                        replaced[idx] = candidate
                        add("-".join(replaced))
    for candidate in speller.suggest(word, limit):
        add(candidate)
    if "\u2019" in word:
        for candidate in speller.suggest(normalized, limit):
            add(candidate)
    return tuple(suggestions[:limit])


SUGGEST_CACHE_SIZE = 512


def _cached_suggestions(code, speller, word, limit, options):
    key = (code, word, limit)
    with _lock:
        cached = _suggest_cache.get(key)
        if cached is not None:
            _suggest_cache.move_to_end(key)
            return cached
    suggestions = _word_suggestions(speller, code, word, limit, options)
    with _lock:
        _suggest_cache[key] = suggestions
        if len(_suggest_cache) > SUGGEST_CACHE_SIZE:
            _suggest_cache.popitem(last=False)
    return suggestions


class LlSpellChecker(unohelper.Base, XSpellChecker, XServiceInfo, XServiceName, XServiceDisplayName):
    """Native XSpellChecker backed by liblanguage's bundled dictionaries."""

    def __init__(self, ctx, *args):
        self.ctx = ctx
        _find_user_packs(ctx)

    # --- XServiceInfo -----------------------------------------------------
    def getImplementationName(self):
        return IMPL_NAME_SPELL

    def supportsService(self, service_name):
        return service_name == SERVICE_NAME_SPELL

    def getSupportedServiceNames(self):
        return (SERVICE_NAME_SPELL,)

    # --- XServiceName -----------------------------------------------------
    def getServiceName(self):
        return IMPL_NAME_SPELL

    # --- XServiceDisplayName ---------------------------------------------
    def getServiceDisplayName(self, locale):
        return _display_name(locale)

    # --- XSupportedLocales (inherited by XSpellChecker) -------------------
    def getLocales(self):
        return _spell_locales

    def hasLocale(self, locale):
        return _language_code(locale) in _spell_languages

    def _speller_for(self, locale):
        if not self.hasLocale(locale):
            return None, None
        code = _check_language_code(locale)
        return code, _get_speller(code)

    # --- XSpellChecker ----------------------------------------------------
    def isValid(self, word, locale, properties):
        try:
            code, speller = self._speller_for(locale)
            if speller is None:
                return True
            options = _spelling_options(properties)
            return _word_is_valid(speller, code, word or "", options)
        except Exception:
            _log("isValid failed for %r:\n%s" % (
                getattr(locale, "Language", "?"), traceback.format_exc()))
            return True

    def spell(self, word, locale, properties):
        try:
            code, speller = self._speller_for(locale)
            if speller is None:
                return None
            options = _spelling_options(properties)
            word = word or ""
            if _word_is_valid(speller, code, word, options):
                return None
            suggestions = _cached_suggestions(
                code, speller, word, options["max_suggestions"], options)
            return SpellAlternatives(
                word, locale, SpellFailure.SPELLING_ERROR, suggestions)
        except Exception:
            _log("spell failed for %r:\n%s" % (
                getattr(locale, "Language", "?"), traceback.format_exc()))
            return None


class _Checker:
    """What the options page needs to show the rules, see ll_rules_page.RulesView."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._rules = {}   # language -> {rule id: Rule}, of its variants

    def languages(self):
        codes = []
        for language in _languages:
            codes.append(language)
            codes.extend(sorted(set(_LANGUAGE_VARIANTS.get(language, {}).values())))
            codes.extend(sorted({code for base, code in _TAG_VARIANTS.values()
                                 if base == language}))
        return codes

    def preferred(self):
        """The language of new documents, or else the one of the menus."""
        for path, name in (
                ("/org.openoffice.Office.Linguistic/General", "DefaultLocale"),
                ("/org.openoffice.Setup/L10N", "ooSetupSystemLocale"),
                ("/org.openoffice.Setup/L10N", "ooLocale")):
            try:
                tag = ll_options._setting(self._ctx, path, name) or ""
            except Exception:
                continue
            language, _, country = tag.partition("-")
            code = _TAG_VARIANTS.get(tag.lower(), (None, None))[1] \
                or _check_language_code(Locale(language, country, ""))
            if code:
                return code
        return None

    def rules(self, code):
        language = code.split("-", 1)[0]
        with _lock:
            rules = _settings.rules(language, _get_engine(code).rules(code))
            self._rules.setdefault(language, {}).update((rule.id, rule) for rule in rules)
            return [(rule, _settings.is_used(language, rule)) for rule in rules]

    def disabled_categories(self, language):
        with _lock:
            return _settings.disabled_categories(language)

    def choose(self, language, choices, categories):
        rules = self._rules.get(language, {})
        choices = dict(choices)
        for rule in rules.values():   # those that only another variant has
            if rule.category_id in categories:
                choices.setdefault(rule.id, categories[rule.category_id] and rule.default)
        with _lock:
            _settings.choose(language, [
                (rules[rid], used) for rid, used in choices.items() if rid in rules],
                categories.items())
            _check_options.clear()
            _match_cache.clear()
        _check_again()


class LlOptions(ll_options.LlOptionsHandler):
    """The options page, connected to the engine of this module."""

    def __init__(self, ctx, *args):
        super().__init__(ctx, *args)
        _find_user_packs(ctx)
        _find_settings(ctx)
        if ll_options.LlOptionsHandler.manager is None:
            ll_options.LlOptionsHandler.manager = ll_options.Manager(
                lambda: _store,
                lambda code, installed: _language_changed(ctx, code, installed),
                _Checker(ctx), _log,
                _engine_error)


_refresh_languages()

g_ImplementationHelper = unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(
    LlProofreader,
    IMPL_NAME,
    (SERVICE_NAME,),
)
g_ImplementationHelper.addImplementation(
    LlSpellChecker,
    IMPL_NAME_SPELL,
    (SERVICE_NAME_SPELL,),
)
g_ImplementationHelper.addImplementation(
    LlOptions,
    ll_options.IMPL_NAME_OPTIONS,
    (ll_options.IMPL_NAME_OPTIONS,),
)
