#!/usr/bin/env bash
# Install the packages QEMU needs (Ubuntu 24.04). Asks for your sudo password.
set -euo pipefail
sudo apt-get update
sudo apt-get install -y \
    build-essential ninja-build pkg-config flex bison git \
    python3-venv libglib2.0-dev libpixman-1-dev libfdt-dev \
    libsdl2-dev libslirp-dev gcc-arm-none-eabi gdb-multiarch
