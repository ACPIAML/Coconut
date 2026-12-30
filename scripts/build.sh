#!/usr/bin/env bash
# Configure (first run only) and build qemu-system-arm.
# The build directory is on the Linux filesystem because /mnt/c is slow.
#   COCONUT_BUILD  build directory (default ~/.cache/coconut/build)
#   JOBS           parallel jobs   (default: at most 1 per GB of free RAM)
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
build=${COCONUT_BUILD:-$HOME/.cache/coconut/build}

mem_gb=$(awk '/MemAvailable/ {print int($2 / 1048576)}' /proc/meminfo)
jobs=$(nproc)
if [ "$mem_gb" -lt "$jobs" ]; then jobs=$((mem_gb > 0 ? mem_gb : 1)); fi
jobs=${JOBS:-$jobs}

mkdir -p "$build"
cd "$build"
if [ ! -f build.ninja ]; then
    "$root/qemu/configure" \
        --target-list=arm-softmmu \
        --enable-sdl --enable-slirp --enable-pa --enable-vnc --enable-libusb \
        --disable-docs --disable-tools --disable-guest-agent
fi
ninja -j "$jobs" qemu-system-arm
echo "Built $build/qemu-system-arm"
