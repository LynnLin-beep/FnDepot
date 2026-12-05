#!/usr/bin/env python3
"""生成 fnOS 应用图标（纯标准库 PNG 编码器，无需 Pillow）。

产物：
  fnpack/ICON.PNG                64x64
  fnpack/ICON_256.PNG            256x256
  fnpack/app/ui/images/icon_64.png
  fnpack/app/ui/images/icon_256.png
  src/netmeter/static/icon_64.png（网页 favicon）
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
                # 圆角判断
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

    def fill_circle(self, cx, cy, radius, color) -> None:
        r2 = radius * radius
        for y in range(int(cy - radius), int(cy + radius) + 1):
            for x in range(int(cx - radius), int(cx + radius) + 1):
                if (x - cx) ** 2 + (y - cy) ** 2 <= r2:
                    self.blend(x, y, *color)

    def stroke_arc(self, cx, cy, radius, width, start_deg, end_deg, color_fn) -> None:
        half = width / 2.0
        steps = max(180, int(abs(end_deg - start_deg) / 1.2))
        for i in range(steps + 1):
            t = i / steps
            deg = math.radians(start_deg + (end_deg - start_deg) * t)
            px = cx + math.cos(deg) * radius
            py = cy + math.sin(deg) * radius
            color = color_fn(t)
            # 用 1px 点沿半径方向铺开，近似抗锯齿圆环
            for rr in range(int(-half), int(half) + 1):
                alpha = color[3] * (1.0 - 0.35 * abs(rr) / max(1, half))
                self.fill_circle_dot(px + math.cos(deg) * rr, py + math.sin(deg) * rr, color, alpha)

    def fill_circle_dot(self, cx, cy, color, alpha) -> None:
        x = int(round(cx))
        y = int(round(cy))
        if 0 <= x < self.size and 0 <= y < self.size:
            self.blend(x, y, color[0], color[1], color[2], alpha)

    def ring(self, cx, cy, r_in, r_out, color_fn, start_deg=0.0, end_deg=360.0) -> None:
        r2_out = r_out * r_out
        r2_in = r_in * r_in
        y0 = int(cy - r_out) - 1
        y1 = int(cy + r_out) + 2
        x0 = int(cx - r_out) - 1
        x1 = int(cx + r_out) + 2
        for y in range(y0, y1):
            dy = y - cy
            for x in range(x0, x1):
                dx = x - cx
                d2 = dx * dx + dy * dy
                if d2 > r2_out or d2 < r2_in:
                    continue
                deg = math.degrees(math.atan2(dy, dx)) % 360.0
                arc = end_deg - start_deg
                if arc >= 360:
                    t = (deg - start_deg) % 360.0 / 360.0
                else:
                    offset = (deg - start_deg) % 360.0
                    if offset > arc:
                        continue
                    t = offset / arc
                color = color_fn(t)
                self.blend(x, y, color[0], color[1], color[2], color[3])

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

    def stroke_capsule(self, x0, y0, x1, y1, width, color) -> None:
        length = math.hypot(x1 - x0, y1 - y0)
        steps = max(2, int(length * 1.5))
        half = width / 2.0
        for i in range(steps + 1):
            t = i / steps
            px = x0 + (x1 - x0) * t
            py = y0 + (y1 - y0) * t
            self.fill_circle(px, py, half, color)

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
    """在 size*SS 画布上绘制 256 设计稿，再降采样。"""
    S = size * SS / 256.0
    c = Canvas(size * SS)

    def bg(x, y):
        top = (15, 27, 48)
        bottom = (6, 11, 21)
        r = int(lerp(top[0], bottom[0], y))
        g = int(lerp(top[1], bottom[1], y))
        b = int(lerp(top[2], bottom[2], y))
        return r, g, b, 1.0

    c.fill_rounded_rect(6 * S, 6 * S, 250 * S, 250 * S, 54 * S, bg)

    # 内发光边框
    c.ring(128 * S, 128 * S, 114 * S, 117 * S, lambda t: (56, 189, 248, 0.28))

    # 背景光晕
    c.radial_glow(128 * S, 128 * S, 108 * S, (34, 211, 238), 0.16)

    # 环形仪表：底环 + 270° 渐变弧
    c.ring(128 * S, 128 * S, 74 * S, 92 * S, lambda t: (56, 189, 248, 0.14))
    c.ring(
        128 * S,
        128 * S,
        74 * S,
        92 * S,
        lambda t: (
            int(lerp(34, 99, t)),
            int(lerp(211, 102, t)),
            int(lerp(238, 241, t)),
            0.96,
        ),
        135,
        405,
    )

    # 中心脉冲波形（先画柔光再画实线）
    points = [(58, 136), (86, 136), (100, 96), (116, 178), (132, 110), (146, 136), (198, 136)]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        c.stroke_capsule(x0 * S, y0 * S, x1 * S, y1 * S, 16 * S, (34, 211, 238, 0.10))
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        c.stroke_capsule(x0 * S, y0 * S, x1 * S, y1 * S, 7.5 * S, (224, 247, 255, 0.98))

    # 上行箭头（琥珀色），位于右上
    c.stroke_capsule(196 * S, 92 * S, 196 * S, 52 * S, 8 * S, (251, 191, 36, 0.95))
    c.stroke_capsule(180 * S, 68 * S, 196 * S, 52 * S, 8 * S, (251, 191, 36, 0.95))
    c.stroke_capsule(212 * S, 68 * S, 196 * S, 52 * S, 8 * S, (251, 191, 36, 0.95))
    return c


def main() -> int:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    targets = {
        256: [
            os.path.join(root, "fnpack", "ICON_256.PNG"),
            os.path.join(root, "fnpack", "app", "ui", "images", "icon_256.png"),
        ],
        64: [
            os.path.join(root, "fnpack", "ICON.PNG"),
            os.path.join(root, "fnpack", "app", "ui", "images", "icon_64.png"),
            os.path.join(root, "src", "netmeter", "static", "icon_64.png"),
        ],
    }
    for size, paths in targets.items():
        canvas = build(size).downsample(SS)
        data = canvas.to_png()
        for path in paths:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
            print("wrote %s (%d bytes)" % (os.path.relpath(path, root), len(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
