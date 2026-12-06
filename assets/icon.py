"""Programmatic Diablo-style Soulstone Radar icon generator (`Pillow` & `PySide6`).

Generates both runtime `QIcon` instances for the system tray and multi-size `.ico`
files for PyInstaller `.exe` packaging without needing external binary assets.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw


def render_radar_pil_image(size: int = 256) -> Image.Image:
    """Render a crisp dark-fantasy Soulstone + Radar medallion icon using Pillow."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, int(size * 0.06))
    outer_box = (pad, pad, size - pad, size - pad)

    # Outer obsidian circular shield with antique Diablo gold rim
    gold_outer = (206, 167, 84, 255)
    gold_inner = (138, 104, 45, 255)
    obsidian = (20, 17, 16, 248)
    crimson_glow = (176, 34, 30, 235)
    crimson_core = (242, 68, 56, 255)
    amber_highlight = (255, 214, 130, 255)

    border_w = max(2, int(size * 0.065))
    draw.ellipse(outer_box, fill=obsidian, outline=gold_outer, width=border_w)

    # Subtle inner radar ring
    ring_pad = int(size * 0.20)
    ring_w = max(1, int(size * 0.025))
    draw.ellipse(
        (ring_pad, ring_pad, size - ring_pad, size - ring_pad),
        outline=gold_inner,
        width=ring_w,
    )

    # Crosshair ticks (N / S / E / W)
    cx = size // 2
    cy = size // 2
    tick_outer = int(size * 0.14)
    tick_inner = int(size * 0.27)
    tick_w = max(1, int(size * 0.035))
    draw.line([(cx, tick_outer), (cx, tick_inner)], fill=gold_outer, width=tick_w)
    draw.line([(cx, size - tick_inner), (cx, size - tick_outer)], fill=gold_outer, width=tick_w)
    draw.line([(tick_outer, cy), (tick_inner, cy)], fill=gold_outer, width=tick_w)
    draw.line([(size - tick_inner, cy), (size - tick_outer, cy)], fill=gold_outer, width=tick_w)

    # Central Diablo Soulstone facet diamond
    diamond_top = (cx, int(size * 0.24))
    diamond_right = (int(size * 0.68), cy)
    diamond_bottom = (cx, int(size * 0.76))
    diamond_left = (int(size * 0.32), cy)
    draw.polygon(
        [diamond_top, diamond_right, diamond_bottom, diamond_left],
        fill=crimson_glow,
        outline=amber_highlight,
    )

    # Inner bright soulstone core
    inner_top = (cx, int(size * 0.34))
    inner_right = (int(size * 0.59), cy)
    inner_bottom = (cx, int(size * 0.66))
    inner_left = (int(size * 0.41), cy)
    draw.polygon([inner_top, inner_right, inner_bottom, inner_left], fill=crimson_core)

    # Specular glint near top-left of soulstone
    glint_r = max(1, int(size * 0.035))
    gx = int(size * 0.46)
    gy = int(size * 0.40)
    draw.ellipse((gx - glint_r, gy - glint_r, gx + glint_r, gy + glint_r), fill=(255, 240, 210, 235))

    return img


def save_windows_ico(output_path: Path) -> Path:
    """Write a multi-resolution `.ico` file for PyInstaller `--icon`."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    master = render_radar_pil_image(256)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(str(output_path), format="ICO", sizes=sizes)
    return output_path


def create_tray_qicon():
    """Build a multi-resolution `PySide6.QtGui.QIcon` for `QSystemTrayIcon`."""
    from PySide6.QtGui import QIcon, QImage, QPixmap

    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128):
        pil_img = render_radar_pil_image(sz)
        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        qimg = QImage.fromData(buf.getvalue(), "PNG")
        icon.addPixmap(QPixmap.fromImage(qimg))
    return icon
