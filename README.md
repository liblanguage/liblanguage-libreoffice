# liblanguage Grammar Checker for LibreOffice

A LibreOffice extension that exposes [liblanguage](../../liblanguage) as a
grammar checker for LibreOffice Writer. It implements the standard UNO
`com.sun.star.linguistic2.Proofreader` service, so Writer provides its native
grammar checking UI: coloured underlines, the suggestion context menu and the
native spelling/grammar dialog.

The project lives in its own repository, next to the `liblanguage` checkout.

**Status:** v0.3.5, validated on LibreOffice 26.2.7.3 (Fedora 44, x86_64,
Python 3.14 / `libreoffice-pyuno`).

## Features

- **Native Writer integration:** implements `XProofreader` /
  `XSupportedLocales` and uses the standard UNO proofreading interface.
- **Six languages:** English, Spanish, Galician, Italian, Danish and Slovak.
  Supported languages are discovered from the bundled data packs
  (`data/<code>/grammar.xml`), and the build script probes the compiled
  liblanguage library so only loadable packs are packaged. Adding a language
  with a complete data pack and C loader does not require changing the
  extension.
- **Correct UTF-16 offsets:** liblanguage reports UTF-8 byte offsets; the
  extension converts them to the UTF-16 code-unit offsets LibreOffice expects,
  including text containing non-BMP characters (e.g. emojis).
- **Underline colours:** `LineColor` is set per error category: red for
  spelling/diacritics/confusions, blue for typography/casing/punctuation and
  orange for grammar.
- **Field and footnote awareness:** errors spanning marks in
  `FieldPositions`/`FootnotePositions` are skipped so suggestions cannot
  modify fields or footnote anchors.
- **No duplicate spelling:** liblanguage's synthetic Morfologik spelling rules
  (`MORFOLOGIK_RULE_ES`, `MORFOLOGIK_RULE_EN_US`) are filtered out. Writer
  already spell-checks with Hunspell (including the user's personal
  dictionaries), so the proofreader reports grammar and typography only.
- **Session rule ignoring:** `ignoreRule()` and `resetIgnoreRules()` are
  supported.
- **Lazy, shared engine and LRU cache:** one native engine is shared across
  component instances; language packs are loaded on first use and up to 200
  parsed paragraphs are cached.
- **Automatic activation:** in a fresh profile the checker is automatically
  selected for its supported languages. If another grammar checker is active
  for a language, select **liblanguage** under
  *Tools > Options > Language Settings > Writing Aids* (LibreOffice uses one
  grammar checker per language).

## Repository layout

| Path | Purpose |
|---|---|
| `extension/ll_proofreader.py` | Python UNO component `org.liblanguage.LibreOfficeProofreader` |
| `extension/META-INF/manifest.xml` | Extension manifest |
| `extension/description.xml` | Extension metadata (v0.3.5) |
| `extension/Linguistic.xcu` | `GrammarCheckers` registration (Lightproof/Grammalecte convention) |
| `extension/package-description.txt` | Package description |
| `tools/build_oxt.py` | Packages the extension into an `.oxt` using the sibling `liblanguage` tree |
| `tests/run_uno_test.py` | Headless end-to-end test with an isolated LibreOffice profile |
| `docs/design.md` | Design notes, LibreOffice integration details, benchmarks and roadmap |

## Requirements

- A built `liblanguage` checkout in `../liblanguage` (sibling directory) with
  `build/liblanguage.so.0`, `bindings/python/liblanguage.py` and `data/`.
- LibreOffice with Python UNO support (on Fedora: `libreoffice-pyuno`;
  `soffice`, `unopkg` and a Python 3 with `uno` available).
- Runtime libraries used by the native liblanguage library: PCRE2
  (`libpcre2-8`) and libxml2 (plus their usual dependencies).

## Build and test

```console
cd ~/Proyectos/Poc/liblanguage-libreoffice
python3 tools/build_oxt.py
python3 tests/run_uno_test.py
```

`tools/build_oxt.py` stages the extension, copies the Python binding, the
native library and all language packs that the compiled library can load, and
writes `dist/liblanguage-libreoffice.oxt`. The test installs that `.oxt` into a
temporary LibreOffice profile, starts a private headless `soffice` instance
with a UNO socket, and verifies:

- component metadata, 44 advertised locales and `hasLocale()`;
- direct proofreading in all six languages, including suggestions and colours,
  UTF-16 offsets with emoji, and `ignoreRule`/`resetIgnoreRules`;
- filtering of `MORFOLOGIK_RULE_*` spelling rules;
- `FieldPositions`/`FootnotePositions` handling, including a real Writer
  document with a page-number field;
- service-manager discovery/configuration for all supported languages;
- Writer `ProofreadingIterator.checkSentenceAtPosition()` and
  `startProofreading()` in all six languages.

Expected final line: `ALL TESTS PASSED`.

## Install in LibreOffice

Close LibreOffice first, or use *Tools > Extension Manager > Add* from the
GUI:

```console
unopkg add dist/liblanguage-libreoffice.oxt
unopkg list
unopkg remove org.liblanguage.libreoffice
```

Check *Tools > Options > Language Settings > Writing Aids* for **liblanguage**
under grammar checking. In Writer, write text in one of the supported
languages; errors are underlined and suggestions are available from the context
menu and the native grammar dialog.

## Limitations

- **Linux x86_64 only for now:** the build script packages
  `build/liblanguage.so.0`. Windows/macOS need platform-specific native
  libraries and packaging; Flatpak/Snap require verifying the Python UNO
  provider and bundled native library.
- **No persistent options yet:** there is no options dialog or persistent
  rule/category configuration; `ignoreRule` state lasts for the session.
- **English performance:** English is still the heaviest language (5,572
  rules plus OpenNLP models), though liblanguage's latest fast-regex/matcher
  work brought it to roughly 0.56 s lazy load, ~9 ms for a 20-character
  sentence, ~16.5 ms for a 73-character sentence and ~130 ms for a
  592-character paragraph (8 sentences). The whole paragraph is still checked
  at once (same approach as LibreOffice's built-in LanguageTool checker), and
  the cache only helps when the same text is checked again. See
  `docs/design.md` for the benchmark and options.
- **Spelling cost:** filtering synthetic spelling rules avoids duplicate
  underlines, but the speller still runs inside `ll_check()` and its cost is
  still paid. Using liblanguage's speller in LibreOffice would require an
  `XSpellChecker` implementation; avoiding its cost would need a C API option
  to skip the synthetic rule.
- **Field/footnote markers:** LibreOffice only reports the start position of
  fields and footnotes, not their expanded length. Errors crossing a marker are
  skipped, but an error entirely inside expanded field text could still pass.
- **License:** the source license for this extension is still to be chosen.
  Bundled upstream data keeps its own licenses (LanguageTool / pos-dict
  LGPL-2.1; OpenNLP and AvsAn data Apache-2.0).

## Documentation

See [`docs/design.md`](docs/design.md) for the architecture, UNO/Writer
integration details, proofreading data mapping, implementation alternatives,
benchmarks, risks and roadmap.
