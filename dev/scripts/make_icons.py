#!/usr/bin/env python3
"""生成 fnOS 应用图标（纯标准库 PNG 编码器，无需 Pillow）。

产物：
  fnpack/ICON.PNG                64x64
  fnpack/ICON_256.PNG            256x256
  fnpack/app/ui/images/icon_64.png
  fnpack/app/ui/images/icon_256.png
"""

from __future__ import annotations

import math
import os
import struct
import sys
import zlib

SS = 4  # 超采样倍数


class Canvas:
    def __init__(self, size: int) -> None:
        self.size = size
        self.buf = bytearray(size * size * 4)

    def blend(self, x: int, y: int, r: int, g: int, b: int, a: float) -> None:
        if x < 0 or y < 0 or x >= self.size or y >= self.size or a <= 0:
            return
        idx = (y * self.size + x) * 4
        alpha = min(1.0, a)
        dst_r, dst_g, dst_b, dst_a = self.buf[idx : idx + 4]
        sa = alpha + dst_a / 255.0 * (1 - alpha)
        if sa <= 0:
            return
        out_r = (r * alpha + dst_r * (dst_a / 255.0) * (1 - alpha)) / sa
        out_g = (g * alpha + dst_g * (dst_a / 255.0) * (1 - alpha)) / sa
        out_b = (b * alpha + dst_b * (dst_a / 255.0) * (1 - alpha)) / sa
        self.buf[idx] = int(max(0, min(255, out_r)))
        self.buf[idx + 1] = int(max(0, min(255, out_g)))
        self.buf[idx + 2] = int(max(0, min(255, out_b)))
        self.buf[idx + 3] = int(max(0, min(255, sa * 255)))

    def fill_rounded_rect(self, x0, y0, x1, y1, radius, color_fn) -> None:
        for y in range(int(y0), int(y1)):
            for x in range(int(x0), int(x1)):
                dx = 0
                dy = 0
                if x < x0 + radius:
                    dx = x0 + radius - x
                elif x > x1 - radius:
                    dx = x - (x1 - radius)
                if y < y0 + radius:
                    dy = y0 + radius - y
                elif y > y1 - radius:
                    dy = y - (y1 - radius)
                if dx * dx + dy * dy > radius * radius:
                    continue
                r, g, b, a = color_fn((x - x0) / max(1, (x1 - x0)), (y - y0) / max(1, (y1 - y0)))
                self.blend(x, y, r, g, b, a)

    def fill_circle_dot(self, cx, cy, color, alpha) -> None:
        x = int(round(cx))
        y = int(round(cy))
        if 0 <= x < self.size and 0 <= y < self.size:
            self.blend(x, y, color[0], color[1], color[2], alpha)

    def stroke_capsule(self, x0, y0, x1, y1, width, color) -> None:
        length = math.hypot(x1 - x0, y1 - y0)
        steps = max(2, int(length * 1.5))
        half = width / 2.0
        for i in range(steps + 1):
            t = i / steps
            px = x0 + (x1 - x0) * t
            py = y0 + (y1 - y0) * t
            for rr in range(int(-half), int(half) + 1):
                alpha = color[3] * (1.0 - 0.35 * abs(rr) / max(1, half))
                offset = rr / max(1e-6, math.hypot(x1 - x0, y1 - y0)) if length else 0
                self.fill_circle_dot(px + offset * (y1 - y0), py - offset * (x1 - x0), color, alpha)

    def radial_glow(self, cx, cy, radius, color, max_alpha=0.10) -> None:
        r2 = radius * radius
        for y in range(int(cy - radius), int(cy + radius) + 1):
            dy = y - cy
            for x in range(int(cx - radius), int(cx + radius) + 1):
                dx = x - cx
                d2 = dx * dx + dy * dy
                if d2 > r2:
                    continue
                t = 1.0 - math.sqrt(d2) / radius
                self.blend(x, y, color[0], color[1], color[2], max_alpha * t * t)

    def downsample(self, factor: int) -> "Canvas":
        size = self.size // factor
        out = Canvas(size)
        for y in range(size):
            for x in range(size):
                rs = gs = bs = as_ = 0.0
                for dy in range(factor):
                    row = ((y * factor + dy) * self.size + x * factor) * 4
                    for dx in range(factor):
                        idx = row + dx * 4
                        a = self.buf[idx + 3] / 255.0
                        rs += self.buf[idx] * a
                        gs += self.buf[idx + 1] * a
                        bs += self.buf[idx + 2] * a
                        as_ += a
                n = factor * factor
                if as_ > 0:
                    r = int(rs / as_)
                    g = int(gs / as_)
                    b = int(bs / as_)
                else:
                    r = g = b = 0
                idx = (y * size + x) * 4
                out.buf[idx : idx + 4] = bytes((r, g, b, int(as_ / n * 255)))
        return out

    def to_png(self) -> bytes:
        raw = bytearray()
        stride = self.size * 4
        for y in range(self.size):
            raw.append(0)
            raw.extend(self.buf[y * stride : (y + 1) * stride])
        compressed = zlib.compress(bytes(raw), 9)

        def chunk(kind: bytes, data: bytes) -> bytes:
            return (
                struct.pack(">I", len(data))
                + kind
                + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
            )

        header = struct.pack(">IIBBBBB", self.size, self.size, 8, 6, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


def lerp(a, b, t):
    return a + (b - a) * t


def build(size: int) -> Canvas:
    """在 256 设计稿上绘制：朱砂底 + 米白「日」字。"""
    S = size * SS / 256.0
    c = Canvas(size * SS)

    def bg(x, y):
        top = (206, 92, 55)
        bottom = (137, 45, 24)
        return (
            int(lerp(top[0], bottom[0], y)),
            int(lerp(top[1], bottom[1], y)),
            int(lerp(top[2], bottom[2], y)),
            1.0,
        )

    cream = (255, 246, 234, 1.0)

    c.fill_rounded_rect(6 * S, 6 * S, 250 * S, 250 * S, 54 * S, bg)
    c.radial_glow(76 * S, 54 * S, 150 * S, (255, 214, 170), 0.22)

    # 「日」：外框用奶油色圆角矩形，内部用背景色挖空，再画中间一横。
    c.fill_rounded_rect(56 * S, 38 * S, 200 * S, 218 * S, 26 * S, lambda x, y: cream)
    c.fill_rounded_rect(76 * S, 58 * S, 180 * S, 198 * S, 12 * S, bg)
    c.stroke_capsule(82 * S, 128 * S, 174 * S, 128 * S, 17 * S, cream)

    # 底部一道细线，像账本上的最后一行。
    c.stroke_capsule(92 * S, 236 * S, 164 * S, 236 * S, 5 * S, (255, 246, 234, 0.55))
    return c


def main() -> int:
    dev = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    repo = os.path.dirname(dev)
    targets = {
        256: [
            os.path.join(dev, "fnpack", "ICON_256.PNG"),
            os.path.join(dev, "fnpack", "app", "ui", "images", "icon_256.png"),
            os.path.join(repo, "dailycost", "ICON_256.PNG"),
        ],
        64: [
            os.path.join(dev, "fnpack", "ICON.PNG"),
            os.path.join(dev, "fnpack", "app", "ui", "images", "icon_64.png"),
            os.path.join(repo, "dailycost", "ICON.PNG"),
        ],
    }
    for size, paths in targets.items():
        canvas = build(size).downsample(SS)
        data = canvas.to_png()
        for path in paths:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
            print("wrote %s (%d bytes)" % (os.path.relpath(path, repo), len(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
