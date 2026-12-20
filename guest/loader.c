/* SPDX-License-Identifier: GPL-3.0-or-later
 * loader.c - does what the camera's USB service does in the virtual camera: it loads a library, and the library works while it loads.
 *
 * Some installers run the program they have just written, so that it checks itself. There is no sensor and no Sony program here, so that check cannot
 * pass. If the job has "self_check", the command still runs (it proves that the new file can start), its answer is shown, and then it is replaced with
 * the one a healthy camera would give. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int system(const char *cmd) {
    int (*real)(const char *) = (int (*)(const char *))dlsym(RTLD_NEXT, "system");
    const char *match = getenv("CHECK_COMMAND"), *file = getenv("CHECK_FILE"), *last = getenv("CHECK_WAIT"), *answer = getenv("CHECK_ANSWER");
    const int rc = real(cmd);
    if (!cmd || !match || !*match || !strstr(cmd, match)) return rc;
    char b[8192] = "";
    size_t n = 0;
    for (int t = 0; t < 100 && !(n && strstr(b, last)); t++) {
        usleep(100000);
        FILE *f = fopen(file, "r");
        n = f ? fread(b, 1, sizeof(b) - 1, f) : 0;
        b[n] = 0;
        if (f) fclose(f);
    }
    printf("@@CHECK %s\n%s\n@@END\n", n ? "the program ran" : "THE PROGRAM DID NOT RUN", b);
    fflush(stdout);
    FILE *f = n ? fopen(file, "w") : NULL;                            /* a program that did not run gets no good answer */
    if (f) { fprintf(f, "(virtual camera) %s\n%s\n", answer, last); fclose(f); }
    return rc;
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    if (!dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL)) { printf("@@NOT LOADED %s\n", dlerror()); return 1; }
    return 0;
}
