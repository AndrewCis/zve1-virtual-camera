# Virtual camera for the Sony ZV-E1

Test a persistent camera installer on your computer before it touches a camera.

It starts the Linux kernel that Sony publishes for the ZV-E1 (firmware 2.02) in QEMU, gives it two disks shaped like the camera's, and runs your own ARM64 installer **without changing a byte**. Then it cuts the power at every write, makes the memory chip fail, fills the disk, and puts the camera to sleep and wakes it up. After each one it checks whether the camera would still start.

> **It is not a whole camera.** There is no sensor, picture, menu, Sony application or real flash chip. It can show that an installer is wrong. It cannot show that an installer is safe. A clean result is a reason to go on to the next step, not a guarantee.

## What it checks

| Test | What happens | What has to be true afterwards |
|---|---|---|
| `run` | Installs and uninstalls once | The report says so, and the disks agree |
| `cuts` | The power goes at every write: whole, half done and out of order | File systems without errors, every other file intact, start-up script readable |
| `recover` | The cut disks are switched on again | The camera's service starts once, uninstall puts everything back, install finishes |
| `faults` | One sector fails at writing or reading, once or always | The installer never says DONE when it is not, and uninstall works later |
| `full` | Almost no room on the settings disk | It finishes well, or leaves the camera as it was |
| `image` | It wakes from an old image of its memory, with the old script already read | The disk is right anyway |
| `sleep` | It sleeps and wakes up to 30 times, and loses the battery while asleep | The program is still alive, and there is nothing to repair on the disk |
| `readonly` | Runs the helpers that should only read | Not one sector written |
| `repair` | Runs the camera's own disk repair program | It finds nothing to repair, or repairs without touching other files |

We wrote it for our own open gate installer, which is not published and has never been run on a camera: it is waiting for more tests. The virtual camera found these problems in it, all fixed now:

1. A power cut could leave the start-up script half old and half new, and the camera without Bluetooth.
2. A power cut while uninstalling could leave the program's name with nothing inside.
3. A power cut while renaming the program could block the next install.

A fourth one came from reading a program of the camera, and it is now in the `full` test: the installer did not look at the free space, and the camera repairs that disk by itself when it is almost full.

## Try it

You need Linux, or Windows with WSL. Tested only on **Ubuntu 22.04**, on a 64-bit Intel/AMD computer. Work in a folder of the Linux disk, not under `/mnt/c`. It takes about 5 GB with the tools.

```bash
git clone https://github.com/AndrewCis/zve1-virtual-camera
cd zve1-virtual-camera
./setup_linux.sh                                  # once: tools from Ubuntu's repositories
./build_kernel.sh zve1_202                        # once: downloads Sony's kernel source (105 MB) and builds it
examples/demo/build.sh                            # two pretend installers
./vcam.py examples/demo/out/careful all           # this one passes: about 6 minutes with 24 threads
./vcam.py examples/demo/out/careless prepare
./vcam.py examples/demo/out/careless cuts         # this one works every time, until the power goes
```

Both examples do the same: they leave a program on the settings disk and start it from the camera's start-up script. The careless one copies the new script over the old one, as `cp` does.

Results of 20 December 2026. The number of cuts changes a little from one run to the next:

| Installer | Ways to be left after a cut | Bad | Cut disks switched on again | Bad | The other tests |
|---|---|---|---|---|---|
| Careless example | 2,943 | 1,055 | 390 | 206 | not run |
| Careful example | 2,466 | 0 | 224 | 0 | pass; it has nothing for `readonly` and `repair` |
| Our open gate installer | 5,985 | 0 | 154 | 0 | pass |

The careful example was not right at first either. The tests found two faults in it: a cut while renaming the program could damage the next install, and replacing the program while it was running could lose room on the disk.

## Test your own installer

Make a folder with your files and a `job.json`:

```json
{
  "name": "my-installer",
  "profile": "zve1_202",
  "report": "/tmp_wbshd/report.txt",
  "install":   {"helper": "install.so",   "done": "INSTALL_DONE"},
  "uninstall": {"helper": "uninstall.so", "done": "UNINSTALL_DONE"},
  "script":  {"path": "/usr/bin/startBTCore.sh", "stock": "stock.sh", "patched": "patched.sh"},
  "service": "/usr/bin/bsa_server",
  "program": {"path": "/setting/myprogram", "file": "myprogram"}
}
```

- `install` and `uninstall`: libraries that work as soon as they are loaded, as the camera's USB service loads them. `done` is the text in the report that means it finished.
- `script`: the file that your installer changes on the system disk, before and after. The original comes from **your own camera**.
- `service`: what that script has to start. A pretend one takes its place and counts how many times it is called.
- `program`: what your installer leaves in the main folder of the settings disk.

Optional:

| Key | For |
|---|---|
| `alarms` | Texts that warn that something dangerous happened. A half-written script without one of them is an error |
| `refuses_mixed` | What install says when the script is neither the old one nor the new one |
| `keeps` | Other files that your program leaves on purpose, such as `"/mine_*.txt"`. Uninstall still has to delete them |
| `min_free` | Bytes. Below that, install has to refuse |
| `read_only` | List of `{"helper", "done"}` that must not write anything |
| `self_check` | If your installer runs the new program to check itself: `command`, `file`, `wait_for` and the `answer` of a healthy camera. The program does run here, but there is no sensor for it to look at |
| `camera_programs` | Folder with `busybox` and `dosfsck` **from your own camera**. Without it, Ubuntu's shell is used and `repair` is skipped |
| `camera_links` | The names that are links to `busybox` on your camera (`ls -l /bin /sbin`). The start-up script finds only these here. Give the real list: a command that exists in the test and not on the camera hides a script that does nothing there. The ZV-E1, for example, has no `md5sum`, only `busybox md5sum` |
| `script_checks_it` | Inside `program`: `true` if your start line runs the program only when its file is the exact one. Then a different program must not start |

It only knows installers that change **one** script on the system disk and leave **one** program on the settings disk.

## Other cameras

A camera is a folder in `profiles/`. Only the ZV-E1 with firmware 2.02 is there. For another one you need:

1. **Its kernel source.** Sony publishes one per model and firmware at [oss.sony.net](https://oss.sony.net/Products/Linux/DI/category01.html). `kernel_fixes.sh` and `kernel.config` will probably need changes.
2. **Its disks:** `/proc/partitions`, `/proc/mounts` and the first sectors of both partitions, read from that camera.
3. **Its start-up script**, also from that camera.

The system disk has to be ext2, and the settings disk FAT12 or FAT16. This tests installers: it does not find the values that make open gate work on another sensor.

## What is not here

No file of Sony's: no firmware, programs or scripts. The kernel source is downloaded from Sony, under its own license (GPL-2.0). The profile has only measurements: sizes, offsets and mount options. If you read files from your camera, keep them out of your repository; `.gitignore` already skips a folder called `local/`.

## Limits

- The real flash chip has its own controller. Here, a sector of 512 bytes is written whole or not at all, and a flush is always obeyed.
- `cuts` tries every order when there are ten sectors or fewer waiting. With more, it takes a sample.
- The system disk is smaller than the real one, to be able to check thousands of copies. `run --full-size` uses the real size.
- The people who wrote the installer wrote this too. If we misunderstood the camera, both share the mistake.
- It reads the disks with its own code. `recover` compares what it reads with what the camera's kernel sees, because that code was wrong twice while we wrote it.
- It was written with the help of AI (Claude).
- It is not a Sony project, and Sony has nothing to do with it. What you do to your camera is your own risk.

## License

[GPL-3.0-or-later](LICENSE). What `kernel_fixes.sh` adds to the kernel is GPL-2.0-only, like the kernel.
