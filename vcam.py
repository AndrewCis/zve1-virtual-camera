#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A virtual camera for testing persistent installers: the kernel that the camera's maker publishes, two disks shaped like the camera's, and your own
arm64 files without changing a byte. Runs on Linux (or WSL), never on a camera.

    vcam.py JOB prepare      builds the start-up and the factory disks. Do it again after any change in the job
    vcam.py JOB run          installs and uninstalls once and shows the reports (--full-size: a system disk as big as the camera's)
    vcam.py JOB cuts         cuts the power at every write: whole, half done and out of order
    vcam.py JOB recover      switches on the disks that were cut (needs `cuts` first): service, uninstall, install
    vcam.py JOB faults       the memory chip fails at every write and read, once or always
    vcam.py JOB full         the settings disk is almost full
    vcam.py JOB image        wakes up from an old image of the memory, as the camera does
    vcam.py JOB sleep        goes to sleep and wakes up many times, and loses the battery while asleep
    vcam.py JOB readonly     the helpers that should not write anything
    vcam.py JOB repair       the camera's own disk repair program (only if the job has it; needs `cuts` first)
    vcam.py JOB all          everything above, in order

JOB is a folder with a job.json. Ends with 0 only if nothing is wrong."""
import argparse
import hashlib
import json
import multiprocessing
import os
import pickle
import random
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from fnmatch import fnmatch
from functools import lru_cache
from itertools import combinations, count
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ext2 import Disk                                             # noqa: E402

S = 512
CROSS = Path("/usr/aarch64-linux-gnu/lib")
TMP = Path("/dev/shm" if os.access("/dev/shm", os.W_OK) else tempfile.gettempdir()) / f"vcam-{os.getpid()}"            # in memory if possible. One per process: several tests can run at once
NUMBER = count()                                                  # a different name for every temporary file
BAD = []                                                          # what went wrong in this run


def sh(*a, **k):
    r = subprocess.run([str(x) for x in a], capture_output=True, stdin=subprocess.DEVNULL, **k)
    if r.returncode:
        raise SystemExit(f"{a}\n{r.stdout.decode('latin1')}{r.stderr.decode('latin1')}")
    return r.stdout


def bad(*what):
    BAD.append(what)
    if len(BAD) <= 12:
        print("BAD", *what, flush=True)


# ---- the job and the profile

def load(folder, options):
    """Puts the job and its camera in module variables: the processes that judge the disks inherit them."""
    global JOB, PROFILE, SYS, SET, OUT, WORK, KERNEL, INITRD, SYSTEM, SETTINGS, TOTAL, STOCK, PATCHED, PROGRAM, PREVIOUS, SCRIPT_IN, SERVICE_IN, PROGRAM_IN, BIG, MACHINES, PROCESSES
    folder = Path(folder).resolve()
    JOB = json.loads((folder / "job.json").read_text(encoding="utf8"))
    JOB["folder"] = folder
    PROFILE = json.loads((HERE / "profiles" / JOB["profile"] / "profile.json").read_text(encoding="utf8"))
    SYS, SET, BIG, MACHINES, PROCESSES = PROFILE["system"], PROFILE["settings"], options.full_size, options.machines, options.processes
    WORK = Path(os.environ.get("WORK", Path.home() / "virtual-camera"))
    OUT = WORK / "jobs" / JOB["name"]
    KERNEL = WORK / "profiles" / JOB["profile"] / "out/arch/arm64/boot/Image"
    INITRD = OUT / "initrd.gz"
    SETTINGS = (2048, SET["kb"] * 2)                              # first sector and how many
    SYSTEM = (4096 + SETTINGS[1], (SYS["kb"] if BIG else SYS["test_kb"]) * 2)
    TOTAL = SYSTEM[0] + SYSTEM[1] + 2048
    STOCK, PATCHED, PROGRAM = ((folder / f).read_bytes() for f in (JOB["script"]["stock"], JOB["script"]["patched"], JOB["program"]["file"]))
    PREVIOUS = PROGRAM[:-100] + bytes([PROGRAM[-100] ^ 1]) + PROGRAM[-99:]                     # one installed before, with one byte changed
    SCRIPT_IN, SERVICE_IN = (p[len(SYS["mount"]):] for p in (JOB["script"]["path"], JOB["service"]))
    PROGRAM_IN = JOB["program"]["path"][len(SET["mount"]):].lower()
    if PROGRAM_IN.count("/") != 1:
        raise SystemExit("the program must be in the main folder of the settings disk")


def helper(what):
    return f"helper:{JOB[what]['helper']}"


def done(what, text):
    return JOB[what]["done"] in text


def prepare():
    for tool in "qemu-system-aarch64 aarch64-linux-gnu-gcc mke2fs e2fsck mkfs.vfat fsck.vfat mcopy sfdisk cpio".split():
        if not shutil.which(tool):
            raise SystemExit(f"{tool} is missing: run setup_linux.sh")
    if not KERNEL.exists():
        raise SystemExit(f"no kernel: run build_kernel.sh {JOB['profile']}")
    d = OUT / "root"
    shutil.rmtree(OUT, ignore_errors=True)
    for n in ("bin", "camera", "lib", "proc", "sys", "dev", "etc", "helpers", SYS["mount"][1:], SET["mount"][1:], *(x[1:] for x in PROFILE["folders"] + PROFILE["tmpfs"])):
        (d / n).mkdir(parents=True, exist_ok=True)
    ours = next(p for p in (WORK / "arm64/busybox/bin/busybox", WORK / "arm64/busybox/usr/bin/busybox") if p.exists())
    shutil.copy(ours, d / "bin/busybox")
    for n in "mount umount mkdir mknod cat echo sed tr cut wc grep rm ls df sha256sum ps sleep dmesg poweroff killall mv cp test [ expr read head printf true sync".split():
        os.symlink("busybox", d / "bin" / n)
    for n in ("ld-linux-aarch64.so.1", "libc.so.6", "libpthread.so.0", "libdl.so.2"):
        shutil.copy((CROSS / n).resolve(), d / "lib" / n)
    sh("aarch64-linux-gnu-gcc", "-O1", "-Wall", "-rdynamic", "-o", d / "bin/loader", HERE / "guest/loader.c", "-ldl")
    theirs = JOB["folder"] / JOB["camera_programs"] if "camera_programs" in JOB else None
    shutil.copy(theirs / "busybox" if theirs else ours, d / "camera/busybox")
    for n in JOB.get("camera_links", "sh mv sleep echo rm cat killall test [".split()):
        os.symlink("busybox", d / "camera" / n)
    os.symlink("/camera/busybox", d / "bin/sh")
    if theirs:
        repair_program = SET["repair"].split()[0]
        shutil.copy(theirs / repair_program, d / "camera" / repair_program)
        # The camera's busybox asks for this library when it starts, for passwords that are not used here
        (TMP / "c.c").write_text("char *crypt(const char *a, const char *b) { (void)a; (void)b; return 0; }\n")
        (TMP / "c.map").write_text("GLIBC_2.17 { global: crypt; local: *; };\n")
        sh("aarch64-linux-gnu-gcc", "-shared", "-fPIC", "-nostdlib", "-Wl,-soname,libcrypt.so.1", f"-Wl,--version-script={TMP / 'c.map'}", "-o", d / "lib/libcrypt.so.1", TMP / "c.c")
    for p in (d / "camera").iterdir():
        if not p.is_symlink():
            p.chmod(0o755)
    (d / "init").write_bytes((HERE / "guest/init.sh").read_bytes().replace(b"\r", b""))
    (d / "init").chmod(0o755)
    check = JOB.get("self_check", {})
    env = {"SYS_NUMBER": SYS["number"], "SYS_DEVICE": SYS["device"], "SYS_MOUNT": SYS["mount"], "SYS_OPTIONS": SYS["options"],
           "SET_NUMBER": SET["number"], "SET_DEVICE": SET["device"], "SET_MOUNT": SET["mount"], "SET_OPTIONS": SET["options"], "REPAIR": SET["repair"],
           "TMPFS": " ".join(PROFILE["tmpfs"]), "REPORT": JOB["report"], "SCRIPT": JOB["script"]["path"], "PROGRAM": JOB["program"]["path"],
           "CHECK_COMMAND": check.get("command", ""), "CHECK_FILE": check.get("file", ""), "CHECK_WAIT": check.get("wait_for", ""), "CHECK_ANSWER": check.get("answer", "")}
    (d / "etc/camera.env").write_bytes("".join(f"{k}={shlex.quote(str(v))}\n" for k, v in env.items()).encode())
    for n in (JOB["install"]["helper"], JOB["uninstall"]["helper"], *(x["helper"] for x in JOB.get("read_only", []))):
        shutil.copy(JOB["folder"] / n, d / "helpers" / n)
        print(f"{n}: sha256 {hashlib.sha256((d / 'helpers' / n).read_bytes()).hexdigest()}")
    sh("bash", "-c", f"cd {shlex.quote(str(d))} && find . | cpio -o -H newc --quiet | gzip -1 > {shlex.quote(str(INITRD))}")
    for x in PROFILE["disks"]:                                    # made now, so that two tests at once do not both make them
        factory_disk(x)
    print(f"ready: {PROFILE['name']}, {len(PROFILE['disks'])} disks, shell {'from the camera' if theirs else 'from Ubuntu'}")


# ---- the factory disks

@lru_cache(None)
def system_files():
    r = random.Random(1)
    a = {SCRIPT_IN: STOCK, SERVICE_IN: b'#!/bin/sh\necho "$0 $*" >> /tmp/service_calls\n', "/bin/firmware.bin": r.randbytes(40000), "/lib/big.so": r.randbytes(900_000)}
    a.update({f"/bin/b{i}": r.randbytes(300 * i + 1) for i in range(25)})
    a.update({f"/lib/l{i}.so": r.randbytes(900 * i + 1) for i in range(60)})
    return a


@lru_cache(None)
def settings_files(name):
    """Files of the same size as the camera's. With `fill_to` N they take exactly up to cluster N - 1, so that the program starts at N: in FAT12, the entries
    341 and 682 are split between two sectors of the table."""
    x, r = next(x for x in PROFILE["disks"] if x["name"] == name), random.Random(2)
    if "fill_to" in x:
        mkfs = SET["layouts"][x["settings"]]
        cluster = int(mkfs[mkfs.index("-s") + 1]) * S
        a = {"/cfg0.bin": r.randbytes(4096), "/cfg1.bin": r.randbytes((x["fill_to"] - 4) * cluster)}            # from cluster 2; the last one is for type.txt
    else:
        a = {f"/cfg{i}.bin": r.randbytes(n) for i, n in enumerate(SET["file_sizes"])}
    return {**a, "/type.txt": name.encode()}


def factory_disk(x):
    f = OUT / f"factory_{x['name']}{'_full' if BIG else ''}.img"
    if f.exists():
        return f
    d = TMP / f"make_{x['name']}"
    for root, files in (("system", system_files()), ("settings", settings_files(x["name"]))):
        for n, b in files.items():
            p = d / root / n[1:]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b)
            p.chmod(0o755)
            os.utime(p, (1700000000, 1700000000))
    kb, inodes = SYS["fs_kb"] if BIG else SYS["test_kb"], SYS["inodes_per_group"].get(x["system"])
    layout = SYS["layouts"][x["system"]]
    if inodes:
        layout = [*layout, "-N", -(-kb // int(layout[layout.index("-g") + 1])) * inodes]
    sh("mke2fs", "-q", "-F", "-t", "ext2", *layout, "-m", "0", "-d", d / "system", d / "system.img", f"{kb}k")
    with open(d / "settings.img", "wb") as g:
        g.truncate(SETTINGS[1] * S)
    sh("mkfs.vfat", *SET["layouts"][x["settings"]], d / "settings.img")
    sh("mcopy", "-i", d / "settings.img", "-Q", *sorted((d / "settings").iterdir()), "::")
    with open(f, "wb") as g:
        g.truncate(TOTAL * S)
    table = f"label: gpt\n{SET['number']} : start={SETTINGS[0]}, size={SETTINGS[1]}\n{SYS['number']} : start={SYSTEM[0]}, size={SYSTEM[1]}\n"
    subprocess.run(["sfdisk", "-q", str(f)], input=table.encode(), check=True)
    with open(f, "r+b") as g:
        for z, n in ((SETTINGS, "settings.img"), (SYSTEM, "system.img")):
            g.seek(z[0] * S)
            g.write((d / n).read_bytes())
    shutil.rmtree(d)
    return f


def some_disks():
    """The first two and the first FAT16: enough for the tests that do not depend on every layout."""
    a = PROFILE["disks"]
    return [*a[:2], *[x for x in a[2:] if "fat16" in x["settings"]][:1]]


# ---- switching it on

def machine(chain, serial, tasks, *more):
    a = ["qemu-system-aarch64", "-M", "virt,gic-version=3", "-cpu", PROFILE["cpu"], "-smp", "2", "-m", "256", "-nographic", "-nodefaults", "-no-reboot", "-serial", serial,
         "-kernel", str(KERNEL), "-initrd", str(INITRD), "-append", f"console=ttyAMA0 rdinit=/init loglevel=4 panic=-1 tasks={tasks}"]
    for c in chain:
        a += ["-blockdev", json.dumps(c)]
    return [*a, "-device", f"virtio-blk-device,drive={chain[-1]['node-name']},werror=report,rerror=report", *more]


def switch_on(image, tasks, log=None, fault=None, seconds=120):
    """One switch-on, from start to end. Returns what the virtual camera said on its console."""
    chain = [{"driver": "file", "node-name": "file", "filename": str(image)}]
    if fault:
        chain.append({"driver": "blkdebug", "node-name": "faults", "image": "file", "inject-error": [fault]})
    if log:
        Path(log).write_bytes(b"")
        last = chain[-1]["node-name"]
        chain += [{"driver": "file", "node-name": "log", "filename": str(log)},
                  {"driver": "blklogwrites", "node-name": "notes", "file": last, "log": "log", "log-sector-size": S}]
    try:
        r = subprocess.run(machine(chain, "stdio", ",".join(tasks)), capture_output=True, stdin=subprocess.DEVNULL, timeout=seconds)
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode("latin1").replace("\r", "") + "\n@@NEVER ENDED"
    return (r.stdout + r.stderr).decode("latin1").replace("\r", "")


class Machine:
    """A virtual camera that can be talked to, and whose memory can be saved."""

    def __init__(self, image, name, memory=None):
        q, c = TMP / f"{name}.qmp", TMP / f"{name}.con"
        for f in (q, c):
            f.unlink(missing_ok=True)
        more = ["-qmp", f"unix:{q},server,nowait"] + (["-incoming", f"exec:cat {shlex.quote(str(memory))}"] if memory else [])
        self.p = subprocess.Popen(machine([{"driver": "file", "node-name": "d", "filename": str(image)}], f"unix:{c},server", "image", *more),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.con, self.qmp, self.b = self.join(c), self.join(q), b""
        self.f = self.qmp.makefile("rwb")
        self.f.readline()
        self.ask("qmp_capabilities")

    def join(self, f):
        s, end = socket.socket(socket.AF_UNIX), time.time() + 20
        while True:
            try:
                s.connect(str(f))
                s.settimeout(90)
                return s
            except OSError:
                if time.time() > end:
                    raise
                time.sleep(0.05)

    def ask(self, what, **a):
        self.f.write(json.dumps({"execute": what, "arguments": a}).encode() + b"\n")
        self.f.flush()
        while True:
            r = json.loads(self.f.readline())
            if "return" in r:
                return r["return"]
            if "error" in r:
                raise SystemExit(r)

    def until(self, mark):
        while mark.encode() not in self.b:
            x = self.con.recv(65536)
            if not x:
                raise SystemExit("it switched off: " + self.b.decode("latin1"))
            self.b += x
        i = self.b.index(mark.encode()) + len(mark)
        r, self.b = self.b[:i], self.b[i:]
        return r.decode("latin1").replace("\r", "")

    def do(self, *tasks):
        self.con.sendall((" ".join(tasks) + "\n").encode())
        return self.until("@@DONE")

    def save(self, f):
        self.ask("stop")
        self.ask("migrate", uri=f"exec:cat > {shlex.quote(str(f))}")
        while (e := self.ask("query-migrate")["status"]) not in ("completed", "failed"):
            time.sleep(0.05)
        if e != "completed":
            raise SystemExit("the memory image could not be saved")

    def wake(self):
        while self.ask("query-status")["status"] == "inmigrate":
            time.sleep(0.05)
        self.ask("cont")
        self.until("@@AWAKE")

    def cut(self):
        self.p.kill()
        self.p.wait()


def sleeping_camera(x, tag):
    """(disk, memory image) of a factory camera that has gone to sleep."""
    img, mem = TMP / f"{tag}_{x['name']}.img", TMP / f"{tag}_{x['name']}.mem"
    shutil.copy(factory_disk(x), img)
    m = Machine(img, tag)
    m.until("suspend debug: Waiting")                             # asleep, with the disks already read-only
    m.save(mem)
    m.cut()
    return img, mem


# ---- reading the disks from outside, without the camera's kernel

def fat_head(b):
    """bytes per sector, sectors per cluster, reserved sectors, tables, root entries, sectors per table, clusters"""
    bps, spc, res, nf, nroot, total, _, spf = struct.unpack_from("<HBHBHHBH", b, 11)
    total = total or struct.unpack_from("<I", b, 32)[0]
    return bps, spc, res, nf, nroot, spf, (total - res - nf * spf - nroot * 32 // bps) // spc


def fat_next(table, clusters):
    """The FAT rule: fewer than 4085 clusters is FAT12."""
    if clusters < 4085:
        return lambda c: struct.unpack_from("<H", table, c + c // 2)[0] >> (c & 1) * 4 & 0xFFF
    return lambda c: struct.unpack_from("<H", table, c * 2)[0]


def short_sum(name):
    """What ties a long name to its short one. A long name left behind by a power cut belongs to nobody."""
    n = 0
    for c in name:
        n = ((n & 1) << 7) + (n >> 1) + c & 0xFF
    return n


def read_fat(b):
    """({name in lower case: contents} of the main folder, free clusters, clusters in use that belong to nothing in the main folder)"""
    bps, spc, res, nf, nroot, spf, n = fat_head(b)
    root = (res + nf * spf) * bps
    data, follow = root + nroot * 32, fat_next(b[res * bps:(res + spf) * bps], n)
    out, long, tie, used = {}, "", None, set()
    for o in range(root, data, 32):
        e = b[o:o + 32]
        if e[0] in (0, 0xE5):                                     # free. A cut can leave a free entry before one in use, and the camera's kernel goes on reading
            long = ""
            continue
        if e[11] == 0x0F:
            if e[0] & 0x40 or e[13] != tie:                       # the first piece of another name
                long, tie = "", e[13]
            long = (e[1:11] + e[14:26] + e[28:32]).decode("utf-16le", "replace").split("\0")[0] + long
            continue
        base, ext = e[:8].decode("latin1").rstrip(), e[8:11].decode("latin1").rstrip()
        name, long = (long if long and tie == short_sum(e[:11]) else base + ("." + ext if ext else "")).lower(), ""              # FAT does not tell upper from lower case
        if e[11] & 8:
            continue
        c, size, d, seen = struct.unpack_from("<H", e, 26)[0], struct.unpack_from("<I", e, 28)[0], [], set()
        while 2 <= c < n + 2 and c not in seen:
            seen.add(c)
            d.append(b[data + (c - 2) * spc * bps:data + (c - 1) * spc * bps])
            c = follow(c)
        used |= seen
        if not e[11] & 0x10:
            d = b"".join(d)
            while "/" + name in out:                              # the camera would only see the first
                name += " (again)"
            out["/" + name] = d[:size] if len(d) >= size else d + b"?MISSING?"
    return out, sum(follow(c) == 0 for c in range(2, n + 2)), [c for c in range(2, n + 2) if follow(c) and c not in used]


def which_script(b):
    """factory, patched, mixed (some sectors of each: `recover` tells whether the camera still starts), or broken"""
    if b in (STOCK, PATCHED):
        return "factory" if b == STOCK else "patched"
    if len(b) != len(STOCK):
        return f"broken: {len(b)} bytes"
    kinds = {"f" if b[i:i + S] == STOCK[i:i + S] else "p" if b[i:i + S] == PATCHED[i:i + S] else "?" for i in range(0, len(b), S)}
    return "broken: unknown contents" if "?" in kinds else "mixed"


def outside_check(program, b):
    f = TMP / f"j{os.getpid()}_{next(NUMBER)}.img"
    f.write_bytes(b)
    r = subprocess.run([*program, str(f)], capture_output=True, stdin=subprocess.DEVNULL)
    f.unlink()
    return r.returncode, r.stdout.decode("latin1")


def judge_system(b):
    rc = outside_check(["e2fsck", "-f", "-n"], b)[0]
    try:
        a = {k: v for k, v in Disk(b).files().items() if not k.startswith("/lost+found")}
        script = which_script(a.pop(SCRIPT_IN, b""))
        others = a == {k: v for k, v in system_files().items() if k != SCRIPT_IN}
    except Exception as e:                                        # noqa: BLE001 - any broken disk
        script, others = f"broken: unreadable disk ({type(e).__name__})", False
    return {"check": rc, "script": script, "others": others}


def judge_settings(b):
    a, free, lost = read_fat(b)
    name = a.get("/type.txt", b"").decode("latin1")
    if name not in {x["name"] for x in PROFILE["disks"]}:
        return {"says": [], "others": False, "program": "broken: the disk lost its files", "extra": [], "free": free, "lost": lost, "names": sorted(a)}
    factory, p = settings_files(name), a.get(PROGRAM_IN)
    says = [q for q in outside_check(["fsck.vfat", "-n"], b)[1].splitlines() if q.strip() and not re.match(
        r"fsck\.fat |Label '' stored|  Auto-removing label|Leaving filesystem|/\S+vcam-|.*Dirty bit is set| Automatically removing dirty", q)]
    return {"says": says, "others": all(a.get(k) == v for k, v in factory.items()), "free": free, "lost": lost, "names": sorted(a),
            "program": "absent" if p is None else "whole" if p == PROGRAM else "previous" if p == PREVIOUS else "empty" if not p else f"broken: {len(p)} bytes",
            "extra": sorted(k for k in a if k not in factory and k != PROGRAM_IN)}


def zone(base, change, z):
    b = bytearray(base[z[0] * S:(z[0] + z[1]) * S])
    for s, d in change.items():
        if z[0] <= s < z[0] + z[1]:
            b[(s - z[0]) * S:(s - z[0] + 1) * S] = d
    return bytes(b)


def judge(img):
    b = Path(img).read_bytes()
    return judge_system(zone(b, {}, SYSTEM)), judge_settings(zone(b, {}, SETTINGS))


def brief(u, s):
    return {"system": u, "settings": {k: s[k] for k in ("program", "others", "extra", "free")}}


def spoiled(u, s):
    """No cut or fault may leave the disks like this: errors, other files changed, a script that cannot be read, or one that would start half a program."""
    return bool(u["check"] or not u["others"] or not s["others"] or u["script"].startswith("broken") or (u["script"] == "patched" and s["program"].startswith("broken")))


def as_it_should(what, u, s):
    """The disk after an install or an uninstall that says it is done."""
    if u["check"] or not u["others"] or not s["others"]:
        return False
    if what == "install":
        return (u["script"], s["program"]) == ("patched", "whole") and all(any(fnmatch(x, k.lower()) for k in JOB.get("keeps", [])) for x in s["extra"])
    return (u["script"], s["program"], s["extra"]) == ("factory", "absent", [])


def agree(text, s):
    """Does the camera's kernel see the same files as the reader of this program? If not, one of the two is wrong, and no result is worth anything."""
    m = re.findall(r"@@LOOK\n(.*?)@@FILES\n(.*?)@@END", text, re.S)
    if not m:
        return False
    seen = {"/" + n.lower() for n in m[-1][1].splitlines()}
    # Between that look and this reading, a program of yours that was just installed may have started and written its own files (`keeps`)
    late = seen ^ {n.replace(" (again)", "") for n in s["names"]}
    return (not late or s["program"] == "whole" and all(any(fnmatch(x, k.lower()) for k in JOB.get("keeps", [])) for x in late)) and (hashlib.sha256(PROGRAM).hexdigest() in m[-1][0]) == (s["program"] == "whole")


def starts(text):
    """(times the camera's service was started, programs of ours running)"""
    m = re.search(r"service=(\d+) programs=(\d+)", text)
    return (int(m[1]), int(m[2])) if m else None


# ---- the list of writes, and the cuts

def read_log(f):
    b = Path(f).read_bytes()
    magic, _, n, size = struct.unpack_from("<QQQI", b, 0)
    if magic != 0x6A736677736872 or size != S:
        raise SystemExit("not a list of writes")
    o, out = S, []
    for _ in range(n):
        sector, many, marks, _ = struct.unpack_from("<QQQQ", b, o)
        o += S
        data = b"" if marks & 4 else b[o:o + many * S]
        o += len(data)
        out.append((sector, many, marks, data))
    return out


def sectors_of(s, d):
    return {s + i: d[i * S:(i + 1) * S] for i in range(len(d) // S)}


def states(log, chance, per_batch=150):
    """Every way the disk can be left if the power goes. A state is {sector: contents}, with the kind of cut it comes from.
    What was written before a flush is on the disk. Of what came after, any part may have arrived, in any order."""
    firm, batch = {}, []
    yield "before", {}

    def cuts_here():
        pieces = [q for s, _, _, d in batch for q in sectors_of(s, d).items()]
        sofar = dict(firm)
        for s, _, _, d in batch:                                  # in order, the last one half done
            n = len(d) // S
            for j in (range(1, n) if n <= 16 else sorted({1, n // 2, n - 1, *chance.sample(range(1, n), 4)})):
                yield "half done", {**sofar, **sectors_of(s, d[:j * S])}
            sofar.update(sectors_of(s, d))
            yield "in order", dict(sofar)
        m = len(pieces)
        if m > 1:                                                 # out of order
            if m <= 10:
                groups = [c for k in range(1, m) for c in combinations(range(m), k)]
            else:
                groups = [(i,) for i in range(m)] + [tuple(x for x in range(m) if x != i) for i in range(m)]
                groups = chance.sample(groups, min(len(groups), per_batch)) + [tuple(sorted(chance.sample(range(m), chance.randint(1, m - 1)))) for _ in range(per_batch)]
            for g in groups:
                yield "out of order", {**firm, **dict(pieces[i] for i in g)}
    for e in log:
        if e[3]:
            batch.append(e)
        if e[2] & 3:                                              # a flush, or a write that does not return until it is on the disk
            yield from cuts_here()
            for s, _, _, d in batch:
                firm.update(sectors_of(s, d))
            batch = []
    yield from cuts_here()


def judge_state(a):
    z, e = a
    return (judge_system if z == SYSTEM else judge_settings)(zone(BEFORE, e, z))


def in_parallel(f, things):
    with ThreadPoolExecutor(MACHINES) as ex:
        return list(ex.map(f, things))


# ---- the tests

def run():
    img = TMP / "run.img"
    shutil.copy(factory_disk(PROFILE["disks"][0]), img)
    for what in ("install", "uninstall"):
        t = switch_on(img, ["look", helper(what), "look", "service"], log=TMP / "run.log")
        print(t)
        w = read_log(TMP / "run.log")
        many = {n: sum(bool(d) and z[0] <= s < z[0] + z[1] for s, _, _, d in w) for n, z in (("system", SYSTEM), ("settings", SETTINGS))}
        print(f"{what}: {many['system']} writes on the system disk, {many['settings']} on the settings disk, {sum(m & 1 for _, _, m, _ in w)} flushes")
        u, s = judge(img)
        t2 = switch_on(img, ["look"])
        if not done(what, t) or not as_it_should(what, u, s) or not agree(t2, s) or starts(t) != (1, int(what == "install")):
            bad(what, brief(u, s), f"starts {starts(t)}")


def cuts():
    global BEFORE
    chance, sample, table, total = random.Random(20261219), {}, {}, 0
    for x in PROFILE["disks"]:
        step = TMP / f"c_{x['name']}.img"
        shutil.copy(factory_disk(x), step)
        for what in ("install", "update", "uninstall"):
            order = "install" if what == "update" else what
            if what == "update":                                  # the program that was already there is another one
                b = bytearray(step.read_bytes())
                if b.count(PROGRAM[-150:]) != 1:
                    raise SystemExit("the last 150 bytes of the program must be on the disk only once")
                b[b.index(PROGRAM[-150:]) + 50] ^= 1
                step.write_bytes(b)
            before = BEFORE = step.read_bytes()
            t = switch_on(step, [helper(order)], log=TMP / "c.log")
            if not done(order, t):
                bad(x["name"], what, "did not finish without any cut:", t[-600:])
                break
            log, final = read_log(TMP / "c.log"), {}
            for s, _, _, d in log:
                final.update(sectors_of(s, d))
            after = step.read_bytes()
            if any(after[s * S:(s + 1) * S] != d for s, d in final.items()):
                raise SystemExit("the list of writes does not give the final disk")
            seen, together = {"system": {}, "settings": {}}, {}
            for kind, e in states(log, chance):
                key = []
                for n, z in (("system", SYSTEM), ("settings", SETTINGS)):
                    part = {s: d for s, d in e.items() if z[0] <= s < z[0] + z[1] and before[s * S:(s + 1) * S] != d}
                    h = hashlib.sha1(b"".join(struct.pack("<Q", s) + part[s] for s in sorted(part))).digest()
                    seen[n].setdefault(h, part)
                    key.append(h)
                together.setdefault(tuple(key), (kind, e))
            with ProcessPoolExecutor(PROCESSES, mp_context=multiprocessing.get_context("fork")) as ex:
                ju, js = (dict(zip(seen[n], ex.map(judge_state, [(z, e) for e in seen[n].values()]))) for n, z in (("system", SYSTEM), ("settings", SETTINGS)))
            sha, wrong = hashlib.sha256(before).hexdigest()[:16], 0
            for (u, s), (kind, e) in together.items():
                u, s = ju[u], js[s]
                m = sample.setdefault((what, u["script"], s["program"], bool(s["extra"]), x["settings"]), [])
                if len(m) < 2:
                    m.append(({n: d for n, d in e.items() if before[n * S:(n + 1) * S] != d}, sha))
                    (OUT / f"before_{sha}.img").write_bytes(before)
                k = (what, u["script"], s["program"])
                table[k] = table.get(k, 0) + 1
                if spoiled(u, s):
                    wrong += 1
                    bad(x["name"], what, kind, brief(u, s))
            total += len(together)
            print(f"{x['name']}, {what}: {len(log)} writes and flushes, {len(together)} ways to be left, {wrong} bad", flush=True)
    print("--- start-up script and program after a cut")
    for (what, script, program), n in sorted(table.items(), key=lambda k: (k[0][0], -k[1])):
        print(f"  {n:6} {what}: script {script}, program {program}")
    (OUT / "sample.pickle").write_bytes(pickle.dumps(sample))
    print(f"{total} ways to be left, {len(BAD)} bad")


def cut_disks():
    """(kind, {sector: contents}, the disk before) of a sample of every kind of state that `cuts` found."""
    if not (OUT / "sample.pickle").exists():
        raise SystemExit("run `cuts` first")
    return [(k, e, OUT / f"before_{sha}.img") for k, v in pickle.loads((OUT / "sample.pickle").read_bytes()).items() for e, sha in v]


def write_cut(e, before):
    img, b = TMP / f"r{next(NUMBER)}.img", bytearray(before.read_bytes())
    for s, d in e.items():
        b[s * S:(s + 1) * S] = d
    img.write_bytes(b)
    return img


def recover():
    """After every kind of cut: does the camera's service start? Does uninstall put everything back? Does install finish?"""
    disks = cut_disks()
    cases = [(*c, what) for c in disks for what in ("uninstall", "install")]

    def one(c):
        kind, e, before, what = c
        _, script, program, _, _ = kind
        img = write_cut(e, before)
        t = first = switch_on(img, ["service", helper(what), "look"])
        tries = 1
        while not done(what, t) and tries < 5:                    # does it help to take the battery out and repeat it?
            t, tries = switch_on(img, [helper(what), "look"]), tries + 1
        u, s = judge(img)
        img.unlink()
        if not agree(t, s):
            bad(kind, what, "this program and the camera's kernel do not see the same files", s["names"], t[-700:])
        ended, expected = done(what, t), (1, int(script == "patched" and program in (("whole",) if JOB["program"].get("script_checks_it") else ("whole", "previous"))))
        good = ended and as_it_should(what, u, s)
        if what == "install" and script == "mixed" and not ended:            # it may refuse a script that is neither: uninstall comes first
            good = JOB.get("refuses_mixed", "@@") in t and u["script"] == "mixed" and not u["check"] and u["others"] and s["others"]
        if not good or starts(first) != expected:
            bad(kind, what, "finished" if ended else "did not finish", f"starts {starts(first)}, expected {expected}", brief(u, s), "" if ended else t[-500:])
        return what, (f"at try {tries}" if ended else "refuses, as it should" if good else "never")
    result = in_parallel(one, cases)
    print(f"{len(cases)} switch-ons of {len(disks)} cut disks")
    for k in sorted(set(result)):
        print(f"  {k[0]}, {k[1]}: {result.count(k)}")


def faults():
    step, cases = TMP / "f_base.img", []
    shutil.copy(factory_disk(PROFILE["disks"][0]), step)
    for what in ("install", "uninstall"):
        start = TMP / f"f_{what}.img"
        shutil.copy(step, start)
        if not done(what, switch_on(step, [helper(what)], log=TMP / "f.log")):
            return bad(what, "did not finish without any fault")
        sectors = sorted({s for s, _, _, d in read_log(TMP / "f.log") if d} | {SYSTEM[0] + 2})
        cases += [(what, start, "write", s, once) for s in sectors for once in (True, False)]
        cases += [(what, start, "read", s, once) for s in sectors if s >= SYSTEM[0] for once in (True, False)]
    print(f"{len(cases)} cases", flush=True)

    def one(c):
        what, start, kind, s, once = c
        img = TMP / f"f{next(NUMBER)}.img"
        shutil.copy(start, img)
        t = switch_on(img, [helper(what)], fault={"event": "none", "iotype": kind, "errno": 5, "sector": s, "once": once, "immediately": False}, seconds=180)
        u, st = judge(img)
        t2 = switch_on(img, [helper("uninstall")])                # with a healthy chip again
        u2, st2 = judge(img)
        img.unlink()
        ended, alarm = done(what, t), any(x in t for x in JOB.get("alarms", []))
        back = done("uninstall", t2) and as_it_should("uninstall", u2, st2)
        known = u["script"] in ("factory", "patched")
        if (ended and not as_it_should(what, u, st)) or (not known and not alarm) or not back or (spoiled(u, st) and not alarm) or not u["others"] or not st["others"] or "@@NEVER ENDED" in t:
            bad(what, kind, f"sector {s}", "once" if once else "always", "says DONE" if ended else "stops", brief(u, st), "" if back else "uninstall does not put it back: " + t2[-400:], t[-400:])
        place = "system" if s >= SYSTEM[0] else "settings" if s >= SETTINGS[0] else "outside"
        return what, kind, place, "once" if once else "always", "done" if ended else "warns of danger" if alarm else "stops", u["script"], st["program"]
    result = in_parallel(one, cases)
    for k in sorted(set(result)):
        print(f"  {result.count(k):4} {', '.join(k[:4])}: {k[4]}; script {k[5]}, program {k[6]}")


def filled(b, left):
    """The same FAT disk with free clusters taken by a new file, until only `left` are free."""
    b = bytearray(b)
    bps, spc, res, nf, nroot, spf, n = fat_head(b)
    t = bytearray(b[res * bps:(res + spf) * bps])
    fat12, follow = n < 4085, fat_next(bytes(t), n)
    free = [c for c in range(2, n + 2) if not follow(c)]
    use = free[:len(free) - left]
    for c, v in zip(use, use[1:] + [0xFFF if fat12 else 0xFFFF]):
        if fat12:
            old = struct.unpack_from("<H", t, c + c // 2)[0]
            struct.pack_into("<H", t, c + c // 2, (old & 0xF | v << 4) if c & 1 else (old & 0xF000 | v))
        else:
            struct.pack_into("<H", t, c * 2, v)
    for k in range(nf):
        b[(res + k * spf) * bps:(res + (k + 1) * spf) * bps] = t
    root = (res + nf * spf) * bps
    o = next(o for o in range(root, root + nroot * 32, 32) if b[o] == 0)
    b[o:o + 32] = b"FULL    BIN\x20" + bytes(14) + struct.pack("<HI", use[0], len(use) * spc * bps)
    if read_fat(bytes(b))[1] != left:
        raise SystemExit("the disk could not be filled")
    return bytes(b)


def full():
    """With little room, an install either finishes well or leaves the camera as it was. With `min_free` in the job, it must refuse below that."""
    limit, cases = JOB.get("min_free", 0), []
    for x in some_disks():
        base = factory_disk(x).read_bytes()
        size = fat_head(zone(base, {}, SETTINGS))
        size = size[0] * size[1]
        need, edge = -(-len(PROGRAM) // size), limit // size
        cases += [(x, base, size, n) for n in sorted({0, 1, need - 1, need, need + 1, 2 * need, *((edge - 1, edge) if edge else ())}) if n >= 0]

    def one(c):
        x, base, size, left = c
        img = TMP / f"full_{x['name']}_{left}.img"
        img.write_bytes(base[:SETTINGS[0] * S] + filled(zone(base, {}, SETTINGS), left) + base[(SETTINGS[0] + SETTINGS[1]) * S:])
        t = switch_on(img, [helper("install"), "service"])
        u, s = judge(img)
        img.unlink()
        s["extra"], ended = [n for n in s["extra"] if n != "/full.bin"], done("install", t)
        if not as_it_should("install" if ended else "uninstall", u, s) or starts(t) != (1, int(ended)) or (limit and (left * size < limit) == ended):
            bad(x["name"], f"{left * size} bytes free", "says DONE" if ended else "stops", brief(u, s), f"starts {starts(t)}", t[-500:])
        after = f"installs, and {s['free'] * size} are left" if ended else "stops"
        return f"{x['name']}, {left * size} bytes free: {after}"
    print("\n".join(in_parallel(one, cases)))


def image():
    """The camera does not start from zero: it wakes up from an image of its memory, always the same one, with the system disk mounted and the script already read."""
    def sees(t):
        m = re.search(rf"([0-9a-f]{{64}})  {re.escape(JOB['script']['path'])}", t)
        return {hashlib.sha256(STOCK).hexdigest(): "factory", hashlib.sha256(PATCHED).hexdigest(): "patched"}.get(m[1] if m else "", "?")
    for x in some_disks()[::2]:
        img, mem = sleeping_camera(x, "i")
        print(f"== {x['name']}: image of the factory camera saved, {mem.stat().st_size >> 20} MB")

        def wake(title, tasks, after, expected=None, needs=None):
            m = Machine(img, "i", mem)
            m.wake()
            t = [m.do(*q.split()) for q in tasks]
            m.cut()
            u, s = judge(img)
            told = "".join(t)
            print(f"  {title}: sees {' -> '.join(sees(q) for q in t if '@@LOOK' in q)}; {f'starts {starts(told)}; ' if starts(told) else ''}on disk: script {u['script']}, program {s['program']}")
            if not as_it_should(after, u, s) or (needs and not done(needs, told)) or (expected and starts(told) not in expected):
                bad(x["name"], title, brief(u, s), told[-600:])
        wake("1. installs", ["look", helper("install"), "look"], "install", needs="install")
        wake("2. the power goes, it wakes from the same old image", ["look", "service"], "install", expected=((1, 0), (1, 1)))
        wake("3. the same, after it forgets what it had read", ["forget", "look", "service"], "install", expected=((1, 1),))
        wake("4. uninstalls, with the old script in memory", ["look", helper("uninstall"), "look"], "uninstall", needs="uninstall")
        wake("5. wakes after uninstalling", ["look", "service"], "uninstall", expected=((1, 0),))
        wake("6. installs again", [helper("install"), "look"], "install", needs="install")
        mem.unlink()


def sleep():
    """The power switch does not cut the power: the camera sleeps, with its disks read-only. A program that runs from the settings disk has to be alive
    afterwards, many times, and taking the battery out while it sleeps has to leave nothing to repair."""
    for x in some_disks():
        img, mem = sleeping_camera(x, "s")
        s0 = judge(img)[1]
        print(f"== {x['name']}: {s0['free']} clusters free")

        def life(title, after, *tasks, times=0, alive=None, needs=None):
            m = Machine(img, "s", mem)
            m.wake()
            t = "".join([m.do("forget")] + [m.do(*k.split()) for k in tasks])
            pid = re.search(r"@@RUNNING pid=(.*)", m.do("running"))[1].strip()
            for k in range(times):
                d = m.do("sleep", *(["forget"] if k % 2 else []), "running")
                now = re.search(r"@@RUNNING pid=(.*)", d)[1].strip()
                if "@@SLEPT rc=0 1" not in d or now != pid:
                    bad(x["name"], title, f"after sleeping {k + 1} times: running {now or 'nothing'}, before {pid or 'nothing'}", d[-300:])
                    break
            m.con.sendall(b"sleep_long\n")
            m.until("suspend debug: Waiting")
            m.cut()                                               # the battery out, while it sleeps
            u, s = judge(img)
            print(f"  {title}: {'program ' + pid + ' alive' if pid else 'nothing of ours running'}{f', the same after sleeping {times} times' if times else ''}; "
                  f"battery out while asleep: {s['free']} clusters free, script {u['script']}")
            if not as_it_should(after, u, s) or s["says"] or s["lost"] or (alive is not None and bool(pid) != alive) or (needs and not done(needs, t)):
                bad(x["name"], title, brief(u, s), s["says"], t[-400:])
            return s
        life("installs", "install", helper("install"), needs="install")
        life("uses the switch", "install", "service", times=30, alive=True)
        life("installs again, with the program running", "install", "service", helper("install"), times=3, needs="install")
        s = life("uninstalls, with the program running", "uninstall", "service", helper("uninstall"), times=3, alive=False, needs="uninstall")
        if s["free"] != s0["free"]:
            bad(x["name"], f"{s0['free']} clusters were free, and now {s['free']}")
        mem.unlink()


def readonly():
    """The helpers that only read: that they finish, and that not one sector is written."""
    if not JOB.get("read_only"):
        return print("SKIPPED: the job has no read_only helpers")
    for x in PROFILE["disks"]:
        img = TMP / f"ro_{x['name']}.img"
        for h in JOB["read_only"]:
            shutil.copy(factory_disk(x), img)
            t = switch_on(img, ["service", f"helper:{h['helper']}"])
            m = re.search(r"@@REPORT \S+ rc=(\d+) written=(\d+)", t)
            print(f"{x['name']}, {h['helper']}: {'finished' if h['done'] in t else 'DID NOT FINISH'}, {m[2] if m else '?'} sectors written")
            if h["done"] not in t or not m or m[2] != "0":
                bad(x["name"], h["helper"], t[-500:])


def repair():
    """Some cameras repair the settings disk by themselves: umount, repair program, mount, without looking at whether the umount worked. What does that
    program say about the disk, and what does it do to it?"""
    if "camera_programs" not in JOB:
        return print("SKIPPED: the job has no camera_programs (the repair program has to come from your own camera)")
    healthy = r"\S+: \d+ files, \d+/\d+ clusters\s*"

    def repairs(img, *first):
        t = switch_on(img, [*first, "repair", "running"])
        m = re.search(r"@@REPAIR umount=(\d+)\n(.*?)@@REPAIRED rc=(\d+)", t, re.S)
        if not m:
            return 1, "it did not run: " + t[-600:], ""
        return int(m[1]), re.sub(r"dosfsck 2.*\n", "", m[2]).strip(), re.search(r"@@RUNNING pid=(.*)", t)[1].strip()

    def on_healthy(x):
        img, line = TMP / f"v_{x['name']}.img", []
        shutil.copy(factory_disk(x), img)
        for title, first, then in (("factory", (), "install"), ("installed", (), None), ("with the program running", ("service",), "uninstall"), ("uninstalled", (), None)):
            in_use, says, pid = repairs(img, *first)
            line.append(f"{title}: {'nothing to repair' if re.fullmatch(healthy, says) else repr(says)}{' (disk in use)' if in_use else ''}")
            u, s = judge(img)
            if not re.fullmatch(healthy, says) or (first and not pid) or not as_it_should("uninstall" if title in ("factory", "uninstalled") else "install", u, s):
                bad(x["name"], title, says, f"program {pid or 'not running'}", brief(u, s))
            if then and not done(then, switch_on(img, [helper(then)])):
                bad(x["name"], then, "did not finish")
        return f"{x['name']}: " + "; ".join(line)
    print("\n".join(in_parallel(on_healthy, PROFILE["disks"])), flush=True)

    def on_cut(c):
        k, e, before = c
        img = write_cut(e, before)
        says, tries, t = repairs(img)[1], 0, ""
        s = judge(img)[1]
        while not done("uninstall", t) and tries < 5:
            t, tries = switch_on(img, [helper("uninstall")]), tries + 1
        u2, s2 = judge(img)
        img.unlink()
        if not s["others"] or s["program"].startswith("broken") or not done("uninstall", t) or not as_it_should("uninstall", u2, s2):
            bad(k, says, f"program after the repair: {s['program']}", brief(u2, s2))
        return not re.fullmatch(healthy, says), tries
    r = in_parallel(on_cut, cut_disks())
    print(f"{len(r)} cut disks, {sum(a for a, _ in r)} with something to repair; afterwards, uninstall needs {max(b for _, b in r)} tries at most")


def everything():
    table = []
    for f in ORDER:
        print(f"\n######## {f.__name__}", flush=True)
        BAD.clear()
        t = time.time()
        f()
        table.append((f.__name__, len(BAD), time.time() - t))
    print("\n" + "\n".join(f"{n:9} {'ok' if not b else f'{b} BAD':9} {s:5.0f} s" for n, b, s in table))
    BAD[:] = [x for x in table if x[1]]


ORDER = (prepare, run, cuts, recover, faults, full, image, sleep, readonly, repair)
TESTS = {**{f.__name__: f for f in ORDER}, "all": everything}

if __name__ == "__main__":
    cores = os.cpu_count() or 4
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("job")
    p.add_argument("test", choices=TESTS)
    p.add_argument("--full-size", action="store_true", help="a system disk as big as the camera's (only for `run`)")
    p.add_argument("--machines", type=int, default=max(2, cores // 2), help="virtual cameras at once")
    p.add_argument("--processes", type=int, default=cores, help="processes that judge the disks")
    o = p.parse_args()
    if o.full_size and o.test != "run":
        p.error("--full-size is only for `run`")
    load(o.job, o)
    TMP.mkdir(parents=True, exist_ok=True)
    try:
        TESTS[o.test]()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"RESULT: {'ok' if not BAD else f'{len(BAD)} BAD'}")
    sys.exit(bool(BAD))
