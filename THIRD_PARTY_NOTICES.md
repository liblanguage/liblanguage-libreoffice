# Third-party notices

This repository's source code (the LibreOffice extension) is licensed under
the **GNU Lesser General Public License, version 2.1 or later**
(`LGPL-2.1-or-later`); see `LICENSE`.

The extension packages or links the following third-party components and
data. All upstream license and notice files shipped with the data are kept
inside the `.oxt` (beside each language bundle and embedded in the bundles'
manifests).

## liblanguage

- **liblanguage** (native library `liblanguage_native.so`, Python binding
  `liblanguage.py` and tools): LGPL-2.1-or-later.
- Source: <https://github.com/liblanguage/liblanguage>
- License copy: `LICENSE-liblanguage.txt` in the `.oxt`.

## LanguageTool data

- LanguageTool grammar rules, disambiguation rules, multiword/spelling
  lists, SRX segmentation rules, dictionaries and related resources for
  Spanish, Galician, French, Italian, Romanian, Danish, Slovak, Asturian,
  Breton, Portuguese, German, Catalan and English (including regional variant
  extras): **LGPL-2.1-or-later** (see the dictionary notices below).
- Spanish POS dictionary (`spanish-pos-dict`) and English POS dictionary
  (`english-pos-dict`): **LGPL-2.1-or-later**.
- French POS dictionary (`french-pos-dict` 0.7, originally based on Morphy):
  **CC-BY-SA-4.0**; French lexique and Hunspell spelling lists: **MPL-2.0**
  (notices: `data/fr/README_lexique.txt` and
  `data/fr/hunspell/README_fr.txt`).
- Asturian dictionaries (`asturian-pos-dict` 0.1, Softastur): **GPL-3.0**
  (`data/ast/README.txt`, `data/ast/hunspell/LICENSES-en.txt`).
- Breton POS dictionary (Apertium): **GPL**; Breton spelling dictionary
  (An Drouizig): **LGPL** (`data/br/README.txt`).
- Portuguese dictionaries (`portuguese-pos-dict` 1.2.0): **LGPL-2.1**.
- German POS dictionary (`german-pos-dict` 1.2.4, based on Morphy):
  **CC-BY-SA-4.0** (`data/de/README.txt`); German Hunspell dictionaries:
  **GPL-2.0 / GPL-3.0** (`data/de/hunspell/`); compound word lists
  (jWordSplitter 4.7): **Apache-2.0**.
- Catalan dictionaries (`catalan-pos-dict` 3.3): **LGPL-2.1 / GPL-2.0**
  (`data/ca/README.txt`).
- Source: <https://github.com/languagetool-org/languagetool>
- Per-pack license files (`data/*/LICENSE-LanguageTool.txt`,
  `LICENSE-spanish-pos-dict.txt`, `LICENSE-english-pos-dict.txt`, README
  notices, `COPYING.*`, `LICENCES-*`) are copied next to each bundle and
  included inside each bundle.

## Apache OpenNLP and English data

- Apache OpenNLP 1.5 tokenizer/POS/chunker models in `data/en`
  (`token.model`, `pos.model`, `chunker.model`): **Apache License 2.0**.
- `data/en/LICENSE-OpenNLP.txt` and `data/en/NOTICE-OpenNLP.txt` are preserved.
- English regional variant data (`data/en/en-GB`, `en-AU`, `en-CA`, `en-NZ`
  and variant dictionaries/style resources): LGPL-2.1-or-later.
- AvsAn data (`data/en/det_a.txt`, `data/en/det_an.txt`): Apache-2.0 per
  liblanguage's data provenance; see the upstream LanguageTool resources.

## Other libraries

These are dependencies of liblanguage (system libraries, unless noted):

- **PCRE2** 10.49 (linked into `liblanguage_native.so`, with its sljit
  compiler): BSD licenses; copy: `LICENSE-PCRE2.txt` in the `.oxt`.
- **libxml2**: MIT license.
- **zlib**: zlib license (optional, used for compressed `.llpack` bundles).
- **utf8proc** (vendored in liblanguage): MIT license.
