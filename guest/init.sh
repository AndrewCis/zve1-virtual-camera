#!/bin/busybox sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Start-up of the virtual camera. Mounts the two disks with the options that the real camera shows in /proc/mounts, and does the tasks it is asked for.
PATH=/bin; export PATH
CAM=/camera:/bin                                                 # what the camera runs uses the camera's own programs, if the job has them
set -a; . /etc/camera.env; set +a
mount -t proc proc /proc; mount -t sysfs none /sys; mount -t devtmpfs none /dev 2>/dev/null
echo 4 > /proc/sys/kernel/printk
for d in $TMPFS; do mount -t tmpfs none $d; done
tasks=$(sed 's/.*tasks=\([^ ]*\).*/\1/' /proc/cmdline | tr , ' ')
node() { IFS=: read a b < /sys/class/block/$1/dev; mknod /dev/$2 b $a $b; }
node vda$SYS_NUMBER $SYS_DEVICE; node vda$SET_NUMBER $SET_DEVICE
settings() { mount -t vfat -o $SET_OPTIONS /dev/$SET_DEVICE $SET_MOUNT; echo "@@SETTINGS $?"; }
written() { tr -s ' ' < /sys/block/vda/stat | cut -d' ' -f8; }     # sectors written since the start
# By the name of its file, wherever it runs from: a program may start again from a copy of itself elsewhere, under the same name.
running() { ps | grep -E "/${PROGRAM##*/}( |\$)" | grep -v grep | sed 's/^ *\([0-9]*\) .*/\1/' | tr '\n' ' '; }
doze() { echo freezer > /sys/power/pm_test; echo freeze > /sys/power/state; }

do_tasks() {
  for t in "$@"; do
    case $t in
      helper:*)                                                  # what the camera's USB service does: loads a library, and the library works while it loads
        h=${t#helper:}; rm -f $REPORT; before=$(written)
        PATH=$CAM loader /helpers/$h; r=$?
        echo "@@REPORT $h rc=$r written=$(( $(written) - before ))"; cat $REPORT; echo; echo "@@END" ;;
      look)
        echo "@@LOOK"; sha256sum $SCRIPT $PROGRAM 2>&1; grep " $SYS_MOUNT " /proc/mounts; echo "@@FILES"; ls -1A $SET_MOUNT; echo "@@END" ;;
      sleep)                                                     # the power switch: disks to read-only, programs frozen, and all of it undone when it is switched on
        echo 0 > /sys/module/suspend/parameters/pm_test_delay; doze; echo "@@SLEPT rc=$? $(grep -c " $SET_MOUNT vfat rw" /proc/mounts)" ;;
      sleep_long)                                                # the same, but it stays asleep so that the machine can be cut or saved
        echo 60 > /sys/module/suspend/parameters/pm_test_delay; echo 8 > /proc/sys/kernel/printk; doze ;;
      running) echo "@@RUNNING pid=$(running)" ;;
      service)                                                   # the camera's start-up script, as it is now, with a pretend service. It finds the camera's programs only
        echo "@@SERVICE"; rm -f /tmp/service_calls; PATH=/camera sh $SCRIPT; echo "rc=$?"; sleep 1
        echo "service=$(cat /tmp/service_calls 2>/dev/null | wc -l) programs=$(running | wc -w)"; echo "@@END" ;;
      repair)                                                    # what the camera does with this disk when it repairs it
        umount $SET_MOUNT 2>/dev/null; echo "@@REPAIR umount=$?"; PATH=$CAM sh -c "/camera/$REPAIR /dev/$SET_DEVICE" 2>&1; echo "@@REPAIRED rc=$?"
        grep -q " $SET_MOUNT " /proc/mounts || settings ;;
      forget) echo 1 > /proc/sys/vm/drop_caches ;;               # throws away what it had read from the disks
    esac
  done
}

mount -t ext2 -o $SYS_OPTIONS /dev/$SYS_DEVICE $SYS_MOUNT; echo "@@SYSTEM $?"
if [ "$tasks" = image ]; then
  # The camera keeps an image of its memory, with both disks mounted and some files already read, and wakes up from it. The machine is stopped here to save that image.
  sha256sum $SCRIPT; ls -laR $SYS_MOUNT > /dev/null
  settings; ls -laR $SET_MOUNT > /dev/null; cat $SET_MOUNT/* > /dev/null 2>&1; df $SET_MOUNT; echo > $SET_MOUNT/step; rm $SET_MOUNT/step
  echo 3 > /sys/module/suspend/parameters/pm_test_delay; echo 8 > /proc/sys/kernel/printk
  doze; echo 4 > /proc/sys/kernel/printk
  echo "@@AWAKE"
  while read -r l; do do_tasks $l; echo "@@DONE"; done
fi
settings
do_tasks $tasks
dmesg | grep -iE 'ext2|fat-fs|i/o error|remount|oops|panic|BUG' | grep -v 'not properly unmounted\|command line' | sed 's/^/@k /'
echo "@@OFF"
poweroff -f -n
