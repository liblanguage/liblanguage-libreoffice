# Design and Integration Notes

This document describes how the LibreOffice extension integrates liblanguage
into Writer, the data mapping decisions, implementation alternatives,
measured performance, known limitations and next steps.

Validated environment: LibreOffice **26.2.7.3** (`620(Build:3)`, Fedora 44,
x86_64), Python 3.14.10, `libreoffice-pyuno-26.2.7.3`, `liblanguage` 0.4.0
(ABI version 1) with its Python binding `bindings/python/liblanguage.py`.
Extension **v0.10.0**.

## 1. How LibreOffice integrates a grammar checker

### 1.1 Extension format

A LibreOffice extension is a ZIP archive with the `.oxt` extension containing:

- `description.xml`: identifier, version, display name, dependencies.
- `META-INF/manifest.xml`: declares the media type of every component.
- The component code and optional configuration files.

`unopkg add file.oxt` (or *Tools > Extension Manager > Add*) extracts the
archive into the user profile under `uno_packages/cache/.../file.oxt/`, so
`__file__` in the Python component points to the extracted directory and
bundled data/libraries can be located relative to it.

The Python UNO component is declared in the manifest as:

```xml
<manifest:file-entry manifest:full-path="ll_proofreader.py"
    manifest:media-type="application/vnd.sun.star.uno-component;type=Python"/>
```

and registers its implementation with `unohelper.ImplementationHelper`:

```python
g_ImplementationHelper = unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(
    LlProofreader,
    "org.liblanguage.LibreOfficeProofreader",
    ("com.sun.star.linguistic2.Proofreader",),
)
```

### 1.2 Implemented UNO interfaces

- `com.sun.star.linguistic2.XProofreader`:
  - `doProofreading(aDocumentIdentifier, aText, aLocale,
    nStartOfSentencePosition, nSuggestedBehindEndOfSentencePosition,
    aProperties) -> ProofreadingResult`
  - `ignoreRule(aRuleIdentifier, aLocale)`
  - `resetIgnoreRules()`
  - `isSpellChecker() -> boolean`
  - inherits from `XSupportedLocales`: `getLocales()`, `hasLocale(aLocale)`.
- `XServiceInfo`, `XServiceName` and `XServiceDisplayName` for registration and
  the name shown in *Writing Aids*.

**Constructor caveat:** LibreOffice instantiates proofreader services with
`createInstanceWithArgumentsAndContext`, passing hidden extra arguments. The
Python constructor must accept them (`def __init__(self, ctx, *args)`);
otherwise UNO call mapping fails and can crash the office process.

### 1.3 Discovery, configuration and the "one checker per language" rule

The conventional configuration file is `Linguistic.xcu`, declaring a
`GrammarCheckers/<implementation-name>` node with a `Locales` list under
`org.openoffice.Office/ServiceManager`. In LO 26.2 this file is **not strictly
required** to discover a new proofreader: an `.oxt` without `Linguistic.xcu`
was still detected and selected. The discovery path is:

- `LngSvcMgr::UpdateAll()` (`linguistic/source/lngsvcmgr.cxx`) enumerates
  components implementing `com.sun.star.linguistic2.Proofreader`, reads their
  locales via `XSupportedLocales.getLocales()` and populates
  `ServiceManager/GrammarCheckerList/<bcp47>` (comparing with
  `LastFoundGrammarCheckers`).
- `GrammarCheckingIterator` (`linguistic/source/gciterator.cxx`) selects the
  checker for a locale from `GrammarCheckerList`, using BCP-47 fallbacks.
- **Only the first service in the list is used for each language.**
- The *Tools > Options > Language Settings > Writing Aids* page
  (`cui/source/options/optlingu.cxx`) lists available checkers and writes the
  chosen one to `GrammarCheckerList`.

Consequences:

- In a fresh profile, a newly installed extension is added and selected
  automatically for its advertised locales.
- In an existing profile with another checker configured for one of those
  languages (e.g. LibreOffice's built-in `LanguageToolGrammarChecker` or the
  LanguageTool extension), the new checker is appended after it; the user must
  select **Offline Grammar Checker** in *Writing Aids*.
- LibreOffice 26.2 ships its own `org.openoffice.lingu.LanguageToolGrammarChecker`
  in C++ (`libLanguageToollo.so`), which talks REST to a local LanguageTool
  server. It is available but disabled by default, so it does not interfere in
  a fresh profile.

`Linguistic.xcu` is kept for convention and compatibility with older versions.

### 1.4 Locales and language discovery

`ll_proofreader.py` offers the languages with a pack: a `language.llpack` bundle in `data/<code>/` of the
extension, or a downloaded one in the profile (see 3.2). The build
script only packages packs that the compiled native library can actually load
(`ll_engine_load_language` probe), so a work-in-progress data directory in the
liblanguage tree is never advertised.

With every language, `getLocales()` advertises **80 locales**:

- plain `es`, `gl`, `fr`, `it`, `da`, `sk`, `en`, `ro`, `ast`, `br`, `pt`, `de`,
  `ca`;
- 21 regional Spanish variants (`es-ES`, `es-MX`, ...);
- `fr-FR`/`fr-BE`/`fr-CA`/`fr-CH`/`fr-LU`/`fr-MC`;
- `gl-ES`, `it-IT`/`it-CH`/`it-SM`/`it-VA`, `da-DK`/`da-GL`, `sk-SK`,
  `ro-RO`/`ro-MD`;
- `en-US`/`en-GB`/`en-AU`/`en-CA`/`en-NZ`/`en-IE`/`en-ZA`/`en-IN`/`en-SG`;
- `ast-ES`, `br-FR`,
  `pt-PT`/`pt-BR`/`pt-AO`/`pt-MZ`/`pt-CV`/`pt-GW`/`pt-ST`/`pt-TL`,
  `de-DE`/`de-AT`/`de-CH`/`de-LU`/`de-LI`/`de-BE`,
  `ca-ES`/`ca-AD`/`ca-FR`/`ca-IT`;
- `ca-ES-valencia`. LibreOffice passes tags like this one as
  `Locale("qlt", "ES", "ca-ES-valencia")`: `Language` is not `ca`, and the tag is
  in `Variant` (`_TAG_VARIANTS`).

`hasLocale()` accepts any country/region for those base languages. Including
the plain locales also populates their keys in `GrammarCheckerList`, which makes BCP-47 fallbacks work for any
regional variant.

`_check_language_code()` selects liblanguage's regional variant codes
(`_LANGUAGE_VARIANTS`): `en-GB`, `en-AU`, `en-CA`, `en-NZ` and `en-ZA`; `pt-PT`,
`pt-BR`, `pt-AO` and `pt-MZ`; `de-DE` (also Belgium and Luxembourg), `de-AT` and
`de-CH` (also Liechtenstein); `ca-ES-valencia`. Other locales use the base code
(for English, the US rules and dictionary). French locales use the base
`fr` code. The Python binding resolves variant codes to the bundled `data/en`
pack; liblanguage then loads the variant's grammar/style extras and speller
dictionary.

### 1.5 Writer proofreading flow

- `GrammarCheckingIterator` has a worker thread that dequeues paragraphs or
  sentences and calls `doProofreading(...)` on the active checker.
- `aText` contains the **whole paragraph**. `nStartOfSentencePosition` is the
  requested sentence start and `nSuggestedBehindEndOfSentencePosition` is an
  estimate computed with LibreOffice's `BreakIterator`. `aProperties` includes
  `FieldPositions`, `FootnotePositions`, `SortedTextId`,
  `DocumentElementsCount` and `ProofInfo`.
- `GrammarCheckingIterator::ProcessResult` turns returned errors into text
  markup: one markup per error (`nErrorType`, `nErrorStart`, `nErrorLength`,
  optional properties such as `LineColor`/`LineType`) plus one `SENTENCE`
  markup covering the processed range.
- The next range to check is `nStartOfNextSentencePosition`; if it is before
  the end of the text, the iterator enqueues another call starting there.
- The context menu, *Ignore rule* action and native grammar dialog all use
  these markups and callbacks.
- Both `checkSentenceAtPosition` (context menu / dialog) and
  `startProofreading` (document check) take this path.

## 2. Proofreading data model and mapping

### 2.1 UNO structures

`ProofreadingResult`:

| Field | Use |
|---|---|
| `aDocumentIdentifier` | copied from the request |
| `aText` | copied from the request (whole paragraph) |
| `aLocale` | locale from the request |
| `nStartOfSentencePosition` | requested start position |
| `nBehindEndOfSentencePosition` | index after the character ending the sentence (UTF-16 units) |
| `nStartOfNextSentencePosition` | start of the next sentence to check |
| `aErrors` | `sequence<SingleProofreadingError>` |
| `aProperties` | extra properties; empty |
| `xProofreader` | reference to the component instance |

`SingleProofreadingError`:

| Field | Use in this extension |
|---|---|
| `nErrorStart`, `nErrorLength` | offsets/length in **UTF-16 code units** in `aText` |
| `nErrorType` | `TextMarkupType.PROOFREADING` (= 2) |
| `aRuleIdentifier` | base rule id (`DIACRITICS_01`, without the `[2]` suffix) |
| `aShortComment` | liblanguage `short_message`, falling back to `message` |
| `aFullComment` | liblanguage `message` |
| `aSuggestions` | liblanguage suggestions, capped at 10 |
| `aProperties` | one `LineColor` `PropertyValue` per error (int32 RGB) |

### 2.2 UTF-8 byte offsets to UTF-16 code units

liblanguage returns `from`/`to` as **UTF-8 byte offsets** (exposed by the Python
binding as `Match.start`/`Match.end`). UNO strings use **UTF-16 code units**
(`sal_Unicode` indices), while Python indexes Unicode code points.

The extension builds cumulative tables per Python character
(`_offset_tables`) mapping character index to UTF-8 byte offset and UTF-16
offset, then locates match boundaries with `bisect_left`. Example:

```
text: "Hola 😀 Capitulo 3."
"Capitulo" starts at:
  Python char index 6, UTF-8 byte 11, UTF-16 unit 8  (😀 is 2 UTF-16 units)
```

Without this conversion, underlines shift in text containing emojis or other
non-BMP characters. The test verifies `nErrorStart=8` and the extracted UTF-16
fragment `Capitulo`.

### 2.3 Sentence-range checking strategy

Writer calls `doProofreading` with the whole paragraph in `aText`,
`nStartOfSentencePosition` and `nSuggestedBehindEndOfSentencePosition`
(a sentence-end estimate from Writer's `BreakIterator`), both as UTF-16
offsets. The extension checks only the current sentence:

1. Convert the UTF-16 start/end hints to Python character indices using the
   paragraph offset table and extract the sentence slice.
2. Run `ll_check_sentence` (Python: `Engine.check_sentence`) on that slice with
   the current locale and `CheckOptions(include_spelling=False,
   max_suggestions=10)`. The slice is treated as a single sentence; liblanguage
   does not re-split it.
3. Map match spans back to paragraph UTF-16 offsets by adding the UTF-16 base
   offset of the slice; field/footnote positions from Writer are absolute
   paragraph offsets and are compared against those absolute spans.
4. Return `nBehindEndOfSentencePosition` at the end of the range and
   `nStartOfNextSentencePosition` after following whitespace. Writer then
   queues the next sentence (or finishes the paragraph).

Compared with the earlier whole-paragraph prototype (which returned one result
for the whole paragraph, like LibreOffice's built-in LanguageTool checker):

- errors are limited to the current sentence, matching the `XProofreader`
  contract;
- each callback does work proportional to the current sentence, not the whole
  paragraph;
- mixed-language paragraphs work because Writer calls each sentence with its
  locale, and only that sentence is checked;
- the LRU cache stores results per `(language, sentence)`, so repeated or
  unchanged sentences reuse cached matches;
- the trade-off is more UNO callbacks per paragraph, each shorter. The sentence
  boundary is Writer's `BreakIterator` suggestion; if it misplaces an
  abbreviation boundary, a future refinement could use liblanguage's SRX
  sentence analysis instead.

### 2.4 Rules, suggestions and ignoreRule

- liblanguage returns the full rule id (e.g. `DIACRITICS_01[2]`). The
  extension reports the base id (`DIACRITICS_01`) as `aRuleIdentifier`;
  suggestions are passed through as provided by liblanguage (already
  deduplicated and case-adjusted).
- `ignoreRule(rid, locale)` stores the id and its base id in a per-language set
  (or a global set when `locale.Language` is empty). Filtering happens while
  building errors. `resetIgnoreRules()` clears both sets. The sets are loaded
  once, shared by all the instances (`ll_rules.py`) and saved atomically after each change to
  `<PathSettings.UserConfig>/liblanguage_ignored_rules.json`
  (`{"version":1,"global":[...],"languages":{...}}`), so the native *Ignore
  rule* action survives Writer restarts; save/load failures are logged and do
  not break proofreading.
- The cache stores raw liblanguage matches, so changing ignored rules does not
  invalidate the cache; filtering is applied when errors are built.
- liblanguage load diagnostics (`Engine.diagnostics`) are appended to the
  optional log configured with `LIBLANGUAGE_LO_LOG`.

### 2.5 Underline colours

`TextMarkupDescriptor` documents `LineColor` as an int32 RGB value (sent via
`uno.Any("long", color)`). The extension uses the same palette as
LibreOffice's built-in `LanguageToolGrammarChecker`:

- red `0xFF0000` (`COL_LIGHTRED`) for `type == "misspelling"` or spelling /
  diacritics / confusion categories (`MISSPELLING`, `DIACRITICS`, `CONFUSIONS`,
  `MULTITOKEN_SPELLING`, `TYPOS`);
- blue `0x0000FF` (`COL_LIGHTBLUE`) for `type`
  `style`/`typographical`/`locale-violation` or typography / casing /
  punctuation categories (`CASING`, `PUNCTUATION`, `STYLE`, `TYPOGRAPHY`,
  `ACCURATE_TYPOGRAPHY`);
- orange `0xD16820` for everything else (grammar, agreement, etc.).

`LineType` (underline style: `WAVE`, `DASH`, `BOLDWAVE`, `BOLD`) is not forced,
so the user's Writer preference is preserved.

### 2.6 Field and footnote markers

Writer passes `FieldPositions` and `FootnotePositions` in `aProperties`:
UTF-16 sequences with the start position of each field or footnote anchor in
the expanded paragraph text (e.g. a page-number field leaves a ZWSP plus the
expanded text at the given position). The extension discards any error whose
span `[nErrorStart, nErrorStart + nErrorLength)` contains one of those
positions, so it does not offer replacements that could modify a field or
footnote anchor.

LibreOffice only reports the start position, not the expanded length of the
field; an error entirely inside expanded field text could still be reported.
`SortedTextId` and `DocumentElementsCount` are currently unused.

### 2.7 Synthetic spelling rules and liblanguage 0.2.0 options

liblanguage adds a synthetic spelling rule to `ll_check()` for each language
(Morfologik for Spanish, English variants, Italian, Slovak, Romanian and
French via `FR_SPELLING_RULE`; Hunspell for Galician/Danish), category `TYPOS`,
type `misspelling`, with suggestions (run-on/split, case conversion,
replacement pairs, etc.).

The extension calls the engine with
`CheckOptions(include_spelling=False, max_suggestions=10)`:

- Writer spell-checks through a separate `XSpellChecker` service (Hunspell or
  the native liblanguage checker described in 2.10) and has access to the
  user's personal dictionaries; returning liblanguage spelling errors from the
  proofreader would duplicate underlines and context-menu suggestions, and
  `isSpellChecker()` remains `false`.
- `include_spelling=False` tells the C API to **skip the synthetic rule
  entirely** (not just filter its results), so the speller cost is not paid.
  Measured on a 46-char misspelled Spanish sentence: ~69.5 ms by default vs
  ~2.8 ms with `include_spelling=False`; English 51 chars: ~54 ms vs ~9.4 ms.
- `max_suggestions=10` enforces Writer's suggestion cap in the engine itself.
- liblanguage also exposes a public speller for every language except `gl` and
  `da` (`ll_engine_get_speller`, `ll_speller_check/suggest`, add/remove
  word/ignore/prohibit lists), which the extension's native `XSpellChecker`
  uses (see 2.10).

### 2.8 liblanguage 0.2.0 API additions

ABI version 1 adds `struct_size`/`abi_version` validation on the public
structs (`ll_check_options_init()`, `LL_CHECK_OPTIONS_INIT`) and a wider API:

- options: rule/category include and exclude lists, `include_spelling`,
  `max_suggestions`, `max_text_bytes`, cancellation callback;
- overlap/level handling: `include_picky` (default `False`, matching
  LanguageTool `Level.DEFAULT`) and `keep_overlapping_matches` (default
  `False`, applying `SameRuleGroupFilter` + `CleanOverlappingFilter` with the
  rule priorities). The extension leaves these defaults on, so e.g. the two
  overlapping `DIACRITICS_01`/`DIACRITICS_02` matches on `Capitulo` collapse
  to one (`DIACRITICS_02`) and picky rules stay hidden;
- native Java-style rules: a framework in liblanguage runs native rules after
  grammar rules; generic punctuation/whitespace/casing rules
  (`COMMA_PARENTHESIS_WHITESPACE`, `DOUBLE_PUNCTUATION`, `WHITESPACE_RULE`,
  `UPPERCASE_SENTENCE_START`, `SENTENCE_WHITESPACE`,
  `PUNCTUATION_PARAGRAPH_END`) are registered for all base languages and
  English adds `EN_A_VS_AN` and `EN_WORD_COHERENCY`. The extension reports
  them through the same `XProofreader` path (e.g. `WHITESPACE_RULE` on a
  double space);
- entry points: `ll_check_text` (explicit length), `ll_check_sentence`,
  `ll_check_sentence_text`;
- introspection: supported/loaded languages, rules and categories
  (`ll_supported_language_info`, `ll_engine_language_info`,
  `ll_engine_rule_count/info/find_rule`, `ll_engine_category_count/info`),
  with rule `priority`/`picky` metadata;
- analysis/unload/diagnostics: `ll_analyze`/`ll_analyze_text` (tokens,
  sentences, readings), `ll_engine_unload_language`, structured load
  diagnostics (logged by the extension) and `ll_engine_load_rules_file`;
- richer `ll_match` fields: `category_name` and `rule_url`;
- public speller handles (`ll_engine_get_speller`);
- compiled packs are version 2 (picky/priority fields); `.llpack` complete
  bundles include variant extras.

The extension uses `include_spelling=False` and `max_suggestions=10` plus the
default overlap/picky behaviour. Introspection and rule/category filters
unblock a future options UI without C API changes. `ll_check` also uses the
first-token/POS rule index internally.

### 2.9 liblanguage language and native-rule updates

- **English:** default/base (`en`, en-US extras) has **5,627 rules** and
  **21,502** conformance examples; regional variants are `en-US` (same as
  `en`: 5,627/21,502), `en-GB` (5,608/21,551), `en-AU` (5,576/21,376),
  `en-CA` (5,577/21,377), `en-NZ` (5,576/21,376) and `en-ZA`
  (5,572/21,351). `data/en` is ~29 MB now (includes variant grammar/style XML
  and variant `hunspell/en_GB|AU|CA|NZ|ZA` dictionaries plus OpenNLP models
  and AvsAn data). Variant-specific rules load via the variant language code;
  for example `en-GB` flags `movie theater` → `cinema` (`MOVIE_THEATER_CINEMA`)
  while `en-US` does not.
- **Romanian:** `data/ro` adds the seventh language (457 rules, 1,154
  conformance examples; FSA5 dictionaries, `ro_RO` speller, SRX `ro_two`).
  Locale mapping includes `ro-RO`/`ro-MD`.
- **French:** `data/fr` adds the eighth language (37 files, manifest verified):
  6,984 rules (5,311 grammar + 1,673 main `style.xml`) and **17,872/17,872**
  conformance examples, 0 skipped filters/unsupported;
  `FrenchWordTokenizer`/`FrenchTagger`, synthesis/number-to-words, XML + global
  disambiguation (`disambiguation-global.xml`), all 14 French rule filters,
  `FR_SPELLING_RULE` Morfologik speller and SRX `fr`. Bundle load is ~1.1 s
  (~1.6 s XML), peak RSS ~180–236 MB, conformance ~35 s. Locale mapping
  includes `fr-FR`/`fr-BE`/`fr-CA`/`fr-CH`/`fr-LU`/`fr-MC`. The French pack
  currently focuses on XML grammar/style rules plus its speller and filters:
  the generic Java-style native rules are not registered for `fr` (e.g.
  `UPPERCASE_SENTENCE_START`/`WHITESPACE_RULE`/`COMMA_PARENTHESIS_WHITESPACE`
  are absent; French typography uses its own XML rules such as
  `DOUBLES_ESPACES`).
- **Java-style native rules:** generic native rules plus English
  `EN_A_VS_AN` and `EN_WORD_COHERENCY` are implemented in liblanguage; the
  inventory of implemented/pending LanguageTool Java rules lives in
  `liblanguage/docs/08-java-rules.md`.
- **Performance:** English has 5,627 rules plus OpenNLP models and French has
  the largest XML rule set (6,984 rules including 1,673 style rules); checks
  remain interactive (~6–25 ms short sentence, ~55–115 ms for a
  ~170–590-char paragraph, `include_spelling=False`). Conformance for English
  is ~30 s, French ~35 s and Spanish ~6 s. French spelling suggestion
  generation can take 30–155 ms per unknown word; the proofreader skips
  spelling and the native spellchecker caches suggestions.

### 2.10 Native spell checker (`XSpellChecker`)

`ll_proofreader.py` also registers
`org.liblanguage.LibreOfficeSpellChecker` implementing the standard
`com.sun.star.linguistic2.SpellChecker` service (`XSpellChecker`,
`XSupportedLocales`, `XServiceInfo`/`XServiceName`/`XServiceDisplayName`).
It is discovered automatically by `LinguisticServiceManager` and advertised
in *Tools > Options > Language Settings > Writing Aids*.

- **Locales:** 80 locales covering the languages with public speller handles —
  Spanish (21 regions), English variants (9 regions with
  `en-GB`/`en-AU`/`en-CA`/`en-NZ`/`en-ZA` selecting the variant dictionary),
  French (6 regions), Italian (4), Slovak (1), Romanian (2), Asturian (1),
  Breton (1), Portuguese (8), German (6), Catalan (5), Galician (1) and Danish
  (2), plus the plain base
  locales. Until v0.6.0 `en-GB`, `en-AU`, `en-CA`, `en-NZ` and `en-ZA` accepted
  every word, because the variant code was looked up in the list of base codes.
  German, Galician and Danish need the system's `libhunspell`. Without it they
  are not advertised (`Engine.has_speller()`), so that LibreOffice uses its own
  checker; until v0.8.1 the German one accepted every word.
- **Engine reuse:** the spellchecker shares the module-level engine,
  `Speller` handles and language packs with the grammar proofreader, so a
  language loaded for one service is reused by the other (with the same
  memory footprint per loaded language).
- **Valid/accepted words:** `isValid` and `spell` evaluate the language
  speller and handle uppercase words (`IsSpellUpperCase`), words with digits
  (`IsSpellWithDigits`), hyphenated compounds (`IsSpellHyphenatedCompound`)
  and apostrophe forms (French/Italian elisions such as `l'étudiant`,
  `c'est`, `un'altra`, plus contractions/hyphen chains). Pure numbers and
  non-alphabetic tokens are accepted.
- **Suggestions:** `spell` returns a `SpellAlternatives` object implementing
  `XSpellAlternatives` and `XSetSpellAlternatives` with failure type
  `SPELLING_ERROR` and up to `MaxNumberOfSuggestions` (default 10) results.
  Elision/hyphen pieces are reconstructed with their prefix/suffix so
  `l'etudiant` suggests `l'étudiant`. A 512-entry LRU cache stores suggestion
  tuples per `(code, word, limit)`.
- **LibreOffice dictionaries:** the C++ `SpellCheckerDispatcher` cross-checks
  our results against the user's positive/negative dictionaries, IgnoreAll
  list and personal wordbooks, and uses `XSetSpellAlternatives` to merge
  dictionary suggestions/failure types.
- **Packaging:** no extra data or manifest entries are needed; the dictionaries
  are already inside each bundled `.llpack`. Because the service is
  discovered via `XSpellChecker`'s `XSupportedLocales`, LibreOffice's
  `UpdateAll()` auto-populates `SpellCheckerList` in a fresh profile.

## 3. Implementation alternatives

| Approach | How | Pros | Cons | Verdict |
|---|---|---|---|---|
| **Python UNO + ctypes** (current) | Python component in `.oxt`; `import liblanguage`; `Engine(library_path=..., data_root=...)` | No LibreOffice SDK or Java; reuses existing binding and native library; fast iteration; access to bundled data via `__file__`; sufficient performance for most languages | Requires LibreOffice's Python UNO provider (`libreoffice-pyuno` on Fedora; verify Flatpak/Snap/minimal installs); native binary per platform; Python ≥ 3.10; ctypes/GIL overhead (small) | Current implementation |
| **Native C++ UNO component** | `SharedLibrary` component with `extern "C" component_getFactory`, built against the LibreOffice SDK; links liblanguage (ideally static); registered via `.components`/`.uno.rdb` or native manifest entry | No Python dependency; direct C API calls; maximum control/performance | Requires LibreOffice SDK and headers/ABI per platform and version; more build complexity; must reimplement mapping/caching/field logic in C++ | Future option if Python dependency or performance becomes a problem |
| **Java UNO** | Like the LanguageTool add-on: JNI to liblanguage or an auxiliary server | Familiar extension ecosystem | Adds Java + JNI/process management; defeats liblanguage's Java-free goal | Rejected |
| **HTTP/pipe sidecar** | Local server process exposing liblanguage; UNO component calls it | Decouples engine; reusable by other clients | `doProofreading` is synchronous; process/port/latency handling; more moving parts; harder packaging | Not for now |

### 3.1 Packaging and runtime details

- **Python/UNO requirement:** LibreOffice loads the component with its Python
  loader. On Fedora this needs `libreoffice-pyuno` (installed here); official
  builds usually include Python, but Flatpak/Snap and minimal distributions
  must be verified. The binding requires Python ≥ 3.10; tested with 3.14.
- **Native library name:** the bundled library is copied as
  `liblanguage_native.so`. It must **not** be named `liblanguage.so`: Python
  would try to load it as a Python extension module because `liblanguage.py`
  sits in the same directory. `Engine(library_path=..., data_root=...)`
  receives explicit paths inside the extracted extension.
- **Dynamic dependencies:** the packaged library needs `libz.so.1` and
  glibc 2.34 or newer. PCRE2 10.49 is linked into it: up to version 0.8.1 it
  used the one of the system, and with those of Ubuntu 22.04, Debian 12 and
  Ubuntu 24.04 (10.39 to 10.42) English, French, Portuguese, German and Galician
  did not load. It is not the one of `build/`: versions
  0.7.0 and 0.8.0 were linked with the libxml2 of the CI system
  (`libxml2.so.16`) and did not work where it is `libxml2.so.2`.
  `tools/build_native.sh` builds it in Ubuntu 22.04 with `-DLL_USE_XML=OFF`,
  `build_oxt.py` rejects a library that needs libxml2, and
  `tests/check_distributions.sh` loads all the languages in other distributions.
- **Library that cannot be loaded:** no language is offered, so that LibreOffice
  uses other checkers, and the options page shows the reason.
- **Cross-platform:** `tools/build_oxt.py` currently assumes `.so`; Windows
  (`.dll`) and macOS (`.dylib`) require platform builds and platform metadata
  in `description.xml`/manifest. The Python code and binding are portable.
- Data packs and bundles: raw data now comes from the companion
  `liblanguage-data` snapshot (`data-2026.12.6-lt68`), fetched into liblanguage's
  ignored `data/` directory by `scripts/fetch_data.py`; `tools/build_oxt.py`
  resolves `../liblanguage/data` first, then the sibling
  `../liblanguage-data/data` (or `--data-root`). It probes the compiled
  library with `ll_engine_load_language`, verifies each
  `data/<lang>/manifest.json` (size and SHA-256 of every file) and then runs
  `build/ll-data bundle <data-dir> <out>/language.llpack` for each loadable
  language (compiled grammar/disambiguation packs, dictionaries, OpenNLP
  models, SRX, wordlists, license files and an auto-generated `manifest.json`
  with language/provenance/license/source). Bundles are stored uncompressed
  inside the `.oxt` because the `.oxt` itself is a deflate ZIP; this avoids
  double compression and loads faster. Upstream `LICENSE-*`/`NOTICE-*`,
  `COPYING*`/`LICENCES-*` and README notice files are also copied next to
  each bundle so they are visible in the extracted extension. The build
  places `LICENSE` (extension code, LGPL-2.1-or-later),
  `LICENSE-liblanguage.txt` and `THIRD_PARTY_NOTICES.md` at the extension root.

  | Pack | Raw data | Stored `.llpack` | Notes |
  |---|---:|---:|---|
  | `en` | ~30 MB | 26.2 MB | English rules, variants (`en-US`..`en-ZA`), dictionaries, OpenNLP models, AvsAn (LGPL-2.1-or-later + Apache-2.0) |
  | `es` | ~9.1 MB | 8.1 MB | Spanish + English auxiliary data (LGPL-2.1-or-later) |
  | `fr` | ~15 MB | 9.8 MB | French rules, style, dictionaries and Hunspell/speller lists (LGPL-2.1-or-later / CC-BY-SA-4.0 / MPL-2.0); ~3.8 MB compressed bundle |
  | `gl` | ~11 MB | 11.1 MB | Galician + dictionaries (LGPL-2.1-or-later) |
  | `it` | ~2.1 MB | 2.0 MB | Italian (LGPL-2.1-or-later) |
  | `ro` | ~3.0 MB | 2.9 MB | Romanian (LGPL-2.1-or-later) |
  | `da` | ~3.8 MB | 3.9 MB | Danish (LGPL-2.1-or-later) |
  | `sk` | ~5.0 MB | 5.1 MB | Slovak (LGPL-2.1-or-later) |
  | `de` | | 47.9 MB | German, variants, compound word lists and Hunspell dictionaries (LGPL-2.1-or-later / CC-BY-SA-4.0 / GPL / Apache-2.0) |
  | `ca` | | 19.5 MB | Catalan and Valencian (LGPL-2.1-or-later) |
  | `pt` | | 12.2 MB | Portuguese and variants (LGPL-2.1-or-later) |
  | `br` | | 4.5 MB | Breton (LGPL-2.1-or-later / GPL) |
  | `ast` | | 1.7 MB | Asturian (LGPL-2.1-or-later / GPL-3.0) |

  The resulting `.oxt` is ~78.9 MB compressed; extracted it holds
  the stored bundles plus the native library. `description.xml` declares
  `LibreOffice 7.0+` as minimum; only 26.2 has been tested.

### 3.2 Downloaded languages

`build_oxt.py --lite` makes a package without `data/`. The languages are
installed from an options page, in either package:

- **Catalog:** `extension/languages.json` has the liblanguage release and the
  size and SHA-256 of each pack. It is committed, not computed in the build, so
  that the extension only accepts the files that were published. The build
  and the tests check that it matches the pinned liblanguage version.
- **Download** (`ll_languages.py`): HTTPS only, also after redirections, with the
  certificates of the system and the proxy of LibreOffice. The file is written
  as `language.llpack.part` and takes its place with a rename after the size and
  the SHA-256 were checked.
- **Location:** `$(user)/liblanguage/<code>/language.llpack`. A pack included in
  the extension is always preferred. After an update of the extension with
  another catalog, the old pack is still used, and the page shows *update
  available*. If it can no longer be loaded, the language is not offered any
  more (`_broken`), so that LibreOffice uses another checker instead of
  accepting every word.
- **Options page** (`ll_options.py`): `OptionsDialog.xcu` adds
  `dialogs/languages.xdl` to the *Language Settings* node, and the events go to
  the service `org.liblanguage.LibreOfficeOptions`. The download runs in a
  thread and continues if the dialog is closed; the controls are only touched
  from the main thread, through `com.sun.star.awt.AsyncCallback`.
- **Without restarting:** `LngSvcMgr` asks the checkers for their locales only at
  startup, and only saves the choice of a checker for the locales that it
  knows. `_language_changed()` calls its `modified()`, which is what the
  extension manager calls when an extension is installed, and then selects the
  extension for the new locales with `setConfiguredServices()`, after the
  checkers that were already there.

A test that opens the dialog with a remote `.uno:OptionsTreeDialog` does not
work: the dialog runs outside the main thread and the callbacks never arrive.
`tests/run_options_test.py` opens the page with `ContainerWindowProvider`.

### 3.3 Choice of rules

The options page has two tabs, *Languages* and *Rules* (`ll_rules_page.py`).
`ll_rules.py` keeps the choices, without UNO.

- The tabs are two toggle buttons, and each control has the dialog step
  (`dlg:page`) of its tab. The tab control of UNO dialogs (`dlg:multipage`) was
  tried in LibreOffice 26.2: it painted one tab over the other, and
  `activateTab()` called from another process crashed LibreOffice while it was
  painting.
- The language and the category are plain lists. Drop-down lists were tried: in
  the options dialog of LibreOffice 26.2 with gtk3 they opened several hundred
  pixels away from their control. It is not seen if the page is opened in a
  window of its own.
- The rules are read when the tab is opened, because loading a language takes a
  moment.
- LibreOffice gives the page all the space of the dialog and tells its size with
  `windowResized`. `ll_layout.py` calculates the places of the controls.
- UNO dialogs have no list with check boxes, so each line of the list has an
  image of one (`images/`). The ballot box characters are not used because some
  fonts show only the checked one as a colour emoji. The images are put with the
  control not listening to its model: otherwise the list is rebuilt for each one,
  2.5 seconds for 3000 rules instead of 0.1. The buttons and a double click change it. Without
  a selection the buttons are for the whole list, but only when it is limited by
  a category or a search.
- An entry is a rule id, which can be a group. Spelling rules are not listed.
  The variants of a language share the choices, but each one shows its rules.
- The rules are not saved until LibreOffice sends `ok`; `back` (Reset) forgets
  the changes. Installing and removing languages does not wait for it.
- *Disable all* with a whole category in the list disables the category, by its
  id: also the rules that a new version adds to it. Its rules can be enabled one
  by one. *Enable all* and *Default for all* enable the category again.
- `liblanguage_ignored_rules.json` has three more members,
  `disabled_categories`, `disabled` and `enabled`, with the ids of each language. They are separate from the ignored
  rules because LibreOffice calls `resetIgnoreRules()` when a document is
  checked again.
- Disabled rules go in `exclude_rules`, so that they cannot hide the match of
  another rule in the same place. liblanguage cannot enable only one of the
  rules that are off: if there is any, all are included (`include_disabled`,
  `include_picky`) and the others are excluded by their full id. This added
  between 0 and 4 ms to a sentence in seven languages.
- After saving, the caches are cleared and the proofreader, which implements
  `XLinguServiceEventBroadcaster`, sends `PROOFREAD_AGAIN`. LibreOffice's
  proofreading iterator listens to it and has the open documents checked again.

## 4. Verification and benchmarks

### 4.1 Test coverage

`tests/run_uno_test.py` installs the `.oxt` into a temporary profile, launches
a private headless `soffice` with a UNO socket, and checks:

- **Component:** proofreader implementation name, service names, display
  name, `isSpellChecker() == False`, 80 advertised locales, `hasLocale()` for
  supported languages and rejection of an unsupported locale.
- **Native spellchecker:** metadata and 80 advertised locales, rejection of
  unknown locales, `isValid`/`spell` agreement and failure types,
  Spanish/English/French/Italian/Slovak/Romanian suggestions, `en-US` vs
  `en-GB` dictionaries, French/Italian elisions (`l'étudiant`, `c'est`,
  `l'uomo`), `IsSpellUpperCase`, `IsSpellWithDigits`,
  `MaxNumberOfSuggestions`, `XSetSpellAlternatives`, and the
  `LinguisticServiceManager` dispatcher via its `XSpellChecker1` language-id
  overload.
- **Languages added in v0.7.0:** a grammar error in Breton, Portuguese (PT, BR),
  German (DE, CH), Catalan and Valencian, both directly and through Writer, and
  valid and misspelled words in each of them, Asturian, `de-AT` and `en-GB`.
- **Proofreading (first eight languages):**
  - Spanish: `MAYUSCULAS_INICIO_FRASE` on `LA` → `La` (blue) and
    `DIACRITICS_02` on `Capitulo` → `Capítulo` (red); overlapping
    `DIACRITICS_01` is removed by `CleanOverlappingFilter`;
  - Galician: `GENERAL_NUMBER_AGREEMENT_ERRORS` on `Os can` → `O can` /
    `Os cans`;
  - Italian: `ST_01_003` on `più migliore` → `migliore` (orange);
  - Danish: `tilsidst` → `til sidst` and `standart_standard` → `standard`;
  - Slovak: `KOHO_CI` on `koho dom` → `čí dom`;
  - English: `IT_IS` on `Its` → `It's` (red); `en-GB` additionally flags
    `movie theater` → `cinema` (`MOVIE_THEATER_CINEMA`) while `en-US` does
    not;
  - Romanian: `EU_VENEAU` on `Eu veneau` → `Eu veneam` / `Ei veneau`;
  - French: `PRONSUJ_NONVERBE` on `Il pas président.` → `N'a` / `N'est`
    (orange); `ECRITURE_INCLUSIVE` style suggestion on
    `Pour l'étudiant ou étudiante.` → `étudiante ou étudiant` / `étudiant·e`
    (blue);
  - generic native rules: `WHITESPACE_RULE` on a double space.
- **UTF-16 conversion:** an error after an emoji (`Hola 😀 Capitulo 3.`)
  starts at UTF-16 offset 8.
- **Sentence ranges:** for a two-sentence paragraph, a call for the first
  sentence returns only its error and reports `nBehindEndOfSentencePosition`
  at the sentence end and `nStartOfNextSentencePosition` after the space; a
  call for the second sentence returns only its diacritics error with absolute
  paragraph offsets.
- **Mixed languages:** the same paragraph checked with `es-ES` for its first
  sentence and `en-US` for its second returns the Spanish rule only for the
  first range and the English rule only for the second range.
- **Spelling skip:** texts with misspellings produce no spelling errors
  because the proofreader passes `include_spelling=False`, while grammar
  errors still appear.
- **Field/footnote markers:** synthetic `FieldPositions`/`FootnotePositions`
  filter overlapping errors only; a real Writer document with a page-number
  field keeps normal text errors and respects the marker.
- **Ignored rules:** `ignoreRule` removes a rule; `resetIgnoreRules` restores
  it; both persist in `liblanguage_ignored_rules.json` and are visible to a
  newly instantiated component.
- **Bundles and tests:** the build packages every language as a
  `language.llpack` bundle (compiled rule packs including variant extras,
  dictionaries, models, SRX, wordlists, licenses, manifest); tests load all
  languages from those staged
  bundles inside the installed `.oxt`.
- **Service manager:** the proofreader is listed and configured for `es-ES`,
  `es-MX`, `es`, `fr-FR`, `fr-CA`, `fr`, `gl-ES`, `gl`, `it-IT`, `it`,
  `da-DK`, `da`, `sk-SK`, `sk`, `en-US`, `en-GB`, `en`, `ro-RO`, `ro-MD` and
  `ro`. The spellchecker is listed and configured for `es-ES`/`es-MX`,
  `fr-FR`/`fr-CA`, `it-IT`, `sk-SK`, `en-US`/`en-GB` and `ro-RO`.
- **Writer:** hidden Writer documents with the corresponding `CharLocale`
  return the expected errors through
  `ProofreadingIterator.checkSentenceAtPosition` for all languages except
  Asturian (spelling only in the tests), plus `en-GB`. For the two-sentence
  Spanish document, the first sentence returns one error and the second returns
  its one diacritics error with absolute paragraph spans; `startProofreading`
  marks the paragraph checked.

Expected final output: `ALL TESTS PASSED`.

### 4.2 Measured performance

Direct liblanguage benchmark (Python binding, median of 10 calls after warm-up,
this machine, without the extension cache) with the latest fast-regex/matcher
and rule-index optimisations:

| Operation | Time |
|---|---:|
| Load `es` / `en` (raw data / bundle) | ~228 / ~554 ms raw; ~209 / ~444 ms stored bundle |
| Load `fr` (XML / stored bundle) | ~1.6 s raw; ~1.1 s stored bundle (~180–236 MB peak RSS) |
| Load `gl` / `it` / `da` / `sk` (bundle) | ~40 / 8 / 8 / 17 ms |
| `es`, 162-char example (6 errors) | ~10.7 ms |
| `es`, 53-char sentence (3 errors) | ~4.7 ms |
| `es`, 46 chars with spelling errors (default → `include_spelling=False`) | ~69.5 ms → ~2.8 ms |
| `en`, 20-char sentence (1 error) | ~5.7 ms |
| `en`, 73 chars, correct | ~11.2 ms |
| `en`, 592 chars (8 sentences) | ~88.4 ms |
| `en`, 51 chars with spelling errors (default → `include_spelling=False`) | ~54.0 ms → ~9.4 ms |
| `fr`, 18-char sentence (`Il pas président.`) | ~8–11 ms |
| `fr`, 174-char paragraph (`include_spelling=False`) | ~54–68 ms |
| `fr`, 174-char paragraph with spelling enabled (18 misspellings) | ~4.1 s (speller suggestions; proofreader disables it) |
| Spell `isValid`, valid word (`es`/`fr`/`en`) | ~0.002–0.003 ms per call in C |
| Spell suggestions (`es` aleman / `en` speling / `fr` etudiant) | ~8 / ~7 / ~29 ms per unknown word |
| Spell suggestions worst observed (`fr` maisonn / bonjor) | ~155 / ~126 ms (cached afterwards) |
| `gl` 21 / `it` 38 / `da` 42 / `sk` 24 chars | ~1.5 / <0.1 / 0.1 / 0.2 ms |

Conformance in Release is roughly ~5–6 s for Spanish, ~30 s for English and
~35 s for French (6,984 rules).
The first call into the component also includes lazy language loading and
initial regex compilation. The extension passes `include_spelling=False` and
`max_suggestions=10`, so the synthetic speller does not run and no output
filtering is needed. English still has 5,627 rules (base/US variant; variants
have their own counts) and OpenNLP models, making it the heaviest language,
though checks are now interactive. All instances share one engine and a
200-paragraph LRU cache; loading is lazy so opening *Writing Aids* does not
pay the cost. An `RLock` serialises checks/loading (the C engine is thread-safe
after loading, but loading must not run concurrently with `ll_check`).

## 5. Limitations and roadmap

Known limitations:

1. **Spelling/coverage:** the native `XSpellChecker` covers every language,
   but German, Galician and Danish only where `libhunspell` is installed. The
   grammar proofreader keeps `include_spelling=False` so single-word spelling
   is never duplicated; the native spellchecker loads the same full language
   pack as grammar checking (no speller-only lightweight loader yet), so using
   it for a language loads that language's rules too (~100–210 MB single
   language). LibreOffice handles personal/negative dictionaries and IgnoreAll
   through the dispatcher, but liblanguage's own add/ignore/prohibit mutations
   are not connected to LibreOffice dictionaries.
2. **Options UI:** groups are one entry: the subrules that are off by default inside a group
   that is on cannot be enabled.
3. **Java rules:** generic native rules (`WHITESPACE_RULE`,
   `UPPERCASE_SENTENCE_START`, `DOUBLE_PUNCTUATION`, ...), English
   `EN_A_VS_AN` and `EN_WORD_COHERENCY` are implemented by liblanguage and
   reported through the extension. The French pack covers XML grammar/style
   rules, French filters and `FR_SPELLING_RULE`, but does not register the
   generic native rules or additional Java grammar rules. Many LanguageTool
   Java rules remain pending (word repetition, style, n-gram/probability,
   remote/AI and some variant-specific rules; see
   `liblanguage/docs/08-java-rules.md`).
4. **Field/footnote granularity:** only marker start positions are available,
   not expanded field lengths.
5. **Unused proofreading properties:** `LineType` (underline style),
   `FullCommentURL`, `SortedTextId` and `DocumentElementsCount` are not used
   by the proofreader; spelling is provided by the separate `XSpellChecker`
   service (`isSpellChecker()` remains `false`).
6. **Platform/distribution:** Linux x86_64 build only; no Windows/macOS
   binaries and no Flatpak/Snap verification. GitHub Actions CI and a
   tag-driven release workflow (`.github/workflows/ci.yml` and `release.yml`,
   pinned to `liblanguage/liblanguage@v0.6.0` and
   `liblanguage/liblanguage-data@data-2026.12.6-lt68`) build and test the
   extension and publish both `.oxt` packages + SHA-256 assets on `v*` tags. The extension
   code is LGPL-2.1-or-later (`LICENSE` and `THIRD_PARTY_NOTICES.md` are
   included in the repository and `.oxt`); upstream data licenses
   (LGPL-2.1-or-later, CC-BY-SA-4.0, MPL-2.0, Apache-2.0) are preserved in each
   bundle and beside each bundle.
7. **Visual GUI verification:** headless tests validate real Writer
   processing, colours as properties, sentence-ranged proofreading and the
   native proofreading paths; a manual GUI smoke test (underlines/colours,
   context menu, apply suggestion, ignore rule, *Writing Aids*) is still
   worthwhile.

Suggested next steps:

1. Add persistent options/rule filtering. liblanguage 0.2.0 already provides
   language/rule/category introspection and include/exclude rule and category
   options, so an options UI can be built on top without further C API work.
2. Add platform builds (Windows/macOS).
3. Evaluate a native C++ UNO component if Python/UNO provider requirements or
   performance become blockers.
4. Manual GUI smoke test and profile inside Writer; optionally use
   liblanguage's analysis API for SRX sentence boundaries if Writer's
   `BreakIterator` boundary differs on abbreviations.

## 6. References

- LibreOffice Developer Guide, *Extensions*:
  <https://wiki.documentfoundation.org/Documentation/DevGuide/Extensions>
- LibreOffice SDK Guide, *The Linguistics API*:
  <https://wiki.documentfoundation.org/Documentation/SDKGuide/The_Linguistics_API>
- UNO IDL: `XProofreader`, `ProofreadingResult`,
  `SingleProofreadingError`, `XSupportedLocales`, `XFlatParagraph`,
  `XFlatParagraphIteratorProvider`, `XProofreadingIterator`, `TextMarkupType`
  (`offapi/com/sun/star/...`).
- Lightproof (`LibreOffice/dictionaries`, e.g. `en/Lightproof.py`,
  `en/Lightproof.components`, `en/Linguistic.xcu`, `en/META-INF/manifest.xml`).
- Grammalecte for LibreOffice (`newtondotcom/grammalecte`,
  `gc_core/py/oxt/Grammalecte.py`, `Linguistic.xcu`, `manifest.xml`).
- LanguageTool for LibreOffice
  (`languagetool-org/languagetool-for-libreoffice`).
- LibreOffice core source: `linguistic/source/gciterator.cxx`,
  `linguistic/source/lngsvcmgr.cxx`, `cui/source/options/optlingu.cxx`,
  `linguicomponent/source/spellcheck/languagetool/languagetoolimp.cxx`.
- liblanguage: `include/liblanguage/liblanguage.h`,
  `bindings/python/liblanguage.py`, `docs/05-c-library-multilingual.md`,
  `docs/06-c-api.md`.
