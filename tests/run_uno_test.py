#!/usr/bin/env python3
"""End-to-end test for the liblanguage LibreOffice extension (headless UNO).

Builds nothing by itself: run tools/build_oxt.py first.  The test installs the
.oxt into an isolated temporary LibreOffice profile, launches a private
headless soffice instance with a UNO socket, and verifies:

1. the Python UNO component can be instantiated directly and reports the
   expected metadata/locales;
2. doProofreading checks a Writer sentence range with liblanguage's
   check_sentence, returns UTF-16 offsets relative to the whole paragraph
   (including after a non-BMP emoji), suggestions, LineColor properties,
   sentence boundaries, mixed-language ranges and ignoreRule/resetIgnoreRules
   in English (including the GB variant), Spanish, Galician, French, Italian,
   Romanian, Danish, Slovak, Breton, Portuguese, German and Catalan (including
   Valencian), plus generic native rules;
3. the native XSpellChecker exposes the bundled dictionaries
   (locales, validity, suggestions, variants, properties and dispatcher);
4. synthetic Morfologik spelling rules and errors crossing field/footnote
   markers are filtered;
5. the language service manager sees the proofreader/spellchecker and selects
   them for all supported languages;
6. Writer's ProofreadingIterator (XFlatParagraph from real Writer documents)
   receives errors from the component, synchronously and via
   startProofreading, including a document with a page-number field.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import uno
from com.sun.star.beans import PropertyValue
from com.sun.star.lang import Locale

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OXT = ROOT / "dist" / "liblanguage-libreoffice.oxt"
IMPL_NAME = "org.liblanguage.LibreOfficeProofreader"
SERVICE_NAME = "com.sun.star.linguistic2.Proofreader"
IMPL_NAME_SPELL = "org.liblanguage.LibreOfficeSpellChecker"
SERVICE_NAME_SPELL = "com.sun.star.linguistic2.SpellChecker"
PROOFREADING = 2
SPELLING_ERROR = 4


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def prop(name, value):
    pv = PropertyValue()
    pv.Name = name
    pv.Value = value
    return pv


def connect(port, timeout=30.0):
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local)
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            return resolver.resolve(
                "uno:socket,host=127.0.0.1,port=%d;urp;StarOffice.ComponentContext" % port)
        except Exception as exc:  # connection not ready yet
            last_error = exc
            time.sleep(0.2)
    raise RuntimeError("could not connect to soffice: %s" % last_error)


def utf16_len(text):
    return len(text.encode("utf-16-le")) // 2


def slice_utf16(text, start, length):
    raw = text.encode("utf-16-le")
    return raw[start * 2:(start + length) * 2].decode("utf-16-le")


def line_color(error):
    for property_value in error.aProperties:
        if property_value.Name == "LineColor":
            return int(property_value.Value)
    return None


def check(condition, message):
    if not condition:
        raise AssertionError(message)


# Languages added in 0.7.0: (locale, sentence, rule, wrong word or None, suggestion).
VALENCIAN = Locale("qlt", "ES", "ca-ES-valencia")
NEW_LANGUAGE_SENTENCES = (
    (Locale("br", "FR", ""), "Me a zo o vont da France.", "BR_TOPO", "France", "Frañs"),
    (Locale("pt", "PT", ""), "Os menino foram embora.", "A_NOUN_VERB", None, None),
    (Locale("pt", "BR", ""), "Eu fui de autocarro para o trabalho.",
     "PT_BR_SIMPLE_REPLACE_AUTOCARRO", "autocarro", "ônibus"),
    (Locale("de", "DE", ""), "Ich gehe in das Garten.", "DE_AGREEMENT", "das Garten", "den Garten"),
    (Locale("de", "CH", ""), "Er sagte das er kommt.", "KOMMA_DASS", None, None),
    (Locale("ca", "ES", ""), "Aquesta és la meua casa.", "EXIGEIX_POSSESSIUS_V", "meua", "meva"),
    (VALENCIAN, "El meva casa és gran.", "CONCORDANCES_DET_POSSESSIU", None, "La meua"),
)
# (locale, valid words, misspelled word, suggestion)
NEW_LANGUAGE_WORDS = (
    (Locale("en", "GB", ""), ("colour",), "color", "colour"),
    (Locale("ast", "ES", ""), ("pallabra", "l’hermanu"), "pallabrra", "pallabra"),
    (Locale("br", "FR", ""), ("gwirionez", "c'hoar", "c’hoar"), "gwirionezz", "gwirionez"),
    (Locale("pt", "PT", ""), ("facto", "diz-se"), "propozição", "proposição"),
    (Locale("pt", "BR", ""), ("fato", "anônimo"), "anónimo", "anônimo"),
    (Locale("de", "DE", ""), ("Straße", "Haustürschlüssel"), "Strasse", "Straße"),
    (Locale("de", "AT", ""), ("Jänner",), "Fehlre", "Fehler"),
    (Locale("de", "CH", ""), ("Strasse",), "Straße", "Strasse"),
    (Locale("ca", "ES", ""), ("col·legi", "l'home", "menja-t'els"), "paraulla", "paraula"),
    (VALENCIAN, ("meua", "s'ho"), "paraulla", "paraula"),
    # These and German need libhunspell.
    (Locale("gl", "ES", ""), ("cidade", "garda-choivas"), "ortografia", "ortografía"),
    (Locale("da", "DK", ""), ("København", "e-mail"), "ordbøgger", "ordbøger"),
)


def test_component(ctx):
    smgr = ctx.ServiceManager
    proofreader = smgr.createInstanceWithContext(IMPL_NAME, ctx)
    check(proofreader is not None, "component was not instantiated")
    check(proofreader.getImplementationName() == IMPL_NAME, "implementation name")
    check(proofreader.getSupportedServiceNames() == (SERVICE_NAME,),
          "supported service names")
    check(proofreader.getServiceDisplayName(Locale("es", "ES", ""))
          == "Corrector gramatical sin conexión"
          and proofreader.getServiceDisplayName(Locale("fr", "FR", ""))
          == "Offline Grammar Checker",
          "service display name")
    check(proofreader.isSpellChecker() is False, "isSpellChecker must be False")
    check(proofreader.hasLocale(Locale("es", "MX", "")), "es-MX supported")
    check(proofreader.hasLocale(Locale("gl", "ES", "")), "gl-ES supported")
    check(proofreader.hasLocale(Locale("it", "IT", "")), "it-IT supported")
    check(proofreader.hasLocale(Locale("da", "DK", "")), "da-DK supported")
    check(proofreader.hasLocale(Locale("sk", "SK", "")), "sk-SK supported")
    check(proofreader.hasLocale(Locale("en", "US", "")), "en-US supported")
    check(proofreader.hasLocale(Locale("ro", "RO", "")), "ro-RO supported")
    check(proofreader.hasLocale(Locale("fr", "FR", "")), "fr-FR supported")
    check(not proofreader.hasLocale(Locale("xx", "XX", "")), "xx-XX unsupported")
    locales = {(l.Language, l.Country) for l in proofreader.getLocales()}
    for expected in (("es", ""), ("es", "ES"), ("gl", "ES"), ("it", ""), ("it", "IT"),
                     ("da", ""), ("da", "DK"), ("sk", ""), ("sk", "SK"),
                     ("en", ""), ("en", "US"), ("en", "GB"), ("ro", ""), ("ro", "RO"),
                     ("fr", ""), ("fr", "FR"), ("fr", "CA")):
        check(expected in locales, "advertised locales missing %r: %r" % (expected, locales))
    check(len(proofreader.getLocales()) == 80,
          "expected 80 locales, got %d" % len(proofreader.getLocales()))
    for locale in (Locale("ast", "ES", ""), *(item[0] for item in NEW_LANGUAGE_SENTENCES)):
        check(proofreader.hasLocale(locale), "missing locale %r" % (locale,))
    check(not proofreader.hasLocale(Locale("qlt", "XX", "xx-XX-unknown")),
          "unknown BCP 47 tags must be unsupported")
    print("component metadata and locales OK (%d locales)" % len(locales))

    for locale, sample, rule, word, suggestion in NEW_LANGUAGE_SENTENCES:
        found = [e for e in proofreader.doProofreading(
            "doc-new", sample, locale, 0, utf16_len(sample), ()).aErrors
            if e.aRuleIdentifier == rule]
        name = locale.Variant or "%s-%s" % (locale.Language, locale.Country)
        check(len(found) == 1, "%s: %s not reported" % (name, rule))
        if word:
            check(slice_utf16(sample, found[0].nErrorStart, found[0].nErrorLength) == word,
                  "%s: span of %s" % (name, rule))
        if suggestion:
            check(suggestion in found[0].aSuggestions,
                  "%s: suggestions %r" % (name, found[0].aSuggestions))
        print("%s doProofreading OK" % name)
    sample = "Aquesta és la meua casa."
    check(not proofreader.doProofreading(
        "doc-new", sample, VALENCIAN, 0, utf16_len(sample), ()).aErrors,
        "Valencian must accept meua")

    text = "LA semana pasada no vino. El niño Capitulo 3 es malo."
    res = proofreader.doProofreading(
        "doc-1", text, Locale("es", "ES", ""), 0, utf16_len(text), ())
    check(res.aDocumentIdentifier == "doc-1", "document id")
    check(res.aText == text, "aText")
    check(res.nStartOfSentencePosition == 0, "start of sentence")
    check(res.nBehindEndOfSentencePosition == utf16_len(text), "behind end")
    check(res.nStartOfNextSentencePosition == utf16_len(text), "next sentence")
    errors = list(res.aErrors)
    rules = [e.aRuleIdentifier for e in errors]
    check(len(errors) == 2,
          "expected 2 Spanish errors after overlap filtering, got %r" % rules)
    check("MAYUSCULAS_INICIO_FRASE" in rules, "missing MAYUSCULAS rule: %r" % rules)
    check("DIACRITICS_02" in rules, "missing DIACRITICS rule: %r" % rules)
    for error in errors:
        check(error.nErrorType == PROOFREADING, "error type")
        check(line_color(error) is not None, "missing LineColor property")
        fragment = slice_utf16(text, error.nErrorStart, error.nErrorLength)
        print("  es error %-26s %r -> %r" % (
            error.aRuleIdentifier, fragment, list(error.aSuggestions)))
        if error.aRuleIdentifier == "MAYUSCULAS_INICIO_FRASE":
            check(fragment == "LA", "LA span")
            check(list(error.aSuggestions) == ["La"], "LA suggestion")
            check(error.nErrorStart == 0 and error.nErrorLength == 2, "LA offsets")
            check(line_color(error) == 0x0000FF, "typography color")
        if error.aRuleIdentifier == "DIACRITICS_02":
            check(fragment == "Capitulo", "Capitulo span")
            check("Capítulo" in error.aSuggestions, "Capítulo suggestion")
            check(line_color(error) == 0xFF0000, "misspelling color")
    print("Spanish doProofreading OK (%d errors)" % len(errors))

    # Writer sends one range per sentence; errors must stay inside it and
    # offsets must be relative to the whole paragraph.
    multi_text = "LA semana pasada no vino. El niño Capitulo 3 es malo."
    first_sentence = "LA semana pasada no vino."
    first_end = utf16_len(first_sentence)
    first_res = proofreader.doProofreading(
        "doc-multi", multi_text, Locale("es", "ES", ""), 0, first_end, ())
    first_ids = [e.aRuleIdentifier for e in first_res.aErrors]
    check(first_ids == ["MAYUSCULAS_INICIO_FRASE"],
          "first sentence errors: %r" % first_ids)
    check(first_res.nBehindEndOfSentencePosition == first_end,
          "first sentence behind-end: %d != %d" % (
              first_res.nBehindEndOfSentencePosition, first_end))
    check(first_res.nStartOfNextSentencePosition == first_end + 1,
          "first sentence next-start: %d" % first_res.nStartOfNextSentencePosition)
    second_start = first_res.nStartOfNextSentencePosition
    second_res = proofreader.doProofreading(
        "doc-multi", multi_text, Locale("es", "ES", ""), second_start,
        utf16_len(multi_text), ())
    second_by_id = {e.aRuleIdentifier: e for e in second_res.aErrors}
    check("DIACRITICS_02" in second_by_id,
          "second sentence missing diacritics: %r" % list(second_by_id))
    check("MAYUSCULAS_INICIO_FRASE" not in second_by_id,
          "second sentence leaked first-sentence rule")
    cap_error = second_by_id["DIACRITICS_02"]
    check(slice_utf16(multi_text, cap_error.nErrorStart, cap_error.nErrorLength)
          == "Capitulo", "second sentence absolute span")
    print("multi-sentence range proofreading OK")

    mixed_text = "LA semana pasada no vino. Its a beautiful day."
    es_res = proofreader.doProofreading(
        "doc-mixed", mixed_text, Locale("es", "ES", ""), 0, first_end, ())
    es_ids = [e.aRuleIdentifier for e in es_res.aErrors]
    check(es_ids == ["MAYUSCULAS_INICIO_FRASE"],
          "mixed Spanish sentence errors: %r" % es_ids)
    en_res = proofreader.doProofreading(
        "doc-mixed", mixed_text, Locale("en", "US", ""),
        es_res.nStartOfNextSentencePosition, utf16_len(mixed_text), ())
    en_ids = [e.aRuleIdentifier for e in en_res.aErrors]
    check(en_ids == ["IT_IS"], "mixed English sentence errors: %r" % en_ids)
    en_error = en_res.aErrors[0]
    check(slice_utf16(mixed_text, en_error.nErrorStart, en_error.nErrorLength)
          == "Its", "mixed English span")
    print("mixed-language sentence proofreading OK")

    # Non-BMP character before the error: UTF-8 bytes and UTF-16 units differ.
    emoji_text = "Hola 😀 Capitulo 3."
    emoji_res = proofreader.doProofreading(
        "doc-emoji", emoji_text, Locale("es", "ES", ""), 0,
        utf16_len(emoji_text), ())
    emoji_errors = [e for e in emoji_res.aErrors
                    if e.aRuleIdentifier.startswith("DIACRITICS_02")]
    check(emoji_errors, "no diacritics error after emoji")
    expected_start = utf16_len(emoji_text[:emoji_text.index("Capitulo")])
    error = emoji_errors[0]
    check(error.nErrorStart == expected_start,
          "emoji offset: got %d, want %d" % (error.nErrorStart, expected_start))
    check(slice_utf16(emoji_text, error.nErrorStart, error.nErrorLength) == "Capitulo",
          "emoji span")
    print("UTF-16 offset mapping with emoji OK (start=%d)" % error.nErrorStart)

    gl_text = "Os can está no prado."
    gl_res = proofreader.doProofreading(
        "doc-gl", gl_text, Locale("gl", "ES", ""), 0, utf16_len(gl_text), ())
    gl_errors = list(gl_res.aErrors)
    gl_by_id = {e.aRuleIdentifier: e for e in gl_errors}
    check("GENERAL_NUMBER_AGREEMENT_ERRORS" in gl_by_id,
          "no Galician agreement error: %r" % list(gl_by_id))
    agreement = gl_by_id["GENERAL_NUMBER_AGREEMENT_ERRORS"]
    check(slice_utf16(gl_text, agreement.nErrorStart, agreement.nErrorLength)
          == "Os can", "Galician span")
    print("Galician doProofreading OK (%d errors)" % len(gl_errors))

    it_text = "Questo libro è più migliore di quello."
    it_res = proofreader.doProofreading(
        "doc-it", it_text, Locale("it", "IT", ""), 0, utf16_len(it_text), ())
    it_errors = [e for e in it_res.aErrors if e.aRuleIdentifier == "ST_01_003"]
    check(it_errors, "no Italian ST_01_003 error")
    check(slice_utf16(it_text, it_errors[0].nErrorStart, it_errors[0].nErrorLength)
          == "più migliore", "Italian span")
    check(list(it_errors[0].aSuggestions) == ["migliore"], "Italian suggestion")
    check(line_color(it_errors[0]) == 0xD16820, "Italian grammar color")
    print("Italian doProofreading OK (%d errors)" % len(it_errors))

    da_text = "Det er tilsidst blevet en standart for os."
    da_res = proofreader.doProofreading(
        "doc-da", da_text, Locale("da", "DK", ""), 0, utf16_len(da_text), ())
    da_by_id = {e.aRuleIdentifier: e for e in da_res.aErrors}
    check("tilsidst" in da_by_id, "missing Danish tilsidst: %r" % list(da_by_id))
    check("standart_standard" in da_by_id, "missing Danish standart_standard")
    check(slice_utf16(da_text, da_by_id["tilsidst"].nErrorStart,
                      da_by_id["tilsidst"].nErrorLength) == "tilsidst",
          "Danish tilsidst span")
    check(list(da_by_id["tilsidst"].aSuggestions) == ["til sidst"],
          "Danish tilsidst suggestion")
    check(slice_utf16(da_text, da_by_id["standart_standard"].nErrorStart,
                      da_by_id["standart_standard"].nErrorLength) == "standart",
          "Danish standart span")
    check(list(da_by_id["standart_standard"].aSuggestions) == ["standard"],
          "Danish standart suggestion")
    print("Danish doProofreading OK (%d errors)" % len(da_by_id))

    sk_text = "Nevedel, koho dom kúpil."
    sk_res = proofreader.doProofreading(
        "doc-sk", sk_text, Locale("sk", "SK", ""), 0, utf16_len(sk_text), ())
    sk_by_id = {e.aRuleIdentifier: e for e in sk_res.aErrors}
    check("KOHO_CI" in sk_by_id, "missing Slovak KOHO_CI: %r" % list(sk_by_id))
    check(slice_utf16(sk_text, sk_by_id["KOHO_CI"].nErrorStart,
                      sk_by_id["KOHO_CI"].nErrorLength) == "koho dom",
          "Slovak KOHO_CI span")
    check(list(sk_by_id["KOHO_CI"].aSuggestions) == ["čí dom"], "Slovak suggestion")
    print("Slovak doProofreading OK (%d errors)" % len(sk_by_id))

    en_text = "Its a beautiful day."
    en_res = proofreader.doProofreading(
        "doc-en", en_text, Locale("en", "US", ""), 0, utf16_len(en_text), ())
    en_by_id = {e.aRuleIdentifier: e for e in en_res.aErrors}
    check("IT_IS" in en_by_id, "missing English IT_IS: %r" % list(en_by_id))
    check(slice_utf16(en_text, en_by_id["IT_IS"].nErrorStart,
                      en_by_id["IT_IS"].nErrorLength) == "Its", "English IT_IS span")
    check(list(en_by_id["IT_IS"].aSuggestions) == ["It's"], "English IT_IS suggestion")
    check(line_color(en_by_id["IT_IS"]) == 0xFF0000, "English typo color")
    print("English doProofreading OK (%d errors)" % len(en_by_id))

    # English regional variants load variant-specific extras/dictionaries.
    gb_text = "I like the movie theater."
    gb_res = proofreader.doProofreading(
        "doc-gb", gb_text, Locale("en", "GB", ""), 0, utf16_len(gb_text), ())
    gb_ids = [e.aRuleIdentifier for e in gb_res.aErrors]
    check(gb_ids == ["MOVIE_THEATER_CINEMA"],
          "English GB variant errors: %r" % gb_ids)
    gb_error = gb_res.aErrors[0]
    check(slice_utf16(gb_text, gb_error.nErrorStart, gb_error.nErrorLength)
          == "movie theater", "English GB span")
    check(list(gb_error.aSuggestions) == ["cinema"], "English GB suggestion")
    us_res = proofreader.doProofreading(
        "doc-gb", gb_text, Locale("en", "US", ""), 0, utf16_len(gb_text), ())
    check("MOVIE_THEATER_CINEMA" not in [e.aRuleIdentifier for e in us_res.aErrors],
          "English GB rule leaked into en-US")
    print("English GB variant proofreading OK")

    ro_text = "Eu veneau adesea la el."
    ro_res = proofreader.doProofreading(
        "doc-ro", ro_text, Locale("ro", "RO", ""), 0, utf16_len(ro_text), ())
    ro_by_id = {e.aRuleIdentifier: e for e in ro_res.aErrors}
    check("EU_VENEAU" in ro_by_id, "missing Romanian EU_VENEAU: %r" % list(ro_by_id))
    ro_error = ro_by_id["EU_VENEAU"]
    check(slice_utf16(ro_text, ro_error.nErrorStart, ro_error.nErrorLength)
          == "Eu veneau", "Romanian span")
    check(list(ro_error.aSuggestions)[:2] == ["Eu veneam", "Ei veneau"],
          "Romanian suggestions: %r" % list(ro_error.aSuggestions))
    print("Romanian doProofreading OK (%d errors)" % len(ro_by_id))

    fr_text = "Il pas président."
    fr_res = proofreader.doProofreading(
        "doc-fr", fr_text, Locale("fr", "FR", ""), 0, utf16_len(fr_text), ())
    fr_by_id = {e.aRuleIdentifier: e for e in fr_res.aErrors}
    check("PRONSUJ_NONVERBE" in fr_by_id,
          "missing French PRONSUJ_NONVERBE: %r" % list(fr_by_id))
    fr_error = fr_by_id["PRONSUJ_NONVERBE"]
    check(slice_utf16(fr_text, fr_error.nErrorStart, fr_error.nErrorLength)
          == "pas", "French PRONSUJ_NONVERBE span")
    check(list(fr_error.aSuggestions) == ["N'a", "N'est"],
          "French suggestions: %r" % list(fr_error.aSuggestions))
    check(line_color(fr_error) == 0xD16820, "French grammar color")
    fr_typo_text = "Pour l'étudiant ou étudiante."
    fr_typo_res = proofreader.doProofreading(
        "doc-fr-typo", fr_typo_text, Locale("fr", "CA", ""), 0,
        utf16_len(fr_typo_text), ())
    fr_typo_errors = [e for e in fr_typo_res.aErrors
                      if e.aRuleIdentifier == "ECRITURE_INCLUSIVE"]
    check(fr_typo_errors, "no French ECRITURE_INCLUSIVE style error")
    check(list(fr_typo_errors[0].aSuggestions)[:2]
          == ["étudiante ou étudiant", "étudiant·e"],
          "French style suggestions")
    check(line_color(fr_typo_errors[0]) == 0x0000FF, "French style color")
    print("French doProofreading OK (%d errors)" % len(fr_by_id))

    # Generic Java-style native rules now come from the engine.
    native_text = "Hola  mundo."
    native_res = proofreader.doProofreading(
        "doc-native", native_text, Locale("es", "ES", ""), 0,
        utf16_len(native_text), ())
    check("WHITESPACE_RULE" in [e.aRuleIdentifier for e in native_res.aErrors],
          "native WHITESPACE_RULE missing: %r" % [
              e.aRuleIdentifier for e in native_res.aErrors])
    print("native generic rules OK")

    # liblanguage 0.2.0's synthetic Morfologik spelling rules are skipped via
    # CheckOptions(include_spelling=False); Writer's Hunspell covers spelling,
    # so no spelling rule may appear in the proofreader results.
    for spell_locale, spell_text in (
        (Locale("en", "US", ""), "This is a wonderfull test with speling errors."),
        (Locale("es", "ES", ""), "Este es un parrafo con un error de ortografia."),
    ):
        spell_res = proofreader.doProofreading(
            "doc-spelling", spell_text, spell_locale, 0, utf16_len(spell_text), ())
        spell_ids = [e.aRuleIdentifier for e in spell_res.aErrors]
        check(all(not rid.startswith("MORFOLOGIK_RULE_") for rid in spell_ids),
              "bundled spelling rule leaked: %r" % spell_ids)
    print("bundled spelling rules skipped via CheckOptions OK")

    # Field/footnote markers from aProperties are in UTF-16 units; errors
    # spanning them must be dropped while unrelated errors stay.
    field_prop = PropertyValue()
    field_prop.Name = "FieldPositions"
    field_prop.Value = uno.Any("[]long", (0,))
    field_res = proofreader.doProofreading(
        "doc-field", text, Locale("es", "ES", ""), 0, utf16_len(text), (field_prop,))
    field_ids = [e.aRuleIdentifier for e in field_res.aErrors]
    check("MAYUSCULAS_INICIO_FRASE" not in field_ids, "field marker not respected")
    check("DIACRITICS_02" in field_ids, "unrelated error dropped by field marker")

    cap_start = utf16_len(text[:text.index("Capitulo")])
    footnote_prop = PropertyValue()
    footnote_prop.Name = "FootnotePositions"
    footnote_prop.Value = uno.Any("[]long", (cap_start,))
    footnote_res = proofreader.doProofreading(
        "doc-footnote", text, Locale("es", "ES", ""), 0, utf16_len(text), (footnote_prop,))
    footnote_ids = [e.aRuleIdentifier for e in footnote_res.aErrors]
    check("DIACRITICS_02" not in footnote_ids, "footnote marker not respected")
    check("MAYUSCULAS_INICIO_FRASE" in footnote_ids,
          "unrelated error dropped by footnote marker")
    print("field/footnote marker filtering OK")

    # Session-only rule ignoring.
    proofreader.ignoreRule("MAYUSCULAS_INICIO_FRASE", Locale("es", "ES", ""))
    ignored_res = proofreader.doProofreading(
        "doc-1", text, Locale("es", "ES", ""), 0, utf16_len(text), ())
    check("MAYUSCULAS_INICIO_FRASE" not in
          [e.aRuleIdentifier for e in ignored_res.aErrors], "ignoreRule failed")
    proofreader2 = smgr.createInstanceWithContext(IMPL_NAME, ctx)
    persisted_res = proofreader2.doProofreading(
        "doc-1", text, Locale("es", "ES", ""), 0, utf16_len(text), ())
    check("MAYUSCULAS_INICIO_FRASE" not in
          [e.aRuleIdentifier for e in persisted_res.aErrors],
          "ignored rule did not persist across component instances")
    proofreader.resetIgnoreRules()
    proofreader3 = smgr.createInstanceWithContext(IMPL_NAME, ctx)
    restored_res = proofreader3.doProofreading(
        "doc-1", text, Locale("es", "ES", ""), 0, utf16_len(text), ())
    check(len(restored_res.aErrors) == len(errors),
          "resetIgnoreRules did not persist")
    print("ignoreRule / resetIgnoreRules OK (persisted across instances)")


def test_service_manager(ctx):
    smgr = ctx.ServiceManager
    lsm = smgr.createInstanceWithContext(
        "com.sun.star.linguistic2.LinguServiceManager", ctx)
    available = list(lsm.getAvailableServices(SERVICE_NAME, Locale("", "", "")))
    check(IMPL_NAME in available, "proofreader not listed in available services: %r" % available)
    print("available proofreaders:", available)
    for locale in (Locale("es", "ES", ""), Locale("es", "MX", ""), Locale("es", "", ""),
                   Locale("gl", "ES", ""), Locale("gl", "", ""),
                   Locale("it", "IT", ""), Locale("it", "", ""),
                   Locale("da", "DK", ""), Locale("da", "", ""),
                   Locale("sk", "SK", ""), Locale("sk", "", ""),
                   Locale("en", "US", ""), Locale("en", "GB", ""), Locale("en", "", ""),
                   Locale("ro", "RO", ""), Locale("ro", "MD", ""), Locale("ro", "", ""),
                   Locale("fr", "FR", ""), Locale("fr", "CA", ""), Locale("fr", "", "")):
        configured = list(lsm.getConfiguredServices(SERVICE_NAME, locale))
        check(IMPL_NAME in configured,
              "not configured for %s-%s: %r" % (locale.Language, locale.Country, configured))
    for locale in (Locale("ast", "ES", ""), *(item[0] for item in NEW_LANGUAGE_SENTENCES)):
        check(IMPL_NAME in lsm.getConfiguredServices(SERVICE_NAME, locale),
              "proofreader not configured for %r" % (locale,))
        check(IMPL_NAME_SPELL in lsm.getConfiguredServices(SERVICE_NAME_SPELL, locale),
              "spellchecker not configured for %r" % (locale,))
    print("configured for all supported language locales OK")

    spell_available = list(lsm.getAvailableServices(
        SERVICE_NAME_SPELL, Locale("", "", "")))
    check(IMPL_NAME_SPELL in spell_available,
          "spellchecker not listed in available services: %r" % spell_available)
    print("available spellcheckers:", spell_available)
    for locale in (Locale("es", "ES", ""), Locale("es", "MX", ""),
                   Locale("it", "IT", ""), Locale("sk", "SK", ""),
                   Locale("en", "US", ""), Locale("en", "GB", ""),
                   Locale("ro", "RO", ""), Locale("fr", "FR", ""),
                   Locale("fr", "CA", "")):
        configured = list(lsm.getConfiguredServices(SERVICE_NAME_SPELL, locale))
        check(IMPL_NAME_SPELL in configured,
              "spellchecker not configured for %s-%s: %r" % (
                  locale.Language, locale.Country, configured))
    print("spellchecker configured for supported language locales OK")


def test_spellchecker(ctx):
    smgr = ctx.ServiceManager
    checker = smgr.createInstanceWithContext(IMPL_NAME_SPELL, ctx)
    check(checker is not None, "spellchecker was not instantiated")
    check(checker.getImplementationName() == IMPL_NAME_SPELL,
          "spellchecker implementation name")
    check(checker.getSupportedServiceNames() == (SERVICE_NAME_SPELL,),
          "spellchecker supported services")
    check(checker.getServiceName() == IMPL_NAME_SPELL, "spellchecker service name")
    check(checker.getServiceDisplayName(Locale("es", "ES", ""))
          == "Corrector gramatical sin conexión",
          "spellchecker display name")
    check(checker.supportsService(SERVICE_NAME_SPELL), "spellchecker supportsService")
    for locale in (Locale("es", "ES", ""), Locale("es", "MX", ""),
                   Locale("en", "US", ""), Locale("en", "GB", ""),
                   Locale("fr", "FR", ""), Locale("it", "IT", ""),
                   Locale("sk", "SK", ""), Locale("ro", "RO", ""),
                   Locale("gl", "ES", ""), Locale("da", "DK", "")):
        check(checker.hasLocale(locale), "spellchecker missing locale %r" % (
            (locale.Language, locale.Country),))
    check(not checker.hasLocale(Locale("xx", "XX", "")), "xx must not be a spell locale")
    locales = {(l.Language, l.Country) for l in checker.getLocales()}
    check(len(locales) == 80, "expected 80 spellchecker locales, got %d" % len(locales))
    for expected in (("es", ""), ("es", "ES"), ("es", "MX"),
                     ("en", ""), ("en", "US"), ("en", "GB"),
                     ("fr", ""), ("fr", "FR"), ("fr", "CA"),
                     ("it", "IT"), ("sk", "SK"), ("ro", "RO")):
        check(expected in locales,
              "spellchecker advertised locales missing %r" % (expected,))
    print("spellchecker metadata and locales OK (%d locales)" % len(locales))

    def spell_check(word, locale, properties=()):
        valid = checker.isValid(word, locale, properties)
        alternatives = checker.spell(word, locale, properties)
        check(valid == (alternatives is None),
              "isValid/spell disagree for %r: %r/%r" % (
                  word, valid, alternatives))
        if alternatives is not None:
            check(alternatives.getWord() == word,
                  "alternatives word %r != %r" % (alternatives.getWord(), word))
            alt_locale = alternatives.getLocale()
            check(alt_locale.Language == locale.Language
                  and alt_locale.Country == locale.Country,
                  "alternatives locale %r" % alt_locale)
            values = tuple(alternatives.getAlternatives())
            check(alternatives.getAlternativesCount() == len(values),
                  "alternatives count")
        return valid, alternatives

    es_locale = Locale("es", "ES", "")
    valid, _ = spell_check("hola", es_locale)
    check(valid, "Spanish hola should be valid")
    valid, alternatives = spell_check("aleman", es_locale)
    check(not valid and alternatives is not None, "Spanish aleman should be invalid")
    check(alternatives.getFailureType() == SPELLING_ERROR,
          "Spanish failure type: %r" % alternatives.getFailureType())
    es_suggestions = tuple(alternatives.getAlternatives())
    check("alemán" in es_suggestions,
          "Spanish aleman suggestions: %r" % (es_suggestions,))
    print("Spanish spellchecker OK:", es_suggestions[:4])

    fr_locale = Locale("fr", "FR", "")
    check(spell_check("étudiant", fr_locale)[0], "French étudiant should be valid")
    check(spell_check("c'est", fr_locale)[0], "French c'est should be valid")
    check(spell_check("l'étudiant", fr_locale)[0],
          "French l'étudiant should be valid")
    valid, alternatives = spell_check("etudiant", fr_locale)
    check(not valid and alternatives is not None, "French etudiant should be invalid")
    check("étudiant" in tuple(alternatives.getAlternatives()),
          "French etudiant suggestions: %r" % (
              tuple(alternatives.getAlternatives()),))
    valid, alternatives = spell_check("l'etudiant", fr_locale)
    check(not valid and alternatives is not None, "French l'etudiant should be invalid")
    check("l'étudiant" in tuple(alternatives.getAlternatives()),
          "French l'etudiant suggestions: %r" % (
              tuple(alternatives.getAlternatives()),))
    print("French spellchecker OK")

    us_locale = Locale("en", "US", "")
    gb_locale = Locale("en", "GB", "")
    check(spell_check("color", us_locale)[0], "en-US color should be valid")
    check(spell_check("colour", gb_locale)[0], "en-GB colour should be valid")
    valid, alternatives = spell_check("colour", us_locale)
    check(not valid and alternatives is not None, "en-US colour should be invalid")
    check("color" in tuple(alternatives.getAlternatives()),
          "en-US colour suggestions: %r" % (
              tuple(alternatives.getAlternatives()),))
    print("English variant spellchecker OK")

    for locale, good, bad, suggestion in (
        (Locale("it", "IT", ""), "perché", "perche", "perché"),
        (Locale("sk", "SK", ""), "kúpil", "kupil", "kúpil"),
        (Locale("ro", "RO", ""), "propoziție", "propozitie", "propoziție"),
    ):
        check(spell_check(good, locale)[0], "%s should be valid" % good)
        valid, alternatives = spell_check(bad, locale)
        check(not valid and alternatives is not None, "%s should be invalid" % bad)
        check(suggestion in tuple(alternatives.getAlternatives()),
              "%s suggestions: %r" % (bad, tuple(alternatives.getAlternatives())))
    print("Italian/Slovak/Romanian spellchecker OK")

    for locale, good_words, bad, suggestion in NEW_LANGUAGE_WORDS:
        name = locale.Variant or "%s-%s" % (locale.Language, locale.Country)
        for good in good_words:
            check(spell_check(good, locale)[0], "%s: %s should be valid" % (name, good))
        valid, alternatives = spell_check(bad, locale)
        check(not valid, "%s: %s should be invalid" % (name, bad))
        check(suggestion in alternatives.getAlternatives(),
              "%s: %s suggestions %r" % (name, bad, alternatives.getAlternatives()))
    print("variant and new language spellchecker OK")

    upper_off = (prop("IsSpellUpperCase", False),)
    check(spell_check("ETUDIANT", fr_locale, upper_off)[0],
          "IsSpellUpperCase=False must accept uppercase words")
    valid, alternatives = spell_check("ETUDIANT", fr_locale)
    check(not valid and "ÉTUDIANT" in tuple(alternatives.getAlternatives()),
          "French ETUDIANT suggestions")

    check(spell_check("etudiant2024", fr_locale)[0],
          "IsSpellWithDigits defaults to false (skip digit words)")
    digits_on = (prop("IsSpellWithDigits", True),)
    valid, alternatives = spell_check("etudiant2024", fr_locale, digits_on)
    check(not valid and alternatives is not None,
          "IsSpellWithDigits=True must check digit words")

    limited = checker.spell(
        "propozitie", Locale("ro", "RO", ""),
        (prop("MaxNumberOfSuggestions", 2),))
    check(limited is not None, "Romanian limited spell result")
    limited_values = tuple(limited.getAlternatives())
    check(0 < len(limited_values) <= 2,
          "MaxNumberOfSuggestions not respected: %r" % (limited_values,))

    alternatives = checker.spell("etudiant", fr_locale, ())
    alternatives.setAlternatives(("x", "y"))
    alternatives.setFailureType(2)
    check(tuple(alternatives.getAlternatives()) == ("x", "y"),
          "XSetSpellAlternatives.setAlternatives")
    check(alternatives.getFailureType() == 2,
          "XSetSpellAlternatives.setFailureType")
    print("spellchecker properties and XSetSpellAlternatives OK")

    lsm = smgr.createInstanceWithContext(
        "com.sun.star.linguistic2.LinguServiceManager", ctx)
    lsm.setConfiguredServices(
        SERVICE_NAME_SPELL, es_locale, (IMPL_NAME_SPELL,))
    dispatcher = lsm.getSpellChecker()
    check(dispatcher is not None, "could not get spellchecker dispatcher")
    # The C++ dispatcher also implements the legacy XSpellChecker1 interface.
    # Calling XSpellChecker's Locale-based isValid/spell by name from PyUNO
    # resolves ambiguously to the XSpellChecker1 short-language overload, so
    # use XSpellChecker1 with the dispatcher's language id for Spanish.
    dispatch_locales = list(dispatcher.getLocales())
    dispatch_languages = list(dispatcher.getLanguages())
    es_index = next(
        (i for i, loc in enumerate(dispatch_locales)
         if loc.Language == "es" and loc.Country == ""),
        None)
    check(es_index is not None and es_index < len(dispatch_languages),
          "dispatcher has no Spanish language entry")
    es_language = dispatch_languages[es_index]
    dispatch_props = (prop("IsSpellUpperCase", True),)
    check(dispatcher.hasLanguage(es_language),
          "dispatcher hasLanguage Spanish")
    check(dispatcher.isValid("hola", es_language, dispatch_props),
          "dispatcher isValid via native spellchecker")
    alt = dispatcher.spell("aleman", es_language, dispatch_props)
    check(alt is not None and "alemán" in tuple(alt.getAlternatives()),
          "dispatcher spell suggestions: %r" % (
              tuple(alt.getAlternatives()) if alt is not None else None,))
    print("spellchecker dispatcher integration OK")


def test_writer(ctx):
    smgr = ctx.ServiceManager
    desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    proofreading_iterator = smgr.createInstanceWithContext(
        "com.sun.star.linguistic2.ProofreadingIterator", ctx)

    def load_writer_doc():
        return desktop.loadComponentFromURL(
            "private:factory/swriter", "_blank", 0, (prop("Hidden", True),))

    doc = load_writer_doc()
    try:
        text = doc.getText()
        sample = "LA semana pasada no vino. El niño Capitulo 3 es malo."
        text.setString(sample)
        cursor = text.createTextCursor()
        cursor.gotoEnd(True)
        cursor.CharLocale = Locale("es", "ES", "")

        iterator = doc.getFlatParagraphIterator(PROOFREADING, True)
        paragraph = iterator.getFirstPara()
        ptext = paragraph.getText()
        check(ptext == sample, "flat paragraph text: %r" % ptext)
        check(paragraph.getPrimaryLanguageOfText(0, len(ptext)).Language == "es",
              "paragraph language")

        result = proofreading_iterator.checkSentenceAtPosition(
            doc, paragraph, ptext, Locale("es", "ES", ""), 0, len(ptext), 0)
        errors = list(result.aErrors)
        check(len(errors) == 1, "expected 1 Writer error in first sentence, got %d" % len(errors))
        check(errors[0].aRuleIdentifier == "MAYUSCULAS_INICIO_FRASE",
              "Writer first-sentence rule")
        print("Writer checkSentenceAtPosition OK (first sentence, %d error)" % len(errors))

        cap_pos = utf16_len(sample[:sample.index("Capitulo")])
        result2 = proofreading_iterator.checkSentenceAtPosition(
            doc, paragraph, ptext, Locale("es", "ES", ""), 0, len(ptext), cap_pos)
        errors2 = list(result2.aErrors)
        check(len(errors2) == 1, "expected 1 Writer error in second sentence, got %d" % len(errors2))
        check({e.aRuleIdentifier for e in errors2} == {"DIACRITICS_02"},
              "Writer second-sentence rules")
        for error in errors2:
            check(slice_utf16(ptext, error.nErrorStart, error.nErrorLength) == "Capitulo",
                  "Writer second-sentence absolute span")
        print("Writer checkSentenceAtPosition OK (second sentence, %d errors)" % len(errors2))

        check(not paragraph.isChecked(PROOFREADING), "paragraph unexpectedly checked")
        proofreading_iterator.startProofreading(doc, doc)
        for _ in range(100):
            if not proofreading_iterator.isProofreading(doc):
                break
            time.sleep(0.05)
        check(paragraph.isChecked(PROOFREADING),
              "startProofreading did not mark the paragraph as checked")
        print("Writer startProofreading OK")
    finally:
        doc.close(True)

    def writer_errors(sample, locale, build_document=None):
        doc = load_writer_doc()
        try:
            text = doc.getText()
            if build_document is not None:
                cursor = text.createTextCursor()
                build_document(doc, text, cursor)
            else:
                text.setString(sample)
            # Use a fresh cursor from the start: the cursor used to build a
            # document with fields ends up after the inserted text, so
            # gotoEnd(True) on it would select nothing and CharLocale would
            # not apply to the existing paragraph.
            cursor = text.createTextCursor()
            cursor.gotoStart(False)
            cursor.gotoEnd(True)
            cursor.CharLocale = locale
            iterator = doc.getFlatParagraphIterator(PROOFREADING, True)
            paragraph = iterator.getFirstPara()
            ptext = paragraph.getText()
            if sample is not None:
                check(ptext == sample, "flat paragraph text: %r" % ptext)
            if "Capitulo" in ptext:
                cap_index = ptext.index("Capitulo")
                paragraph_language = paragraph.getPrimaryLanguageOfText(
                    cap_index, cap_index + len("Capitulo"))
                check(paragraph_language.Language == locale.Language,
                      "paragraph language: got %r, want %r" % (
                          paragraph_language.Language, locale.Language))
            field_positions = list(paragraph.getPropertyValue("FieldPositions") or ())
            result = proofreading_iterator.checkSentenceAtPosition(
                doc, paragraph, ptext, locale, 0, len(ptext), 0)
            return list(result.aErrors), ptext, field_positions
        finally:
            doc.close(True)

    for locale, sample, expected_rule in (
        (Locale("it", "IT", ""), "Questo libro è più migliore di quello.", "ST_01_003"),
        (Locale("da", "DK", ""), "Det er tilsidst blevet en standart for os.",
         "standart_standard"),
        (Locale("sk", "SK", ""), "Nevedel, koho dom kúpil.", "KOHO_CI"),
        (Locale("en", "US", ""), "Its a beautiful day.", "IT_IS"),
        (Locale("en", "GB", ""), "I like the movie theater.", "MOVIE_THEATER_CINEMA"),
        (Locale("ro", "RO", ""), "Eu veneau adesea la el.", "EU_VENEAU"),
        (Locale("fr", "FR", ""), "Il pas président.", "PRONSUJ_NONVERBE"),
        *((item[0], item[1], item[2]) for item in NEW_LANGUAGE_SENTENCES),
    ):
        errors, _, _ = writer_errors(sample, locale)
        rules = [e.aRuleIdentifier for e in errors]
        check(expected_rule in rules, "Writer %s-%s: %r missing in %r" % (
            locale.Language, locale.Country, expected_rule, rules))
        print("Writer checkSentenceAtPosition %s-%s OK (%d errors)" % (
            locale.Language, locale.Country, len(errors)))

    # Real Writer field: FieldPositions reaches the proofreader and no error
    # may span the field marker.
    def build_field_document(doc, text, cursor):
        text.setString("")
        text.insertString(cursor, "LA semana pasada ", False)
        field = doc.createInstance("com.sun.star.text.textfield.PageNumber")
        text.insertTextContent(cursor, field, False)
        text.insertString(cursor, " Capitulo 3 es malo.", False)

    errors, ptext, field_positions = writer_errors(
        None, Locale("es", "ES", ""), build_field_document)
    check(field_positions, "Writer returned no FieldPositions: %r" % ptext)
    rules = [e.aRuleIdentifier for e in errors]
    check(any(rule.startswith("DIACRITICS_02") for rule in rules),
          "Capitulo error missing with field: %r" % rules)
    for error in errors:
        for position in field_positions:
            check(not (error.nErrorStart <= position < error.nErrorStart + error.nErrorLength),
                  "error overlaps field marker at %d" % position)
    print("Writer field paragraph OK (FieldPositions=%r, %d errors)" % (
        field_positions, len(errors)))


def install_extension(oxt, profile):
    subprocess.run(["unopkg", "-env:UserInstallation=file://" + str(profile), "add",
                    "--log-file", str(profile / "unopkg.log"), str(oxt)], check=True)


class office:
    """Run a private headless LibreOffice; "with" gives its component context.

    A class because contextlib cannot handle UNO exceptions.
    """

    def __init__(self, profile):
        self.soffice_log = profile / "soffice.log"
        self.ext_log = profile / "extension.log"
        self.profile = profile
        self.ctx = None
        self.proc = None

    def __enter__(self):
        port = free_port()
        env = os.environ.copy()
        env.setdefault("LIBLANGUAGE_LO_LOG", str(self.ext_log))
        with open(self.soffice_log, "wb") as log:
            self.proc = subprocess.Popen([
                "soffice", "--headless", "--invisible", "--nologo", "--nodefault",
                "--norestore", "--nofirststartwizard",
                "-env:UserInstallation=file://" + str(self.profile),
                "--accept=socket,host=127.0.0.1,port=%d;urp;" % port,
            ], stdout=log, stderr=subprocess.STDOUT, env=env)
        try:
            self.ctx = connect(port)
        except Exception:
            self.stop(failed=True)
            raise
        return self.ctx

    def __exit__(self, kind, value, traceback):
        self.stop(failed=kind is not None)
        return False

    def stop(self, failed):
        if failed:
            for title, path in (("soffice", self.soffice_log), ("extension", self.ext_log)):
                if path.exists():
                    print("--- %s log ---" % title, file=sys.stderr)
                    print(path.read_text(errors="replace")[-4000:], file=sys.stderr)
        try:
            if self.ctx is not None:
                self.ctx.ServiceManager.createInstanceWithContext(
                    "com.sun.star.frame.Desktop", self.ctx).terminate()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oxt", type=Path, default=DEFAULT_OXT)
    parser.add_argument("--keep-profile", action="store_true")
    args = parser.parse_args(argv)
    oxt = args.oxt.resolve()
    if not oxt.is_file():
        print("missing %s; run tools/build_oxt.py first" % oxt, file=sys.stderr)
        return 2

    profile = Path(tempfile.mkdtemp(prefix="lllo-profile-"))
    try:
        install_extension(oxt, profile)
        with office(profile) as ctx:
            test_component(ctx)
            test_service_manager(ctx)
            test_spellchecker(ctx)
            test_writer(ctx)
        print("ALL TESTS PASSED")
        return 0
    finally:
        if not args.keep_profile:
            shutil.rmtree(profile, ignore_errors=True)
        else:
            print("kept profile:", profile)


if __name__ == "__main__":
    sys.exit(main())
