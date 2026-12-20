#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the kernel that the camera's maker publishes, so that it starts in QEMU.   build_kernel.sh PROFILE [linux-kernel.tar.gz]
# Without a file, it downloads the one the profile names. Work on a Linux disk: the source has files whose names differ only in upper and lower case.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); P=$HERE/profiles/${1:?which profile?}; WORK=${WORK:-$HOME/virtual-camera}; D=$WORK/profiles/$1; TAR=${2:-$D/kernel.tar.gz}
ask() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["kernel"][sys.argv[2]])' "$P/profile.json" "$1"; }
mkdir -p "$D/source" "$D/out"
[ -f "$TAR" ] || { curl -fL --retry 3 -o "$TAR.part" "$(ask url)"; mv "$TAR.part" "$TAR"; }
echo "$(ask sha256)  $TAR" | sha256sum -c -
K=$D/source/$(ask folder)
if [ ! -e "$D/source/.ready" ]; then
  tar -xzf "$TAR" -C "$D/source"
  # The maker may leave its own .config inside: kept apart, because the build needs a clean source
  [ ! -f "$K/.config" ] || mv "$K/.config" "$D/shipped.config"
  bash "$P/kernel_fixes.sh" "$K"
  touch "$D/source/.ready"
fi
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-
M=(make -C "$K" O="$D/out" CC="${CROSS_COMPILE}gcc${GCC--10}" HOSTCFLAGS="-Wall -O2 -fomit-frame-pointer -fcommon")
"${M[@]}" "$(ask defconfig)"
"$K/scripts/kconfig/merge_config.sh" -m -O "$D/out" "$D/out/.config" "$P/kernel.config"
"${M[@]}" olddefconfig
# No option may be dropped in silence
missing=0
while read -r o; do
  case $o in
    CONFIG_*) grep -qxF "$o" "$D/out/.config" || { echo "NOT SET: $o"; missing=1; } ;;
    "# CONFIG_"*" is not set") ! grep -q "^$(echo "$o" | cut -d' ' -f2)=" "$D/out/.config" || { echo "STILL SET: $o"; missing=1; } ;;
  esac
done < "$P/kernel.config"
[ $missing = 0 ] || { echo "check $P/kernel.config"; exit 1; }
"${M[@]}" -j"$(nproc)" Image
ls -la "$D/out/arch/arm64/boot/Image"
