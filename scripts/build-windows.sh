#!/usr/bin/env bash
# Configure (first run only) and build QEMU as a Windows program.
# Runs in the UCRT64 shell of MSYS2.
#   COCONUT_BUILD  build directory (default build/qemu-windows)
#   JOBS           parallel jobs   (default: all processors)
set -euo pipefail
if [[ ${MSYSTEM:-} != UCRT64 ]]; then
    echo "Run this in the UCRT64 shell of MSYS2" >&2
    exit 1
fi
root=$(cd "$(dirname "$0")/.." && pwd)
build=${COCONUT_BUILD:-$root/build/qemu-windows}

mkdir -p "$build"
cd "$build"
if [[ ! -f build.ninja ]]; then
    "$root/qemu/configure" \
        --target-list=arm-softmmu --without-default-features \
        --enable-tcg --enable-system --enable-tools --enable-fdt=system \
        --enable-slirp --enable-vnc --enable-dsound --enable-vmdk --enable-hmp \
        --enable-pixman --enable-libusb --disable-docs \
        --disable-guest-agent
fi
ninja -j "${JOBS:-$(nproc)}" qemu-system-arm.exe qemu-img.exe
echo "Built $build/qemu-system-arm.exe"
bash "$root/packaging/collect-qemu.sh" "$root/build/qemu"
echo "Coconut uses it from $root/build/qemu"
