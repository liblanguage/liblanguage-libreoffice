# -*- coding: utf-8 -*-
"""liblanguage grammar proofreader component for LibreOffice.

Implements com.sun.star.linguistic2.XProofreader and calls the native
liblanguage C library through its ctypes bindings (liblanguage.py) bundled
next to this module.  Each callback checks one sentence range with
liblanguage's single-sentence entry point and reports UTF-16 based error spans
relative to the whole paragraph.

Supported languages are discovered from the bundled language packs under
data/<code>/ (language.llpack bundles produced with ll-data, or raw
grammar.xml data; the build script only packages packs whose C loader is
compiled into liblanguage: English with its regional variants, Spanish,
Galician, French, Italian, Romanian, Danish and Slovak).  Errors are coloured via the
LineColor property (red for
spelling/diacritics, blue for typography/punctuation, orange for grammar) and
errors overlapping field/footnote markers passed in aProperties are skipped.
The check uses liblanguage's CheckOptions(include_spelling=False,
max_suggestions=10): Writer already spell-checks with Hunspell, so the
synthetic spelling rule is neither run nor returned.

Environment:
    LIBLANGUAGE_LO_LOG=/path/to/file  append debug/exception logs to a file.
"""

from __future__ import annotations

import bisect
import json
import os
import sys
import threading
import traceback
from collections import OrderedDict

import uno
import unohelper

from com.sun.star.lang import Locale, XServiceDisplayName, XServiceInfo, XServiceName
from com.sun.star.linguistic2 import XProofreader

IMPL_NAME = "org.liblanguage.LibreOfficeProofreader"
SERVICE_NAME = "com.sun.star.linguistic2.Proofreader"
DISPLAY_NAME = "liblanguage"

HERE = os.path.dirname(os.path.abspath(__file__))
LIBRARY_PATH = os.path.join(HERE, "liblanguage_native.so")
DATA_ROOT = os.path.join(HERE, "data")

if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import liblanguage as _ll
except Exception:  # pragma: no cover - report at call time via _log
    _ll = None

# Common region variants advertised to LibreOffice / Tools > Options >
# Language Settings > Writing Aids.  The set of languages itself comes from
# the bundled data packs (data/<code>/grammar.xml), so shipping a new pack in
# the .oxt is enough to support it; hasLocale() accepts any country/region.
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
}

# English regional variants loaded by liblanguage. Other English locales use
# the base "en" code (US default rules/dictionary).
_LANGUAGE_VARIANTS = {
    "en": {
        "GB": "en-GB",
        "AU": "en-AU",
        "CA": "en-CA",
        "NZ": "en-NZ",
        "ZA": "en-ZA",
    },
}


def _discover_language_codes():
    try:
        names = sorted(os.listdir(DATA_ROOT))
    except OSError:
        names = []
    codes = [
        name for name in names
        if name.isalpha() and name.islower()
        and (
            os.path.isfile(os.path.join(DATA_ROOT, name, "grammar.xml"))
            or os.path.isfile(os.path.join(DATA_ROOT, name, "language.llpack"))
        )
    ]
    return tuple(codes) if codes else ("es", "gl")


SUPPORTED_LANGUAGES = _discover_language_codes()
_LANG_CODES = {code: code for code in SUPPORTED_LANGUAGES}
_LOCALES = tuple(
    [Locale(code, "", "") for code in SUPPORTED_LANGUAGES]
    + [
        Locale(code, region, "")
        for code in SUPPORTED_LANGUAGES
        for region in _LANGUAGE_REGIONS.get(code, ())
    ]
)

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
_engine = None
_loaded_languages = set()
_match_cache: "OrderedDict[tuple[str, str], tuple]" = OrderedDict()
_check_options = None


def _log(message):
    path = os.environ.get("LIBLANGUAGE_LO_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(message.rstrip("\n") + "\n")
    except Exception:
        pass


def _language_code(locale):
    language = (getattr(locale, "Language", "") or "").lower()
    return _LANG_CODES.get(language)


def _check_language_code(locale):
    """Return the engine language/variant code for proofreading *locale*."""
    language = (getattr(locale, "Language", "") or "").lower()
    base = _LANG_CODES.get(language)
    if not base:
        return None
    country = (getattr(locale, "Country", "") or "").upper()
    variant = _LANGUAGE_VARIANTS.get(language, {}).get(country)
    return variant or base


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
    global _engine
    if _ll is None:
        raise RuntimeError("Python binding liblanguage.py was not found next to the extension")
    if _engine is None:
        _engine = _ll.Engine(library_path=LIBRARY_PATH, data_root=DATA_ROOT)
    if code not in _loaded_languages:
        _engine.load_language(code)
        _loaded_languages.add(code)
        try:
            for diagnostic in _engine.diagnostics(code):
                _log("liblanguage %s diagnostic: %s" % (code, diagnostic))
        except Exception:
            _log("diagnostics failed for %r:\n%s" % (code, traceback.format_exc()))
    return _engine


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


def _load_ignored_state(path):
    """Load {global, by-language} ignored rule sets from *path*."""
    if not path or not os.path.isfile(path):
        return set(), {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return set(), {}
        global_rules = {str(rule) for rule in data.get("global", []) if rule}
        by_language = {}
        languages = data.get("languages", {})
        if isinstance(languages, dict):
            for language, rules in languages.items():
                if not isinstance(rules, list):
                    continue
                cleaned = {str(rule) for rule in rules if rule}
                if cleaned:
                    by_language[str(language).lower()] = cleaned
        return global_rules, by_language
    except Exception:
        _log("failed to load ignored rules from %r:\n%s" % (
            path, traceback.format_exc()))
        return set(), {}


def _save_ignored_state(path, global_rules, by_language):
    if not path:
        return
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        payload = {
            "version": 1,
            "global": sorted(global_rules),
            "languages": {
                language: sorted(rules)
                for language, rules in sorted(by_language.items())
                if rules
            },
        }
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    except Exception:
        _log("failed to save ignored rules to %r:\n%s" % (
            path, traceback.format_exc()))


def _get_check_options():
    """Engine options: skip the bundled speller (Writer uses Hunspell) and cap suggestions."""
    global _check_options
    if _check_options is None:
        _check_options = _ll.CheckOptions(
            include_spelling=False, max_suggestions=MAX_SUGGESTIONS)
    return _check_options


def _check_matches(code, sentence):
    """Run liblanguage on one sentence; results are cached by (code, sentence)."""
    key = (code, sentence)
    with _lock:
        cached = _match_cache.get(key)
        if cached is not None:
            _match_cache.move_to_end(key)
            return cached
        engine = _get_engine(code)
        matches = tuple(engine.check_sentence(sentence, code, _get_check_options()))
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


class LlProofreader(unohelper.Base, XProofreader, XServiceInfo, XServiceName, XServiceDisplayName):
    """UNO proofreader component backed by liblanguage."""

    def __init__(self, ctx, *args):
        # LibreOffice passes extra constructor arguments when instantiating an
        # XProofreader service; swallowing them prevents UNO stack corruption.
        self.ctx = ctx
        self._state_path = _state_file_path(ctx)
        self._ignored_global, self._ignored_by_language = _load_ignored_state(
            self._state_path)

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
        return DISPLAY_NAME

    # --- XSupportedLocales (inherited by XProofreader) --------------------
    def hasLocale(self, locale):
        return _language_code(locale) is not None

    def getLocales(self):
        return _LOCALES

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
        rid = rule_identifier or ""
        base_id = rid.split("[", 1)[0]
        language = (getattr(locale, "Language", "") or "").lower() if locale is not None else ""
        with _lock:
            target = self._ignored_global if not language else \
                self._ignored_by_language.setdefault(language, set())
            target.add(rid)
            target.add(base_id)
            _save_ignored_state(
                self._state_path, self._ignored_global, self._ignored_by_language)

    def resetIgnoreRules(self):
        with _lock:
            self._ignored_global.clear()
            self._ignored_by_language.clear()
            _save_ignored_state(
                self._state_path, self._ignored_global, self._ignored_by_language)

    def _ignored_for(self, locale):
        language = (getattr(locale, "Language", "") or "").lower()
        with _lock:
            ignored = set(self._ignored_global)
            ignored.update(self._ignored_by_language.get(language, ()))
            return ignored


g_ImplementationHelper = unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(
    LlProofreader,
    IMPL_NAME,
    (SERVICE_NAME,),
)
