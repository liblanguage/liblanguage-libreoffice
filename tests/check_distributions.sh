#!/bin/sh
# Check a sentence with the library of a built .oxt in several distributions.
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
sys.path.insert(0, "/work/oxt")
import liblanguage
engine = liblanguage.Engine(library_path="/work/oxt/liblanguage_native.so",
                            data_root="/work/oxt/data")
engine.load_language("es")
rules = [match.rule_id for match in engine.check_sentence("LA semana pasada no vino.", "es")]
assert any(rule.startswith("MAYUSCULAS_INICIO_FRASE") for rule in rules), rules
PY
chmod -R a+rX "$work"

check() {
    if docker run --rm -v "$work:/work:ro" "$1" sh -euc "($2) >/dev/null 2>&1
            python3 -B /work/check.py" > "$work/$3.log" 2>&1; then
        echo "$1: OK"
    else
        echo "$1: FAILED"; cat "$work/$3.log"; return 1
    fi
}
apt='apt-get update && apt-get install -y --no-install-recommends python3 libpcre2-8-0 zlib1g'
dnf='dnf install -y python3 pcre2 zlib-ng-compat'
check ubuntu:22.04 "$apt" 1 & a=$!
check debian:12 "$apt" 2 & b=$!
check fedora:44 "$dnf" 3 & c=$!
status=0
for job in $a $b $c; do wait "$job" || status=1; done
exit $status
