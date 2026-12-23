#!/bin/sh
# Build the native library of the extension: build-packs/liblanguage.so in the
# liblanguage checkout.
#
#   tools/build_native.sh ../liblanguage
#
# It is built in an old distribution, because a program needs the glibc of the
# system where it was built or a newer one, and without libxml2, whose soname
# is not the same in all distributions. PCRE2 is linked into it: the rules of
# most languages do not compile with the PCRE2 of Debian 12 or Ubuntu 24.04
# (10.42). Needs Docker.
set -eu
IMAGE=ubuntu:22.04
PCRE2=10.49
PCRE2_SHA256=53c156e1ba416a20da8e65395daa132da0d80e76910424caca3fcdae7831d384
source=$(cd "${1:?usage: $0 LIBLANGUAGE_DIR}" && pwd -P)
mkdir -p "$source/build-packs"
docker run --rm -e OWNER="$(id -u):$(id -g)" \
    -e PCRE2="$PCRE2" -e PCRE2_SHA256="$PCRE2_SHA256" \
    -v "$source:/src:ro" -v "$source/build-packs:/out" "$IMAGE" sh -euc '
    apt-get -q update >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get -q install -y --no-install-recommends \
        gcc libc6-dev cmake ninja-build pkg-config zlib1g-dev \
        bzip2 ca-certificates curl >/dev/null
    cd /tmp
    curl -fsSL --retry 3 -o pcre2.tar.bz2 \
        "https://github.com/PCRE2Project/pcre2/releases/download/pcre2-$PCRE2/pcre2-$PCRE2.tar.bz2"
    echo "$PCRE2_SHA256  pcre2.tar.bz2" | sha256sum -c -
    tar -xjf pcre2.tar.bz2
    cmake -S "pcre2-$PCRE2" -B pcre2-build -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/tmp/pcre2 -DCMAKE_INSTALL_LIBDIR=lib \
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DBUILD_SHARED_LIBS=OFF -DBUILD_STATIC_LIBS=ON \
        -DPCRE2_SUPPORT_JIT=ON -DPCRE2_BUILD_PCRE2GREP=OFF -DPCRE2_BUILD_TESTS=OFF
    cmake --build pcre2-build
    cmake --install pcre2-build >/dev/null
    export PKG_CONFIG_PATH=/tmp/pcre2/lib/pkgconfig
    cmake -S /src -B /tmp/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DLL_USE_XML=OFF -DLL_BUILD_TESTS=OFF \
        -DCMAKE_SHARED_LINKER_FLAGS=-Wl,--exclude-libs,ALL
    cmake --build /tmp/build
    cp -L /tmp/build/liblanguage.so /out/liblanguage.so
    { cat "pcre2-$PCRE2/LICENCE.md"; printf "\n\nsljit\n=====\n\n"
      cat "pcre2-$PCRE2/deps/sljit/LICENSE"; } > /out/LICENSE-PCRE2.txt
    chown "$OWNER" /out/liblanguage.so /out/LICENSE-PCRE2.txt'
echo "wrote $source/build-packs/liblanguage.so"
