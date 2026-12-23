#!/bin/sh
# Load every language with the library of a built .oxt in several distributions,
# and check a sentence and the spelling that needs libhunspell.
#
#   tests/check_distributions.sh [FILE.oxt]
#
# The other tests run where the library was built, so they cannot see that it
# needs something that other systems do not have. Needs Docker.
set -eu
oxt=${1:-$(dirname "$0")/../dist/liblanguage-libreoffice.oxt}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python3 -m zipfile -e "$oxt" "$work/oxt"
cat > "$work/check.py" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, "/work/oxt")
import liblanguage
hunspell = sys.argv[1] == "hunspell"

def new_engine():
    return liblanguage.Engine(library_path="/work/oxt/liblanguage_native.so",
                              data_root="/work/oxt/data")

VARIANTS = ("en-US en-GB en-AU en-NZ en-CA en-ZA pt-PT pt-BR pt-AO pt-MZ "
            "de-DE de-AT de-CH ca-ES-valencia ca-ES-balear").split()
codes = sorted(path.name for path in Path("/work/oxt/data").iterdir())
assert len(codes) == 13, codes
failed = []
for code in codes + VARIANTS:
    engine = new_engine()
    try:
        engine.load_language(code)
        if engine.diagnostics(code):
            failed.append(f"{code}: {engine.diagnostics(code)[0]}")
    except liblanguage.LanguageError as exc:
        failed.append(f"{code}: {exc}")
assert not failed, "\n".join(failed)

engine = new_engine()
engine.load_language("es")
rules = [match.rule_id for match in engine.check_sentence("LA semana pasada no vino.", "es")]
assert any(rule.startswith("MAYUSCULAS_INICIO_FRASE") for rule in rules), rules
for code, good, bad in (("de", "Straße", "Strase"), ("gl", "cidade", "cidadde"),
                        ("da", "spørgsmål", "spørgsmåll")):
    assert engine.has_speller(code) == hunspell, code
    if hunspell:
        engine.load_language(code)
        speller = engine.speller(code)
        assert speller.check(bad) and not speller.check(good), code   # True: misspelled
        assert good in speller.suggest(bad), (code, speller.suggest(bad))
PY
chmod -R a+rX "$work"

check() {
    if docker run --rm -v "$work:/work:ro" "$1" sh -euc "($2) >/dev/null 2>&1
            python3 -B /work/check.py none
            ($3) >/dev/null 2>&1
            python3 -B /work/check.py hunspell" > "$work/$4.log" 2>&1; then
        echo "$1: OK"
    else
        echo "$1: FAILED"; cat "$work/$4.log"; return 1
    fi
}
# PCRE2 is not installed on purpose: it is inside the library.
apt='apt-get update && apt-get install -y --no-install-recommends python3 zlib1g'
apt_hunspell='apt-get install -y --no-install-recommends libhunspell-1.7-0'
check ubuntu:22.04 "$apt" "$apt_hunspell" 1 & a=$!
check ubuntu:24.04 "$apt" "$apt_hunspell" 2 & b=$!
check debian:12 "$apt" "$apt_hunspell" 3 & c=$!
check fedora:44 'dnf install -y python3 zlib-ng-compat' 'dnf install -y hunspell' 4 & d=$!
status=0
for job in $a $b $c $d; do wait "$job" || status=1; done
exit $status
