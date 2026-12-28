#!/usr/bin/env bash
# Boot the IHU from its flash dumps. Extra arguments are passed to QEMU.
#   EMMC  eMMC dump (default firmware/EMMC); without it only the bootloader runs
#   QSPI  QSPI flash dump. By default a copy of firmware/s_qspi.bin is used,
#         firmware/qspi_matched.bin, whose image records match the eMMC dump
#         (see tools/match_qspi.py)
#   UI    how to show the screens: sdl (a window for each) or none. By default
#         windows are opened if WSL can show them
#   LOG   file for unmodelled register accesses (default qemu.log in the
#         build directory)
# The dumps are never modified: what the guest writes is lost on exit.
# The boot log is printed here. Press Ctrl-A then X to quit.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
build=${COCONUT_BUILD:-$HOME/.cache/coconut/build}
emmc=${EMMC:-$root/firmware/EMMC}
qspi=${QSPI:-}
ui=${UI:-}
drives=()


if [[ -f $emmc ]]; then
    drives+=(-drive "if=sd,format=raw,file=$emmc,snapshot=on")
elif [[ -n ${EMMC:-} ]]; then
    echo "$emmc: no such file" >&2
    exit 1
else
    echo "No eMMC dump at $emmc: Windows CE will not load" >&2
fi

if [[ -z $qspi ]]; then
    qspi=$root/firmware/s_qspi.bin
    if [[ -f $emmc ]]; then
        matched=$root/firmware/qspi_matched.bin
        # An EMMC given by the caller may differ from the last one used
        if [[ -n ${EMMC:-} || ! -f $matched || $qspi -nt $matched ||
              $emmc -nt $matched || $root/tools/match_qspi.py -nt $matched ]]; then
            python3 "$root/tools/match_qspi.py" "$qspi" "$emmc" "$matched.tmp"
            mv "$matched.tmp" "$matched"
        fi
        qspi=$matched
    fi
fi
drives+=(-drive "if=mtd,format=raw,file=$qspi,snapshot=on")

exec "$build/qemu-system-arm" -M volvo-ihu -display none -nographic -audio none \
    "${drives[@]}" \
    -serial mon:stdio -d unimp,guest_errors -D "${LOG:-$build/qemu.log}" "$@"
