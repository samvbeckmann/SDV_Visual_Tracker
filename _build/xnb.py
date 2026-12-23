"""Read textures, sprite fonts and raw data from Stardew Valley's .xnb files (needs Pillow for images)."""
import struct


class _Bits:
    def __init__(self, data, pos):
        self.data, self.pos, self.buf, self.n = data, pos, 0, 0

    def need(self, n):
        while self.n < n:
            d, p = self.data, self.pos
            word = (d[p] | d[p + 1] << 8) if p + 1 < len(d) else 0
            self.buf = (self.buf << 16) | word
            self.pos += 2
            self.n += 16

    def read(self, n):
        if not n:
            return 0
        self.need(n)
        self.n -= n
        v = self.buf >> self.n
        self.buf &= (1 << self.n) - 1
        return v

    def symbol(self, table):
        lookup, width = table
        self.need(width)
        sym, length = lookup[self.buf >> (self.n - width)]
        self.n -= length
        self.buf &= (1 << self.n) - 1
        return sym


def _table(lengths):
    width = max(lengths) or 1
    lookup, code = [(0, 0)] * (1 << width), 0
    for length in range(1, width + 1):
        for sym, l in enumerate(lengths):
            if l == length:
                span = 1 << (width - length)
                lookup[code:code + span] = [(sym, length)] * span
                code += span
    return lookup, width


EXTRA = [0, 0, 0, 0] + [i // 2 - 1 for i in range(4, 36)] + [17] * 16
BASE = [0]
for _e in EXTRA:
    BASE.append(BASE[-1] + (1 << _e))
SLOTS = 32  # 64 KB window


def _read_lengths(bits, lengths, first, last):
    pre = _table([bits.read(4) for _ in range(20)])
    i = first
    while i < last:
        s = bits.symbol(pre)
        if s in (17, 18):
            run = bits.read(4) + 4 if s == 17 else bits.read(5) + 20
            lengths[i:i + run] = [0] * run
            i += run
        elif s == 19:
            run = bits.read(1) + 4
            v = (lengths[i] - bits.symbol(pre)) % 17
            lengths[i:i + run] = [v] * run
            i += run
        else:
            lengths[i] = (lengths[i] - s) % 17
            i += 1


def _lzx(data, pos, size):
    out = bytearray()
    r0 = r1 = r2 = 1
    main_len, len_len = [0] * (256 + 8 * SLOTS + 64), [0] * (249 + 64)
    header, kind, left = False, 0, 0
    main = lens = aligned = None
    while len(out) < size:
        if data[pos] == 0xFF:
            frame, block = struct.unpack(">HH", data[pos + 1:pos + 5])
            pos += 5
        else:
            frame, block = 0x8000, struct.unpack(">H", data[pos:pos + 2])[0]
            pos += 2
        if not block or not frame:
            break
        bits = _Bits(data[pos:pos + block], 0)
        pos += block
        if not header:
            header = True
            if bits.read(1):
                bits.read(32)
        target = len(out) + frame
        while len(out) < target:
            if not left:
                kind, left = bits.read(3), bits.read(24)
                if kind == 2:
                    aligned = _table([bits.read(3) for _ in range(8)])
                if kind in (1, 2):
                    _read_lengths(bits, main_len, 0, 256)
                    _read_lengths(bits, main_len, 256, 256 + 8 * SLOTS)
                    main = _table(main_len[:256 + 8 * SLOTS])
                    _read_lengths(bits, len_len, 0, 249)
                    lens = _table(len_len[:249])
                else:
                    raise ValueError(f"LZX block type {kind} is not supported")
            stop = min(target, len(out) + left)
            start = len(out)
            while len(out) < stop:
                s = bits.symbol(main)
                if s < 256:
                    out.append(s)
                    continue
                s -= 256
                length = s & 7
                if length == 7:
                    length += bits.symbol(lens)
                length += 2
                slot = s >> 3
                if slot == 0:
                    off = r0
                elif slot == 1:
                    off, r0, r1 = r1, r1, r0
                elif slot == 2:
                    off, r0, r2 = r2, r2, r0
                else:
                    extra = EXTRA[slot]
                    if kind == 2 and extra >= 3:
                        off = BASE[slot] - 2 + (bits.read(extra - 3) << 3) + bits.symbol(aligned)
                    else:
                        off = BASE[slot] - 2 + bits.read(extra)
                    r0, r1, r2 = off, r0, r1
                p = len(out) - off
                if off >= length:
                    out += out[p:p + length]
                else:
                    chunk = out[p:]
                    out += (chunk * (length // off + 1))[:length]
            left -= len(out) - start
    return bytes(out)


def _varint(b, p):
    v = shift = 0
    while True:
        c = b[p]
        p += 1
        v |= (c & 127) << shift
        shift += 7
        if c < 128:
            return v, p


def load(path):
    """(names of the type readers, content bytes after the primary object's reader index)"""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:3] != b"XNB":
        raise ValueError(f"{path} is not an XNB file")
    if raw[5] & 0x80:
        body = _lzx(raw, 14, struct.unpack("<I", raw[10:14])[0])
    elif raw[5] & 0x40:
        raise ValueError("LZ4 compressed XNB files are not supported")
    else:
        body = raw[10:]
    count, p = _varint(body, 0)
    readers = []
    for _ in range(count):
        n, p = _varint(body, p)
        readers.append(body[p:p + n].decode())
        p += n + 4
    _, p = _varint(body, p)  # shared resources
    _, p = _varint(body, p)  # primary object's reader
    return readers, body[p:]


def _image(b, p):
    from PIL import Image
    fmt, w, h, _, size = struct.unpack("<iIIII", b[p:p + 20])
    p += 20
    if fmt == 0:
        im = Image.frombytes("RGBA", (w, h), b[p:p + size])
    elif fmt == 5:  # DXT3, used by fonts
        im = Image.frombytes("RGBA", (w, h), b[p:p + size], "bcn", 2)
    else:
        raise ValueError(f"surface format {fmt} is not supported")
    return im, p + size


def texture(path):
    from PIL import Image
    im = _image(load(path)[1], 0)[0]
    # the game stores premultiplied alpha
    return Image.frombytes("RGBa", im.size, im.tobytes()).convert("RGBA")


def font(path):
    """dict: image, glyphs {char: (box, crop, (left, width, right))}, line, spacing"""
    b = load(path)[1]
    _, p = _varint(b, 0)
    im, p = _image(b, p)

    def items(fmt, p):
        _, p = _varint(b, p)
        n = struct.unpack("<I", b[p:p + 4])[0]
        p += 4
        size = struct.calcsize(fmt)
        return [struct.unpack(fmt, b[p + i * size:p + (i + 1) * size]) for i in range(n)], p + n * size
    boxes, p = items("<4i", p)
    crops, p = items("<4i", p)
    _, p = _varint(b, p)
    n = struct.unpack("<I", b[p:p + 4])[0]
    p += 4
    chars = []
    for _ in range(n):
        size = 1 if b[p] < 128 else 2 if b[p] < 224 else 3
        chars.append(b[p:p + size].decode())
        p += size
    line, spacing = struct.unpack("<if", b[p:p + 8])
    kerning, p = items("<3f", p + 8)
    return dict(image=im, line=line, spacing=spacing, glyphs=dict(zip(chars, zip(boxes, crops, kerning))))
