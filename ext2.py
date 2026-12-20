# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads an ext2 disk image from outside, without the camera's kernel."""
import struct


class Disk:
    """Enough of ext2 to read every file back, written from the format's description and not from a library."""

    def __init__(self, image):
        self.b = image
        sb = image[1024:2048]
        if sb[56:58] != b"\x53\xef":
            raise ValueError("no superblock")
        self.bs, self.per, self.isz = 1024 << struct.unpack_from("<I", sb, 24)[0], struct.unpack_from("<I", sb, 40)[0], struct.unpack_from("<H", sb, 88)[0]
        self.first = struct.unpack_from("<I", sb, 20)[0]
        self.incompat = struct.unpack_from("<I", sb, 96)[0]
        if self.incompat & ~2:
            raise ValueError(f"features {self.incompat:#x}")

    def entry_at(self, ino):
        g, i = divmod(ino - 1, self.per)
        table = struct.unpack_from("<I", self.b, (self.first + 1) * self.bs + g * 32 + 8)[0]
        return table * self.bs + i * self.isz

    def blocks(self, ino):
        e = self.b[self.entry_at(ino):][:128]
        size, p = struct.unpack_from("<I", e, 4)[0], struct.unpack_from("<15I", e, 40)
        n = (size + self.bs - 1) // self.bs
        ind = lambda b: struct.unpack_from(f"<{self.bs // 4}I", self.b, b * self.bs)
        out = list(p[:12])
        if n > 12:
            out += ind(p[12])
        if n > 12 + self.bs // 4:
            for q in ind(p[13]):
                out += ind(q) if q else ()
        return size, out[:n]

    def read(self, ino):
        size, bl = self.blocks(ino)
        return b"".join(self.b[x * self.bs:(x + 1) * self.bs] if x else b"\0" * self.bs for x in bl)[:size]

    def tree(self, ino=2, path=""):
        d, o = self.read(ino), 0
        while o < len(d):
            i, rec, n, kind = struct.unpack_from("<IHBB", d, o)
            name = d[o + 8:o + 8 + n].decode()
            if i and name not in (".", ".."):
                yield f"{path}/{name}", i, kind
                if kind == 2:
                    yield from self.tree(i, f"{path}/{name}")
            o += rec

    def files(self):
        return {p: self.read(i) for p, i, k in self.tree() if k == 1}
