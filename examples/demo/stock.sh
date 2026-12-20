#!/bin/sh
# The start-up script of a pretend camera. It was written for this example: nothing in it comes from a real camera.
#
# A real one starts a service that the camera cannot do without, such as Bluetooth. That is why a half-written script matters:
# if it does not reach its last line, the service never starts, and nobody sees why.

LOG=/tmp/service.log
DEVICE=/dev/ttyDEMO
SPEED=3000000

# Some padding, so that the script takes more than one sector of 512 bytes. A power cut can leave each sector old or new.
# ................................................................................................................
# ................................................................................................................

wait_for_device() {
	n=0
	while [ $n -lt 3 ]
	do
		[ -e "$1" ] && return 0
		n=3
	done
	return 1
}

wait_for_device $DEVICE || echo "no device, going on" > $LOG

#                                                            (spare room)

# ................................................................................................................
# ................................................................................................................
# ................................................................................................................

/usr/bin/demo_service -d $DEVICE -s $SPEED
