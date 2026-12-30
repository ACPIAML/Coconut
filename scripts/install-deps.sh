#!/usr/bin/env bash
# Install the packages that QEMU and tools/make_hdd.py need (Ubuntu 24.04). Asks for your sudo password.
set -euo pipefail
if [[ $(id -u) == 0 ]]; then
    sudo() { "$@"; }        # such as in a container, which has no sudo
fi
sudo apt-get update
sudo apt-get install -y \
    build-essential ninja-build pkg-config flex bison git \
    python3-venv libglib2.0-dev libpixman-1-dev libfdt-dev \
    libsdl2-dev libslirp-dev libusb-1.0-0-dev libpulse-dev libegl-dev libgles-dev \
    qemu-utils
