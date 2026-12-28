#!/usr/bin/env bash
# Puts QEMU and the libraries it needs in one folder: collect-qemu.sh FOLDER
# Runs in the UCRT64 shell of MSYS2 after scripts/build-windows.sh.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
build=${COCONUT_BUILD:-$root/build/qemu-windows}
output=$1
mkdir -p "$output"
rm -f "$output"/*.{exe,dll}

strip -o "$output/qemu-system-arm.exe" "$build/qemu-system-arm.exe"
strip -o "$output/qemu-img.exe" "$build/qemu-img.exe"
ldd "$output"/*.exe |
    awk -v prefix="$MINGW_PREFIX/bin/" 'index($3, prefix) == 1 {print $3}' |
    sort -u | xargs -r cp -t "$output"

# The licences of what is shipped
mkdir -p "$output/licenses"
cp "$root/qemu/COPYING" "$root/qemu/COPYING.LIB" "$output/licenses"
for library in "$output"/*.dll; do
    package=$(pacman -Qqo "$MINGW_PREFIX/bin/$(basename "$library")")
    folder=$MINGW_PREFIX/share/licenses/${package#"$MINGW_PACKAGE_PREFIX"-}
    if [[ -d $folder ]]; then cp -r "$folder" "$output/licenses"; fi
    pacman -Q "$package"
done | sort -u >"$output/licenses/packages.txt"
