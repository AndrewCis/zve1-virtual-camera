#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the two example jobs: out/careful and out/careless.
set -euo pipefail
cd "$(dirname "$0")"; rm -rf out; mkdir -p out/careful out/careless
CC=${CC:-aarch64-linux-gnu-gcc}
# The same script, with a line that starts the program in place of the spare room: same length, and only one sector changes
python3 - <<'P'
old = open("stock.sh", "rb").read()
spare = next(x for x in old.split(b"\n") if x.endswith(b"(spare room)"))
line = b"[ -x /setting/demo ] && /setting/demo &"
assert old.count(spare) == 1 and len(line) <= len(spare)
new = old.replace(spare, line + b" " * (len(spare) - len(line)))
changed = {i // 512 for i in range(len(old)) if old[i] != new[i]}
assert len(new) == len(old) and len(changed) == 1, f"it changes {len(changed)} sectors: move the spare room"
open("out/patched.sh", "wb").write(new)
P
cp stock.sh out/; $CC -O2 -Wall -static -nostdlib -ffreestanding -s -o out/program program.c
for kind in careful careless; do
  D=; [ $kind = careful ] || D=-DCARELESS
  (cd out && $CC -O2 -Wall -Wextra -shared -fPIC $D -o $kind/install.so ../demo.c && $CC -O2 -Wall -Wextra -shared -fPIC $D -DUNINSTALL -o $kind/uninstall.so ../demo.c)
  cp out/stock.sh out/patched.sh out/program out/$kind/
  sed "s/@KIND@/$kind/" job.json > out/$kind/job.json
done
ls -l out/careful out/careless
