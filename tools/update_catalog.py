#!/usr/bin/env python3
"""Write extension/languages.json from a published liblanguage release.

    python3 tools/update_catalog.py v0.3.0

The sizes and SHA-256 are those that GitHub computed for the release files.
Run it when the pinned liblanguage release changes, and commit the result.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

REPO = "liblanguage/liblanguage"
CATALOG = Path(__file__).resolve().parent.parent / "extension" / "languages.json"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("release", help="tag of the liblanguage release")
    args = parser.parse_args(argv)
    api = f"https://api.github.com/repos/{REPO}/releases/tags/{args.release}"
    with urllib.request.urlopen(api, timeout=30) as response:
        release = json.load(response)
    languages = {}
    for asset in release["assets"]:
        code, dot, extension = asset["name"].partition(".")
        algorithm, _, digest = (asset.get("digest") or "").partition(":")
        if extension != "llpack":
            continue
        if algorithm != "sha256":
            raise SystemExit(f"GitHub gives no SHA-256 for {asset['name']}")
        languages[code] = {"size": asset["size"], "sha256": digest}
    if not languages:
        raise SystemExit(f"release {args.release} has no language packs")
    catalog = {
        "release": args.release,
        "url": f"https://github.com/{REPO}/releases/download/{args.release}/",
        "languages": dict(sorted(languages.items())),
    }
    CATALOG.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {CATALOG} ({len(languages)} languages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
