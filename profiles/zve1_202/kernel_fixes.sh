#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# What has to change in Sony's kernel source, outside the camera.   kernel_fixes.sh SOURCE_FOLDER
set -euo pipefail
K=$1
# This option only changes how a FAT disk goes to sleep and wakes up, but Sony ties it to its own memory-image system, which cannot be built here
sed -i '/^config SNSC_FS_FAT_KEEP_CONSISTENCY_ON_SSBOOT/,/^config SNSC_FS_FLUSH/{/depends on SNSC_SSBOOT/d}' "$K/fs/Kconfig.snsc"
# This kind of memory does not exist without Sony's chip. Only a boot option that is not used here asks for it
sed -i 's/type = MT_NORMAL_EXEC;/type = MT_NORMAL_NC;/' "$K/arch/arm64/mm/init.c"
cat >> "$K/arch/arm64/mm/init.c" <<'C'

/* virtual camera: two functions of Sony's chip that are not needed here (memory reserved from the command line, and its watchdog) */
int __weak __init rmem_arm_add(phys_addr_t base, phys_addr_t size, int type) { return 0; }
int __weak watchdog_touch_exception(void) { return 0; }
C
