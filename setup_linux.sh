#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run once on Ubuntu (tested on 22.04): the tools that build the kernel and run the virtual camera, all from Ubuntu's own repositories.
set -euo pipefail
WORK=${WORK:-$HOME/virtual-camera}; SUDO=; [ "$(id -u)" = 0 ] || SUDO=sudo
$SUDO apt-get update
$SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends build-essential gcc-10-aarch64-linux-gnu gcc-aarch64-linux-gnu libc6-dev-arm64-cross \
  bc bison flex libssl-dev libelf-dev qemu-system-arm e2fsprogs dosfstools mtools fdisk cpio python3 ca-certificates curl
# A static arm64 busybox for inside the virtual camera. A package list of its own, so this computer's apt settings stay as they are.
. /etc/os-release
D=$WORK/arm64; mkdir -p "$D/lists/partial" "$D/cache/archives/partial"; cd "$D"
echo "deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports $VERSION_CODENAME main universe" > arm64.list
A=(apt-get -o Dir::Etc::SourceList="$D/arm64.list" -o Dir::Etc::SourceParts=/dev/null -o Dir::State::Lists="$D/lists" -o Dir::Cache="$D/cache" -o Dir::State::Status=/dev/null
   -o APT::Architecture=arm64 -o APT::Architectures=arm64 -o APT::Sandbox::User="$(id -un)" -o Debug::NoLocking=1)
"${A[@]}" update
"${A[@]}" download busybox-static
dpkg-deb -x busybox-static_*_arm64.deb busybox
[ -x busybox/bin/busybox ] || [ -x busybox/usr/bin/busybox ] || { echo "no arm64 busybox"; exit 1; }
echo "ready: $D"
