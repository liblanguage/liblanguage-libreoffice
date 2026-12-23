#!/usr/bin/env python3
"""Package the liblanguage LibreOffice extension into an .oxt file.

Collects the UNO component, its configuration, the Python ctypes binding, the
native shared library and the language data from the sibling liblanguage
checkout, then writes a ZIP archive understood by unopkg / Extension Manager.
With --lite the package has no language data: the user downloads the languages
from the options page (see extension/languages.json).
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTENSION_DIR = ROOT / "extension"

# Files copied from the liblanguage repository into the extension root.
# The native library must NOT be called liblanguage.so: Python imports the
# ctypes module liblanguage.py from the same directory and would otherwise
# mistake the C library for a Python extension module.
BINDING_FILE = Path("bindings/python/liblanguage.py")
BUILD_LIBRARY = Path("build/liblanguage.so")  # reads the raw data; not packaged
# The packaged library is built with -DLL_USE_XML=OFF: it only reads language
# packs, and libxml2 has a different soname in each distribution.
NATIVE_LIBRARY = Path("build-packs/liblanguage.so")  # symlink; resolved
LL_DATA_TOOL = Path("build/ll-data")

# Metadata embedded in each language.llpack manifest (license texts are also
# copied next to the bundle into the extension package).
_LT_SOURCE = "https://github.com/languagetool-org/languagetool"
BUNDLE_METADATA = {
    "es": ("LGPL-2.1-or-later",
           "LanguageTool Spanish data, spanish-pos-dict and english-pos-dict",
           _LT_SOURCE),
    "gl": ("LGPL-2.1-or-later", "LanguageTool Galician data and dictionaries", _LT_SOURCE),
    "it": ("LGPL-2.1-or-later", "LanguageTool Italian data and dictionaries", _LT_SOURCE),
    "da": ("LGPL-2.1-or-later", "LanguageTool Danish data and dictionary", _LT_SOURCE),
    "sk": ("LGPL-2.1-or-later", "LanguageTool Slovak data and dictionaries", _LT_SOURCE),
    "en": ("LGPL-2.1-or-later AND Apache-2.0",
           "LanguageTool English data/variants, pos-dicts, OpenNLP models and AvsAn data",
           _LT_SOURCE),
    "ro": ("LGPL-2.1-or-later",
           "LanguageTool Romanian data, FSA5 dictionaries and ro_RO speller",
           _LT_SOURCE),
    "fr": ("LGPL-2.1-or-later AND CC-BY-SA-4.0 AND MPL-2.0",
           "LanguageTool French data, French POS dictionary, Dicollecte/Hunspell spelling lists and style rules",
           _LT_SOURCE),
    "ast": ("LGPL-2.1-or-later AND GPL-3.0-or-later",
            "LanguageTool Asturian data and asturian-pos-dict", _LT_SOURCE),
    "br": ("LGPL-2.1-or-later AND GPL-2.0-or-later",
           "LanguageTool Breton data and dictionaries", _LT_SOURCE),
    "pt": ("LGPL-2.1-or-later",
           "LanguageTool Portuguese data/variants and portuguese-pos-dict", _LT_SOURCE),
    "de": ("LGPL-2.1-or-later AND CC-BY-SA-4.0 AND GPL-2.0-or-later AND Apache-2.0",
           "LanguageTool German data/variants, german-pos-dict, Hunspell dictionaries "
           "and jWordSplitter word lists", _LT_SOURCE),
    "ca": ("LGPL-2.1-or-later",
           "LanguageTool Catalan data/variants and catalan-pos-dict", _LT_SOURCE),
}
_DEFAULT_BUNDLE_METADATA = (
    "LGPL-2.1-or-later", "liblanguage language data", _LT_SOURCE)


def discover_data_dirs(data_root: Path) -> list[str]:
    """Language packs bundled with liblanguage (directories with grammar.xml)."""
    if not data_root.is_dir():
        raise SystemExit(f"missing liblanguage data directory: {data_root}")
    return sorted(
        path.name for path in data_root.iterdir()
        if path.is_dir() and (path / "grammar.xml").is_file()
    )


def library_can_load(library_path: Path, code: str, data_dir: Path) -> bool:
    """Ask the compiled liblanguage library whether it can load *data_dir*."""
    lib = ctypes.CDLL(str(library_path))
    lib.ll_engine_new.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.ll_engine_new.restype = ctypes.c_int
    lib.ll_engine_load_language.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    lib.ll_engine_load_language.restype = ctypes.c_int
    lib.ll_engine_free.argtypes = [ctypes.c_void_p]
    lib.ll_engine_free.restype = None
    engine = ctypes.c_void_p()
    if lib.ll_engine_new(ctypes.byref(engine)) != 0 or not engine.value:
        return False
    try:
        rc = lib.ll_engine_load_language(
            engine, code.encode("ascii"), str(data_dir).encode("utf-8"))
        return rc == 0
    finally:
        lib.ll_engine_free(engine)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_data_manifest(code: str, data_dir: Path) -> None:
    """Verify data/<code>/manifest.json (size and SHA-256 of every file)."""
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.is_file():
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"cannot parse data manifest for {code!r}: {exc}")
    files = manifest.get("files", {})
    for rel, meta in sorted(files.items()):
        path = data_dir / rel
        if not path.is_file():
            raise SystemExit(f"data manifest verification failed for {code!r}: missing {rel}")
        if path.stat().st_size != meta.get("size"):
            raise SystemExit(f"data manifest verification failed for {code!r}: size mismatch {rel}")
        if sha256_file(path) != meta.get("sha256"):
            raise SystemExit(f"data manifest verification failed for {code!r}: SHA-256 mismatch {rel}")


def resolve_data_root(liblanguage_root: Path, explicit: Path | None = None) -> Path:
    """Locate raw language data: explicit path, liblanguage/data, or sibling data repo."""
    candidates = []
    if explicit is not None:
        candidates.append(explicit)
    candidates.extend([
        liblanguage_root / "data",
        liblanguage_root.parent / "liblanguage-data" / "data",
        liblanguage_root.parent / "liblanguage-data",
    ])
    for root in candidates:
        if not root.is_dir():
            continue
        has_language = any(
            child.is_dir() and any(
                (child / name).is_file()
                for name in ("grammar.xml", "language.llpack", "manifest.json")
            )
            for child in root.iterdir()
        )
        if has_language:
            return root
    raise SystemExit(
        "missing liblanguage language data under "
        f"{liblanguage_root / 'data'} or {liblanguage_root.parent / 'liblanguage-data'}; "
        "run `python3 scripts/fetch_data.py` in liblanguage or pass --data-root"
    )


def discover_language_dirs(library_path: Path, data_root: Path) -> list[str]:
    """Return data packs actually loadable by the compiled liblanguage.

    data/ can contain work-in-progress packs (e.g. copied before the C loader
    is implemented/built); only languages the native library can load are
    packaged so the extension never advertises an unusable language.
    """
    selected = []
    for code in discover_data_dirs(data_root):
        if library_can_load(library_path, code, data_root / code):
            selected.append(code)
        else:
            print(f"skipping data pack {code!r}: not supported by {library_path.name}",
                  file=sys.stderr)
    return selected


def copy_license_files(src_dir: Path, dst_dir: Path) -> None:
    """Keep upstream license/notice texts visible beside the binary bundle."""
    prefixes = ("LICENSE", "NOTICE", "COPYING", "LICENCES")
    for item in sorted(src_dir.rglob("*")):
        if item.is_file() and (item.name.startswith(prefixes) or "README" in item.name):
            target = dst_dir / item.relative_to(src_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def stage_language_data(liblanguage_root: Path, native: Path, code: str,
                        data_root: Path, dest_dir: Path) -> None:
    """Stage one language as an .llpack bundle that *native* can load."""
    src_dir = data_root / code
    dest_dir.mkdir(parents=True, exist_ok=True)
    ll_data = liblanguage_root / LL_DATA_TOOL
    if not ll_data.is_file():
        raise SystemExit(f"missing {ll_data} (build liblanguage first)")
    bundle = dest_dir / "language.llpack"
    license_text, provenance, source = BUNDLE_METADATA.get(code, _DEFAULT_BUNDLE_METADATA)
    # The .oxt is already a deflate-compressed ZIP, so store the bundle
    # uncompressed inside it (compressing the bundle first would double-
    # compress and slightly grow the package). Standalone bundle downloads can
    # be created separately with --compress.
    cmd = [
        str(ll_data), "bundle", str(src_dir), str(bundle),
        "--language", code, "--license", license_text,
        "--provenance", provenance, "--source", source,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"ll-data bundle failed for {code!r}: {result.stderr.strip()}")
    copy_license_files(src_dir, dest_dir)
    if not library_can_load(native, code, dest_dir):
        raise SystemExit(f"the bundle for {code!r} could not be loaded")


def check_catalog(binding: Path, lite: bool) -> None:
    """The packs of languages.json must be those of the packaged liblanguage."""
    catalog = json.loads((EXTENSION_DIR / "languages.json").read_text(encoding="utf-8"))
    match = re.search(r'^__version__ = "([^"]+)"', binding.read_text(encoding="utf-8"), re.M)
    version = f"v{match.group(1)}" if match else "unknown"
    if catalog["release"] != version:
        message = (f"extension/languages.json is for liblanguage {catalog['release']}, "
                   f"not {version}; run tools/update_catalog.py")
        if lite:
            raise SystemExit(message)
        print(f"warning: {message}", file=sys.stderr)


def stage(liblanguage_root: Path, stage_dir: Path,
          data_root: Path | None = None, lite: bool = False) -> None:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)

    # Extension metadata, manifest, component, configuration.
    for item in EXTENSION_DIR.rglob("*"):
        if item.is_file():
            dst = stage_dir / item.relative_to(EXTENSION_DIR)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst)

    binding = liblanguage_root / BINDING_FILE
    if not binding.is_file():
        raise SystemExit(f"missing Python binding: {binding}")
    check_catalog(binding, lite)
    shutil.copy2(binding, stage_dir / "liblanguage.py")

    native = (liblanguage_root / NATIVE_LIBRARY).resolve()
    if not native.is_file():
        raise SystemExit(
            f"missing native library: {liblanguage_root / NATIVE_LIBRARY} "
            "(build liblanguage with -B build-packs -DLL_USE_XML=OFF)"
        )
    if b"libxml2.so" in native.read_bytes():
        raise SystemExit(f"{native} depends on libxml2; build it with -DLL_USE_XML=OFF")
    shutil.copy2(native, stage_dir / "liblanguage_native.so")
    if b"libpcre2-8.so" not in native.read_bytes():   # linked in by build_native.sh
        notice = native.parent / "LICENSE-PCRE2.txt"
        if not notice.is_file():
            raise SystemExit(f"missing {notice}: run tools/build_native.sh again")
        shutil.copy2(notice, stage_dir / notice.name)

    # Licensing / third-party notices at the extension root.
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        root_file = ROOT / name
        if not root_file.is_file():
            raise SystemExit(f"missing {root_file}")
        shutil.copy2(root_file, stage_dir / name)
    liblanguage_license = liblanguage_root / "LICENSE"
    if liblanguage_license.is_file():
        shutil.copy2(liblanguage_license, stage_dir / "LICENSE-liblanguage.txt")

    if not lite:
        stage_all_languages(liblanguage_root, native, stage_dir, data_root)

    # Strip Python caches if present.
    for cache in stage_dir.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def stage_all_languages(liblanguage_root: Path, native: Path, stage_dir: Path,
                        data_root: Path | None) -> None:
    data_root = resolve_data_root(liblanguage_root, data_root)
    builder = (liblanguage_root / BUILD_LIBRARY).resolve()
    if not builder.is_file():
        raise SystemExit(f"missing {liblanguage_root / BUILD_LIBRARY} (build liblanguage first)")
    data_dirs = discover_language_dirs(builder, data_root)
    if not data_dirs:
        raise SystemExit(f"no usable language packs found under {data_root}")
    for code in data_dirs:
        verify_data_manifest(code, data_root / code)
    data_dst = stage_dir / "data"
    data_dst.mkdir()
    for lang in data_dirs:
        dest = data_dst / lang
        stage_language_data(liblanguage_root, native, lang, data_root, dest)
        print(f"bundled {lang} ({dest / 'language.llpack'})")


def make_oxt(stage_dir: Path, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        # META-INF/manifest.xml first keeps unopkg happy on strict readers.
        files = sorted(p for p in stage_dir.rglob("*") if p.is_file())
        files.sort(key=lambda p: (p.relative_to(stage_dir).as_posix() != "META-INF/manifest.xml",
                                  p.relative_to(stage_dir).as_posix()))
        for file in files:
            archive.write(file, file.relative_to(stage_dir).as_posix())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--liblanguage", type=Path,
                        default=ROOT.parent / "liblanguage",
                        help="path to the liblanguage source checkout")
    parser.add_argument("--data-root", type=Path, default=None,
                        help="raw language data directory (default: liblanguage/data, "
                             "then sibling liblanguage-data/data)")
    parser.add_argument("--lite", action="store_true",
                        help="package no language data (default output: "
                             "dist/liblanguage-libreoffice-lite.oxt)")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--stage-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    suffix = "-lite" if args.lite else ""
    args.out = args.out or ROOT / "dist" / f"liblanguage-libreoffice{suffix}.oxt"
    args.stage_dir = args.stage_dir or ROOT / "build" / f"stage{suffix}"

    liblanguage_root = args.liblanguage.resolve()
    stage_dir = args.stage_dir.resolve()
    data_root = args.data_root.resolve() if args.data_root is not None else None
    stage(liblanguage_root, stage_dir, data_root, args.lite)
    make_oxt(stage_dir, args.out.resolve())
    print(f"staged in {stage_dir}")
    print(f"wrote {args.out.resolve()} ({args.out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
