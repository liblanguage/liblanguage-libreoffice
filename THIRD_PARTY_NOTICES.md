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
  Spanish, Galician, French, Italian, Romanian, Danish, Slovak and English
  (including regional variant extras): **LGPL-2.1-or-later** (see the French
  dictionary notices below).
- Spanish POS dictionary (`spanish-pos-dict`) and English POS dictionary
  (`english-pos-dict`): **LGPL-2.1-or-later**.
- French POS dictionary (`french-pos-dict` 0.7, originally based on Morphy):
  **CC-BY-SA-4.0**; French lexique and Hunspell spelling lists: **MPL-2.0**
  (notices: `data/fr/README_lexique.txt` and
  `data/fr/hunspell/README_fr.txt`).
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

These are dependencies of liblanguage (dynamic system libraries in the
current Linux build; include their notices if bundling statically):

- **PCRE2** (`libpcre2-8`): BSD-style license.
- **libxml2**: MIT license.
- **zlib**: zlib license (optional, used for compressed `.llpack` bundles).
- **utf8proc** (vendored in liblanguage): MIT license.
