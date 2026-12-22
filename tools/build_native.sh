#!/bin/sh
# Build the native library of the extension: build-packs/liblanguage.so in the
# liblanguage checkout.
#
#   tools/build_native.sh ../liblanguage
#
# It is built in an old distribution, because a program needs the glibc of the
# system where it was built or a newer one, and without libxml2, whose soname
# is not the same in all distributions. Needs Docker.
set -eu
IMAGE=ubuntu:22.04
source=$(cd "${1:?usage: $0 LIBLANGUAGE_DIR}" && pwd -P)
mkdir -p "$source/build-packs"
docker run --rm -e OWNER="$(id -u):$(id -g)" \
    -v "$source:/src:ro" -v "$source/build-packs:/out" "$IMAGE" sh -euc '
    apt-get -q update >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get -q install -y --no-install-recommends \
        gcc libc6-dev cmake ninja-build pkg-config libpcre2-dev zlib1g-dev >/dev/null
    cmake -S /src -B /tmp/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DLL_USE_XML=OFF -DLL_BUILD_TESTS=OFF
    cmake --build /tmp/build
    cp -L /tmp/build/liblanguage.so /out/liblanguage.so
    chown "$OWNER" /out/liblanguage.so'
echo "wrote $source/build-packs/liblanguage.so"
