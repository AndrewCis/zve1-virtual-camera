/* SPDX-License-Identifier: GPL-3.0-or-later
 * The program that the example leaves on the settings disk. It does nothing: it only has to be alive. Without any library, so that it stays small. */
__attribute__((used)) static const char padding[40000] = "a real program takes more than one cluster";

void _start(void) {
    const long minute[2] = {60, 0};
    for (;;) {
        register long call __asm__("x8") = 101, a __asm__("x0") = (long)minute, b __asm__("x1") = 0;      /* nanosleep */
        __asm__ volatile("svc 0" : "+r"(a) : "r"(call), "r"(b) : "memory");
    }
}
