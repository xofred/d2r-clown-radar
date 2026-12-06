"""Tests for 4K downscaling (<=1920px) and <300KB JPEG compression guarantees."""

from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw

from src.screen_capture import MAX_LONG_EDGE_PX, MAX_UPLOAD_BYTES, compress_image_to_jpeg


def test_4k_image_downscales_to_1920_and_under_300kb() -> None:
    # Simulate a 3840x2160 4K dark D2R tooltip scene
    img = Image.new("RGB", (3840, 2160), (18, 16, 15))
    draw = ImageDraw.Draw(img)
    draw.rectangle((2200, 300, 3100, 1400), fill=(12, 12, 14), outline=(199, 166, 98), width=4)

    jpeg_bytes, out_w, out_h, used_q = compress_image_to_jpeg(img)

    assert out_w == MAX_LONG_EDGE_PX
    assert out_h == 1080
    assert used_q == 85
    assert len(jpeg_bytes) < MAX_UPLOAD_BYTES

    decoded = Image.open(io.BytesIO(jpeg_bytes))
    assert decoded.format == "JPEG"
    assert decoded.size == (1920, 1080)


def test_high_entropy_image_still_respects_300kb_ceiling() -> None:
    # Worst-case random RGB noise (hardest possible input for JPEG Huffman coding)
    raw_noise = os.urandom(1920 * 1080 * 3)
    noisy_img = Image.frombytes("RGB", (1920, 1080), raw_noise)

    jpeg_bytes, out_w, out_h, _ = compress_image_to_jpeg(noisy_img)
    assert max(out_w, out_h) <= MAX_LONG_EDGE_PX
    assert len(jpeg_bytes) <= MAX_UPLOAD_BYTES
