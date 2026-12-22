# Offline Grammar Checker for LibreOffice

A LibreOffice extension that checks grammar and spelling in Writer on your own
computer: the text is never sent anywhere. In Spanish it is called *Corrector
gramatical sin conexión*. It uses the
[liblanguage](https://github.com/liblanguage/liblanguage) library and the rules
and dictionaries of LanguageTool, but it is not an official LanguageTool
product. The names of the files, the repository and the identifiers keep
`liblanguage`.

It implements the standard UNO
`com.sun.star.linguistic2.Proofreader` service, so Writer provides its native
grammar checking UI: coloured underlines, the suggestion context menu and the
native spelling/grammar dialog.

The project lives in its own repository, next to the `liblanguage` checkout.

**Status:** v0.9.0, validated on LibreOffice 26.2.7.3 (Fedora 44, x86_64,
Python 3.14 / `libreoffice-pyuno`).

## Features

- **Native Writer integration:** implements `XProofreader` /
  `XSupportedLocales` and uses the standard UNO proofreading interface.
- **Native spell checker (`XSpellChecker`):** exposes liblanguage's bundled
  dictionaries through the standard UNO `SpellChecker` service for every
  language except Galician and Danish (75 advertised locales). It shares the
  same engine and loaded language packs as the grammar checker, handles
  elisions/hyphenated words and LibreOffice's temporary spelling properties,
  and lets the LibreOffice dispatcher apply personal/negative dictionaries and
  IgnoreAll entries. Galician and Danish remain grammar-only because
  liblanguage's public speller does not expose their internal Hunspell backend.
- **Thirteen languages plus regional variants:** English (US/GB/AU/CA/NZ/ZA),
  Spanish, Galician, French, Italian, Portuguese (PT/BR/AO/MZ), German
  (DE/AT/CH), Catalan (and Valencian), Romanian, Danish, Slovak, Asturian and
  Breton. The languages offered are those with a pack, included in the
  extension (`data/<code>/`) or downloaded by the user. The
  build script probes the compiled liblanguage library so only loadable packs
  are packaged. Regional locales select the corresponding liblanguage
  variant code (for example `en-GB`, `pt-BR`, `de-CH` or `ca-ES-valencia`),
  loading variant-specific rules and dictionaries.
  The French pack loads 6,984 grammar/style rules (including 1,673 main
  `style.xml` rules) and 17,872 examples; French spelling is skipped like the
  other languages (`include_spelling=False`).
- **LanguageTool-style filtering and native rules:** the extension uses
  liblanguage defaults (`include_picky=False`, overlapping matches cleaned via
  rule priorities/`CleanOverlappingFilter`). liblanguage also provides
  Java-style native rules, so generic punctuation/whitespace/casing rules
  (`WHITESPACE_RULE`, `UPPERCASE_SENTENCE_START`, `DOUBLE_PUNCTUATION`, ...)
  and English `EN_A_VS_AN`/`EN_WORD_COHERENCY` are reported automatically.
- **Two packages:** the complete one (79 MB) includes every language and needs
  no connection; the lite one (1.2 MB) includes none. *Tools > Options >
  Language Settings > Offline Grammar Checker* installs and removes languages one by one,
  and they work without restarting LibreOffice.
- **Downloads only on request:** languages come over HTTPS from the liblanguage
  release on GitHub that the extension was made for, and only when the user
  presses *Install*. Each file must have the SHA-256 written in the extension
  (`languages.json`); otherwise it is discarded and the previous one stays. The
  packs are in the LibreOffice profile (`user/liblanguage/`), so updating the
  extension keeps them. The page is in English and Spanish.
- **Single-file language bundles:** each language is packaged with
  `ll-data bundle` as a `language.llpack` bundle (compiled grammar and
  disambiguation packs, dictionaries, OpenNLP models, SRX, wordlists,
  embedded licenses and a `manifest.json` with language/license/provenance/
  source). Upstream `LICENSE-*`/`NOTICE-*` files are also kept beside each
  bundle in the `.oxt`.
- **Sentence-scoped checks:** each Writer callback checks only the current
  sentence slice (`ll_check_sentence`), returns errors relative to the whole
  paragraph and reports the sentence end / next sentence start. This honours
  the `XProofreader` contract, avoids whole-paragraph latency and gives
  mixed-language paragraphs the correct locale per sentence.
- **Correct UTF-16 offsets:** liblanguage reports UTF-8 byte offsets; the
  extension converts them to the UTF-16 code-unit offsets LibreOffice expects,
  including text containing non-BMP characters (e.g. emojis).
- **Underline colours:** `LineColor` is set per error category: red for
  spelling/diacritics/confusions, blue for typography/casing/punctuation and
  orange for grammar.
- **Field and footnote awareness:** errors spanning marks in
  `FieldPositions`/`FootnotePositions` are skipped so suggestions cannot
  modify fields or footnote anchors.
- **No duplicate spelling:** spelling is handled by the separate native
  `XSpellChecker` component (or by Writer's Hunspell where our speller is not
  available/selected). The grammar proofreader calls liblanguage with
  `CheckOptions(include_spelling=False, max_suggestions=10)`, so its synthetic
  single-word spelling rule is **skipped entirely** and cannot duplicate
  spelling underlines; multi-token spelling rules in XML still run as grammar
  style rules.
- **Choice of rules:** the *Rules* tab of the options page lists the rules of each
  language, with a search and a filter by category, to disable them or to enable those that are off by
  default. A disabled category stays so for the rules that a new version adds.
  The choice is for all the variants of a language, and the open
  documents are checked again when the dialog is accepted.
- **Persistent ignored rules:** `ignoreRule()` and `resetIgnoreRules()` are
  supported and persisted per language/global in
  `<user config>/liblanguage_ignored_rules.json`, like the choice of rules; the
  native *Ignore rule* action survives Writer restarts. The *Rules* tab shows
  the ignored rules as disabled and can enable them again. Checking a document
  again (*Recheck Document*) forgets the ignored rules, but not the choices of
  the tab.
- **Lazy, shared engine and LRU cache:** one native engine is shared across
  component instances; language packs are loaded on first use and up to 200
  parsed paragraphs are cached.
- **Automatic activation:** in a fresh profile both the grammar checker and
  the native spellchecker are automatically selected for their supported
  languages. If another grammar/spelling checker is active for a language,
  select **Offline Grammar Checker** under *Tools > Options > Language Settings > Writing
  Aids* (LibreOffice uses one checker per language).

## Repository layout

| Path | Purpose |
|---|---|
| `extension/ll_proofreader.py` | Python UNO components `org.liblanguage.LibreOfficeProofreader` and `org.liblanguage.LibreOfficeSpellChecker` |
| `extension/META-INF/manifest.xml` | Extension manifest |
| `extension/ll_languages.py` | Language packs: catalog, download, verification and removal (no UNO) |
| `extension/ll_options.py`, `extension/dialogs/`, `extension/OptionsDialog.xcu` | Options page to install and remove languages |
| `extension/ll_rules.py` | The rules that the user chose or ignored: file and check options (no UNO) |
| `extension/ll_rules_page.py` | The *Rules* tab of the options page |
| `extension/ll_layout.py` | Size and place of the controls of the options page |
| `extension/images/` | Check boxes of the list of rules |
| `extension/languages.json` | Size and SHA-256 of each published language pack (written by `tools/update_catalog.py`) |
| `extension/description.xml` | Extension metadata (v0.9.0) |
| `extension/Linguistic.xcu` | `GrammarCheckers` registration (Lightproof/Grammalecte convention) |
| `extension/description-*.txt` | Text shown by the extension manager |
| `tools/build_oxt.py` | Packages the extension into an `.oxt` using the `liblanguage` tree and raw language data |
| `tools/update_catalog.py` | Updates `languages.json` from a liblanguage release |
| `tools/build_native.sh` | Builds the packaged library so that it works in other distributions (Docker) |
| `tests/check_distributions.sh` | Checks a sentence with a built `.oxt` in Ubuntu 22.04, Debian 12 and Fedora 44 (Docker) |
| `tests/test_languages.py` | Unit tests of the downloads, against a local server |
| `tests/test_rules.py` | Unit tests of the choices of rules |
| `tests/test_layout.py` | Unit tests of the places of the controls |
| `tests/run_rules_test.py` | Headless end-to-end test of the *Rules* tab |
| `tests/run_options_test.py` | Headless end-to-end test of the options page and the lite package |
| `tests/run_uno_test.py` | Headless end-to-end test with an isolated LibreOffice profile |
| `.github/workflows/ci.yml` | CI: builds pinned `liblanguage` + `liblanguage-data` and runs the UNO tests |
| `.github/workflows/release.yml` | Tag-driven release (`v*`): builds, tests and publishes both `.oxt` packages + SHA-256 assets |
| `docs/design.md` | Design notes, LibreOffice integration details, benchmarks and roadmap |
| `LICENSE` | Extension source license (LGPL-2.1-or-later) |
| `THIRD_PARTY_NOTICES.md` | Upstream component/data licenses and notices |

## Requirements

- The [liblanguage](https://github.com/liblanguage/liblanguage) checkout
  (pinned for CI/releases to tag `v0.3.0`) built in `../liblanguage`, with
  `build/liblanguage.so`, `bindings/python/liblanguage.py` and `build/ll-data`,
  and also the library that is packaged, `build-packs/liblanguage.so`. It is
  built without libxml2 (`-DLL_USE_XML=OFF`), either with
  `tools/build_native.sh ../liblanguage` (Docker; the result works in other
  distributions) or, to use it only on the same computer, with CMake.
- Raw language data from
  [liblanguage-data](https://github.com/liblanguage/liblanguage-data) (pinned
  tag `data-2026.12.1-lt68`), either fetched into `../liblanguage/data` with
  `python3 scripts/fetch_data.py` or checked out as `../liblanguage-data`.
  `tools/build_oxt.py` also accepts `--liblanguage DIR` and `--data-root DIR`.
  Note that liblanguage itself no longer commits raw data.
- LibreOffice with Python UNO support (on Fedora: `libreoffice-pyuno`; on
  Ubuntu/Debian: `libreoffice-writer` and `python3-uno`; `soffice`, `unopkg`
  and a Python 3 with `uno` available).
- Runtime libraries used by the packaged library: glibc 2.34 or newer, PCRE2
  (`libpcre2-8`) and zlib. Build dependencies: CMake, Ninja, pkg-config,
  libxml2, zlib and Python 3.

## Build and test

```console
cd ~/Proyectos/liblanguage/liblanguage-libreoffice
tools/build_native.sh ../liblanguage
python3 tools/build_oxt.py
python3 tools/build_oxt.py --lite
python3 tests/test_languages.py
python3 tests/test_rules.py
python3 tests/test_layout.py
python3 tests/run_uno_test.py
python3 tests/run_options_test.py
python3 tests/run_rules_test.py
python3 tests/run_options_test.py --published   # downloads a language from GitHub
tests/check_distributions.sh
```

`tools/build_oxt.py` stages the extension, copies the Python binding and the
native library (`build-packs/liblanguage.so`), builds one
`language.llpack` bundle per loadable language with `ll-data bundle` (stored
uncompressed inside the ZIP; the `.oxt` ZIP itself provides compression), and
writes `dist/liblanguage-libreoffice.oxt`. Before bundling, it verifies each
`data/<lang>/manifest.json` (size and SHA-256 of every file), and it places
`LICENSE`, `LICENSE-liblanguage.txt` and `THIRD_PARTY_NOTICES.md` at the
extension root. Upstream license/notice files are kept beside each bundle.
The test installs that `.oxt` into a
temporary LibreOffice profile, starts a private headless `soffice` instance
with a UNO socket, and verifies:

- component metadata, 80 proofreader locales and 75 native spellchecker
  locales, plus `hasLocale()`;
- native spellchecker validity, failure types, suggestions, `en-US`/`en-GB`
  variants, elisions/hyphenated compounds, temporary properties
  (`IsSpellUpperCase`, `IsSpellWithDigits`, `MaxNumberOfSuggestions`),
  `XSetSpellAlternatives` and `LinguisticServiceManager` dispatcher
  integration;
- direct proofreading in every language except Asturian, plus regional variants,
  including suggestions and colours, native rules, UTF-16 offsets with emoji,
  sentence boundaries, mixed-language sentences and
  `ignoreRule`/`resetIgnoreRules` (persisted across component instances);
- skipping the synthetic spelling rule via
  `CheckOptions(include_spelling=False)` (no spelling errors returned);
- `FieldPositions`/`FootnotePositions` handling, including a real Writer
  document with a page-number field;
- service-manager discovery/configuration for all supported languages;
- Writer `ProofreadingIterator.checkSentenceAtPosition()` per sentence and
  `startProofreading()` in the same languages and variants.

Expected final line: `ALL TESTS PASSED`.

## Releases and CI

Pushing a `v*` tag whose name matches `<version>` in
`extension/description.xml` (for example `v0.9.0`) runs
`.github/workflows/release.yml`. The workflow:

1. checks out `liblanguage/liblanguage` at `v0.3.0` and
   `liblanguage/liblanguage-data` at `data-2026.12.1-lt68` (both pinned in the
   workflow `env`);
2. builds liblanguage in Release and packages the complete and the lite
   extension with `tools/build_oxt.py`;
3. runs the tests, including a download from GitHub;
4. publishes the GitHub Release with `liblanguage-libreoffice.oxt`,
   `liblanguage-libreoffice-lite.oxt` and their `.sha256` files.

`ci.yml` runs the same build and tests for pushes to `main` and pull requests.
Update the pinned repository refs in both workflows when upgrading
liblanguage or the data snapshot, and run `python3 tools/update_catalog.py
<liblanguage tag>`: the release must be published first, because the catalog has
the SHA-256 of its files. Never replace the files of a published release.

## Install in LibreOffice

Close LibreOffice first, or use *Tools > Extension Manager > Add* from the
GUI. Download one of the two packages from
[Releases](https://github.com/liblanguage/liblanguage-libreoffice/releases):

- `liblanguage-libreoffice-lite.oxt`: then choose the languages in *Tools >
  Options > Language Settings > Offline Grammar Checker*.
- `liblanguage-libreoffice.oxt`: every language, for computers without a
  connection.

They are the same extension: installing one replaces the other, and the
downloaded languages stay. Uninstalling it does not delete them; remove them
before in the options page. Or install a local build:

```console
unopkg add dist/liblanguage-libreoffice.oxt
unopkg list
unopkg remove org.liblanguage.libreoffice
```

Check *Tools > Options > Language Settings > Writing Aids* for **Offline Grammar Checker**
under grammar checking. In Writer, write text in one of the supported
languages; errors are underlined and suggestions are available from the context
menu and the native grammar dialog.

## Limitations

- **Linux x86_64 only for now:** the build script packages the current
  `build-packs/liblanguage.so`. Windows/macOS need platform-specific native
  libraries and packaging; Flatpak/Snap require verifying the Python UNO
  provider and bundled native library.
- **English/French performance:** English remains the heaviest language
  (5,627 rules in the default/US variant plus OpenNLP models), and French has
  the largest XML rule set (6,984 rules including 1,673 style rules), though
  liblanguage's fast-regex/matcher work and first-token/POS rule index keep
  checks interactive (approximately ~0.55–1.6 s lazy load for English/French,
  ~6–25 ms for a short sentence and ~55–115 ms for a ~170–590-character
  paragraph, `include_spelling=False`; timings vary with machine load).
  liblanguage's French speller is intentionally disabled by the extension;
  enabling it on a paragraph with many misspelled words takes several seconds
  for suggestions.
  Checks are sentence-scoped (Writer calls the proofreader per sentence range),
  and the LRU cache stores parsed sentences; typing in one sentence re-checks
  that sentence when Writer calls it, while the rest can stay cached. See
  `docs/design.md` for the benchmark and options.
- **Spelling integration:** the native `XSpellChecker` covers every language
  except Galician and Danish, whose spelling still relies on LibreOffice's
  built-in Hunspell because liblanguage's public speller API does not expose
  their optional Hunspell backend. German spelling needs the system's
  `libhunspell`: without it the German checker accepts every word. LibreOffice
  handles personal dictionaries, IgnoreAll and negative user dictionaries
  through its dispatcher. Spell validation is very fast (~0.003 ms per word in
  C); suggestion generation is heavier for French (tens to ~155 ms per unknown
  word) and is cached by the extension (512 entries). Using the spellchecker
  loads the same language pack as grammar checking (see the memory notes
  above).
- **Field/footnote markers:** LibreOffice only reports the start position of
  fields and footnotes, not their expanded length. Errors crossing a marker are
  skipped, but an error entirely inside expanded field text could still pass.
- **Java rules:** liblanguage implements LanguageTool's Java rules natively,
  except the n-gram and remote/AI rules (see `liblanguage/docs/08-java-rules.md`).
- **License:** extension code is LGPL-2.1-or-later; `LICENSE`,
  `LICENSE-liblanguage.txt` and `THIRD_PARTY_NOTICES.md` are included in the
  `.oxt`. Bundled upstream data keeps its own licenses (LanguageTool /
  pos-dict LGPL-2.1-or-later; OpenNLP and AvsAn data Apache-2.0; French POS
  dictionary CC-BY-SA-4.0 and French lexique/Hunspell lists MPL-2.0).

## Documentation

See [`docs/design.md`](docs/design.md) for the architecture, UNO/Writer
integration details, proofreading data mapping, implementation alternatives,
benchmarks, risks and roadmap.
