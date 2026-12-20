/* SPDX-License-Identifier: GPL-3.0-or-later
 * Two installers that do the same thing: leave a program on the settings disk and start it from the camera's start-up script.
 * The careful one survives a power cut at any point. The careless one (-DCARELESS) works every time that nothing goes wrong.
 * -DUNINSTALL builds the other way back. They are for the virtual camera: they only know the pretend script stock.sh. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/vfs.h>
#include <unistd.h>

#define SCRIPT "/usr/bin/startDemo.sh"
#define PROGRAM "/setting/demo"
#define REPORT "/tmp_wbshd/report.txt"
#define DATA(name, file) \
    __asm__(".section .rodata\n.global " #name "\n.global " #name "_end\n" #name ":\n.incbin \"" file "\"\n" #name "_end:\n.byte 0\n.previous"); \
    extern const char name[], name##_end[];
DATA(stock, "stock.sh")
DATA(patched, "patched.sh")
DATA(program, "program")
#define SIZE(name) ((size_t)(name##_end - name))
#define MOST (1 << 20)

static FILE *out;

__attribute__((unused)) static int same(const char *path, const char *bytes, size_t n) {
    static char b[MOST];
    const int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);                      /* from the disk, not from memory */
    const ssize_t got = read(fd, b, sizeof b);
    close(fd);
    return got == (ssize_t)n && !memcmp(b, bytes, n);
}

static int write_whole(const char *path, const char *bytes, size_t n, int flags) {
    const int fd = open(path, O_WRONLY | flags, 0755);
    if (fd < 0) return -1;
    const int ok = pwrite(fd, bytes, n, 0) == (ssize_t)n && fsync(fd) == 0;
    return close(fd) == 0 && ok ? 0 : -1;
}

static int system_disk(int writable) { return mount(NULL, "/usr", NULL, MS_REMOUNT | MS_SYNCHRONOUS | MS_NOATIME | MS_NODIRATIME | (writable ? 0 : MS_RDONLY), NULL); }

#ifdef CARELESS
/* Copies over the old file, as `cp` does: first it empties it, and then it fills it. */
static void change_script(const char *to, size_t n) {
    system_disk(1);
    write_whole(SCRIPT, to, n, O_TRUNC);
    system_disk(0);
}

static void install(void) {
    write_whole(PROGRAM, program, SIZE(program), O_CREAT | O_TRUNC);
    change_script(patched, SIZE(patched));
    fputs("INSTALL_DONE\n", out);
}

static void uninstall(void) {
    if (system("killall demo")) fputs("the program was not running\n", out);
    unlink(PROGRAM);
    change_script(stock, SIZE(stock));
    fputs("UNINSTALL_DONE\n", out);
}
#else
/* Same file, same length, and only one sector differs: after a cut, the script is the old one or the new one. */
static int change_script(const char *to, const char *from, size_t n) {
    int ok = 0;
    for (int t = 0; t < 3 && !ok; t++) {
        if (system_disk(1)) fprintf(out, "cannot write on /usr: %s\n", strerror(errno));
        else ok = write_whole(SCRIPT, to, n, 0) == 0;
        if (system_disk(0)) fprintf(out, "/usr stays writable: %s\n", strerror(errno));
        ok = ok && same(SCRIPT, to, n);
    }
    if (!ok && !same(SCRIPT, to, n) && !same(SCRIPT, from, n)) fputs("DANGER: the start-up script is neither the old one nor the new one\n", out);
    return ok;
}

/* The disk keeps the room of a file until nobody has it open: so first its name goes, and only then what it had inside. */
static int delete_file(const char *path) {
    const int fd = open(path, O_RDONLY), rc = unlink(path), gone = rc == 0 || errno == ENOENT;
    if (fd >= 0) { fsync(fd); close(fd); }
    return gone;
}

/* A cut in the middle of rename() can leave both names on the same contents. If only one went away, the room of the other would be given to the next
 * file. Both go while they are open. Their room is then freed twice, and the kernel makes the disk read-only until the next battery: a second try. */
static void both_names(void) {
    static char a[MOST], b[MOST];
    const int x = open(PROGRAM, O_RDONLY), y = open(PROGRAM ".tmp", O_RDONLY);
    const ssize_t n = x < 0 || y < 0 ? 0 : read(x, a, MOST);
    if (n > 0 && read(y, b, MOST) == n && !memcmp(a, b, n)) {
        unlink(PROGRAM);
        unlink(PROGRAM ".tmp");
        fsync(x); fsync(y);
        fputs("a change of names was left halfway: both are gone\n", out);
    }
    if (x >= 0) close(x);
    if (y >= 0) close(y);
}

/* A program that runs keeps its file. If the file were replaced first, and the battery came out before the program ended, its room would be lost. */
static void stop_running(void) {
    if (system("killall demo 2>/dev/null")) return;
    for (int t = 0; t < 50 && system("killall -0 demo 2>/dev/null") == 0; t++) usleep(100000);
    fputs("the copy that was running has stopped\n", out);
}

static void install(void) {
    struct statfs f;
    if (!same(SCRIPT, stock, SIZE(stock)) && !same(SCRIPT, patched, SIZE(patched))) { fputs("not a known version of the start-up script, nothing written\n", out); return; }
    if (statfs("/setting", &f) || (unsigned long long)f.f_bavail * f.f_bsize < 262144) { fputs("less than 256 KB free, nothing written\n", out); return; }
    stop_running();
    both_names();
    /* The program first, under another name. The script that starts it, last */
    if (!delete_file(PROGRAM ".tmp") || write_whole(PROGRAM ".tmp", program, SIZE(program), O_CREAT | O_EXCL) || !same(PROGRAM ".tmp", program, SIZE(program))) {
        delete_file(PROGRAM ".tmp");
        fputs("the program could not be written\n", out);
        return;
    }
    const int before = open(PROGRAM, O_RDONLY), renamed = rename(PROGRAM ".tmp", PROGRAM);     /* the one that was there keeps its room until the new name is down */
    if (before >= 0) { fsync(before); close(before); }
    if (renamed || !same(PROGRAM, program, SIZE(program))) { fputs("the program could not take its place\n", out); return; }
    sync();
    if (change_script(patched, stock, SIZE(stock))) fputs("INSTALL_DONE\n", out);
}

static void uninstall(void) {
    /* The other way round: the script stops starting the program, and only then the program goes away */
    if (!change_script(stock, patched, SIZE(stock))) return;
    stop_running();
    both_names();
    if (!delete_file(PROGRAM ".tmp") || !delete_file(PROGRAM)) { fputs("the program could not be deleted\n", out); return; }
    sync();
    if (access(PROGRAM, F_OK)) fputs("UNINSTALL_DONE\n", out);
}
#endif

__attribute__((constructor)) static void go(void) {
    if (!(out = fopen(REPORT, "w"))) return;
    setvbuf(out, NULL, _IONBF, 0);
#ifdef UNINSTALL
    uninstall();
#else
    install();
#endif
    (void)install; (void)uninstall;
    fclose(out);
}
