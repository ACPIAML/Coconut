#!/usr/bin/env bash
# Boot the IHU from its flash dumps. Extra arguments are passed to QEMU.
#   EMMC  eMMC dump (default firmware/EMMC); without it only the bootloader runs
#   QSPI  QSPI flash dump. By default a copy of firmware/qspi.bin is used,
#         firmware/qspi_matched.bin, whose image records match the eMMC dump
#         (see tools/match_qspi.py)
#   HDD   hard disk image in qcow2 format (default firmware/HDD.qcow2, made by
#         tools/make_hdd.py). Without it no disk is attached
#   UI    how to show the screens: sdl (a window for each) or none. By default
#         windows are opened if WSL can show them
#   GPU   what draws the guest's OpenGL: host (the PC's graphics card) or
#         software. By default the graphics card is used if WSL has access to it
#   AUDIO how to play sound: a QEMU audio driver, such as pa, or none. By default
#         the PC's speakers are used if WSL has access to them
#   USB   image of a USB stick to plug in, a FAT32 disk in raw format. The IHU
#         can write to it, unless USB_READONLY=1 is set
#   INTERNET  1 to let the IHU use the PC's internet connection. It may contact
#         Volvo's servers. Off by default
#   CHANGES  folder that keeps what the guest writes, which is needed for
#         snapshots. By default it is lost on exit
#   LOG   file for a list of the accesses to hardware that is not emulated. It
#         grows by several MB per start. By default it is not made
# The dumps are never modified.
# The boot log is printed here. Press Ctrl-A then X to quit.
# For a snapshot, set CHANGES, press Ctrl-A then C, and enter "savevm NAME".
# "loadvm NAME" goes back to it, also as an argument: run.sh -loadvm NAME
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
build=${COCONUT_BUILD:-$HOME/.cache/coconut/build}
emmc=${EMMC:-$root/firmware/EMMC}
qspi=${QSPI:-}
hdd=${HDD:-$root/firmware/HDD.qcow2}
ui=${UI:-}
drives=()

# add_drive INTERFACE FORMAT FILE
add_drive() {
    if [[ -z ${CHANGES:-} ]]; then
        drives+=(-drive "if=$1,format=$2,file=$3,snapshot=on")
        return
    fi
    local layer=$CHANGES/$1.qcow2 base
    base=$(realpath "$3")
    if [[ ! -f $layer ]]; then
        mkdir -p "$CHANGES"
        qemu-img create -q -f qcow2 -F "$2" -b "$base" "$layer"
    elif [[ $base -nt $layer.base || $(<"$layer.base") != "$base" ]]; then
        echo "$CHANGES belongs to another $base: use a new folder" >&2
        exit 1
    fi
    printf '%s\n' "$base" >"$layer.base"
    drives+=(-drive "if=$1,format=qcow2,file=$layer")
}

if [[ -z $ui ]]; then
    ui=none
    if [[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]]; then
        ui=sdl
    else
        echo "WSL has no display: running without a window" >&2
    fi
fi

if [[ -f $emmc ]]; then
    add_drive sd raw "$emmc"
elif [[ -n ${EMMC:-} ]]; then
    echo "$emmc: no such file" >&2
    exit 1
else
    echo "No eMMC dump at $emmc: Windows CE will not load" >&2
fi

if [[ -f $hdd ]]; then
    add_drive ide qcow2 "$hdd"
elif [[ -n ${HDD:-} ]]; then
    echo "$hdd: no such file" >&2
    exit 1
else
    echo "No hard disk image at $hdd: see tools/make_hdd.py" >&2
fi

if [[ -z $qspi ]]; then
    qspi=$root/firmware/qspi.bin
    if [[ ! -f $qspi ]]; then
        echo "No QSPI flash dump at $qspi: see docs/dump-spec.md" >&2
        exit 1
    fi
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
add_drive mtd raw "$qspi"

gpu=${GPU:-}
if [[ -z $gpu ]]; then
    gpu=software
    [[ -e /dev/dxg && -e /usr/lib/wsl/lib/libd3d12.so ]] && gpu=host
fi
case $gpu in
host)
    export GALLIUM_DRIVER=${GALLIUM_DRIVER:-d3d12}
    export LD_LIBRARY_PATH=/usr/lib/wsl/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
    ;;
software) export GALLIUM_DRIVER=llvmpipe ;;
*)
    echo "GPU must be host or software" >&2
    exit 1
    ;;
esac

audio=${AUDIO:-}
if [[ -z $audio ]]; then
    audio=none
    [[ -S /mnt/wslg/PulseServer || -n ${PULSE_SERVER:-} ]] && audio=pa
fi
if [[ $audio == pa* && -z ${PULSE_SERVER:-} && -S /mnt/wslg/PulseServer ]]; then
    export PULSE_SERVER=unix:/mnt/wslg/PulseServer
fi

if [[ -n ${USB:-} ]]; then
    if [[ ! -f $USB ]]; then
        echo "$USB: no such file" >&2
        exit 1
    fi
    usb_readonly=off
    if [[ ${USB_READONLY:-0} != 0 ]]; then
        usb_readonly=on
    fi
    # Without a port, QEMU adds a hub that Windows CE does not get along with
    drives+=(-drive "if=none,id=stick,format=raw,file=$USB,readonly=$usb_readonly"
             -device usb-storage,bus=usb-bus.0,port=1,drive=stick)
fi

network=()
if [[ ${INTERNET:-0} != 0 ]]; then
    # The addresses are those that hw/arm/volvo_ihu_vcm.c expects
    network=(-netdev "user,id=net,net=198.18.0.0/16,host=198.18.32.2,dns=198.18.32.3"
             -global volvo-ihu-vcm.internet=net)
fi

log=()
if [[ -n ${LOG:-} ]]; then
    log=(-d unimp,guest_errors -D "$LOG")
fi

exec "$build/qemu-system-arm" -M volvo-ihu -display "$ui" -audio "$audio" \
    "${drives[@]}" "${network[@]}" \
    -serial mon:stdio "${log[@]}" "$@"
