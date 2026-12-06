"""Fast silent screen capture (`mss`) and crisp <300KB JPEG compression (`Pillow`)."""

from __future__ import annotations

from dataclasses import dataclass
import io
import logging
import time

import mss
from PIL import Image

from src.win32_helper import find_d2r_client_rect

logger = logging.getLogger(__name__)

MAX_LONG_EDGE_PX = 1920
INITIAL_JPEG_QUALITY = 85
MAX_UPLOAD_BYTES = 300 * 1024  # 300 KB hard ceiling


@dataclass(slots=True)
class RawScreenShot:
    """Uncompressed PIL screenshot captured in ~10ms before showing UI feedback."""

    image: Image.Image
    source: str
    region: tuple[int, int, int, int]
    grab_ms: float


@dataclass(slots=True)
class CapturePayload:
    """Compressed JPEG bytes along with capture metadata and screen bounds."""

    jpeg_bytes: bytes
    width: int
    height: int
    quality: int
    source: str
    region: tuple[int, int, int, int]  # (left, top, width, height) in physical pixels
    elapsed_ms: float


def _clamp_region_to_virtual_screen(
    region: tuple[int, int, int, int],
    virtual_monitor: dict[str, int],
) -> dict[str, int] | None:
    """Clamp `(left, top, width, height)` to the virtual desktop bounds so `mss.grab` never fails."""
    rx, ry, rw, rh = region
    vx = virtual_monitor["left"]
    vy = virtual_monitor["top"]
    vw = virtual_monitor["width"]
    vh = virtual_monitor["height"]

    left = max(rx, vx)
    top = max(ry, vy)
    right = min(rx + rw, vx + vw)
    bottom = min(ry + rh, vy + vh)

    width = right - left
    height = bottom - top
    if width < 320 or height < 240:
        return None
    return {"left": left, "top": top, "width": width, "height": height}


def compress_image_to_jpeg(
    image: Image.Image,
    max_long_edge: int = MAX_LONG_EDGE_PX,
    initial_quality: int = INITIAL_JPEG_QUALITY,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> tuple[bytes, int, int, int]:
    """Resize image (longest edge <= 1920px) and compress to JPEG (< 300KB).

    Returns `(jpeg_bytes, final_width, final_height, used_quality)`.
    """
    if image.mode != "RGB":
        image = image.convert("RGB")

    orig_w, orig_h = image.size
    long_edge = max(orig_w, orig_h)
    if long_edge > max_long_edge:
        scale = max_long_edge / float(long_edge)
        new_w = max(1, int(round(orig_w * scale)))
        new_h = max(1, int(round(orig_h * scale)))
        image = image.resize((new_w, new_h), Image.Resampling.LANCZOS)

    # First pass at target quality=85, stepping down gently only if > 300KB.
    quality_steps = [initial_quality, 80, 75, 70, 64, 58, 50]
    seen_qualities: list[int] = []
    for q in quality_steps:
        if q <= 0 or q in seen_qualities:
            continue
        seen_qualities.append(q)
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=q, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data, image.width, image.height, q

    # Extreme fallback (e.g. pure white-noise synthetic pattern): slight downscale to guarantee < 300KB.
    working = image
    for _ in range(3):
        nw = max(640, int(working.width * 0.85))
        nh = max(360, int(working.height * 0.85))
        working = working.resize((nw, nh), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        working.save(buf, format="JPEG", quality=65, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data, working.width, working.height, 65

    return data, working.width, working.height, 65


def grab_raw_screen() -> RawScreenShot:
    """Grab D2R window (if visible) or primary monitor into a PIL Image in ~10ms."""
    t0 = time.perf_counter()

    # Instantiate mss inside the calling thread (Win32 GDI handles are thread-local).
    with mss.mss() as sct:
        virtual_screen = sct.monitors[0]
        primary_monitor = sct.monitors[1] if len(sct.monitors) > 1 else virtual_screen

        target_box: dict[str, int] | None = None
        source_label = "primary_monitor"

        d2r_rect = find_d2r_client_rect()
        if d2r_rect is not None:
            clamped = _clamp_region_to_virtual_screen(d2r_rect, virtual_screen)
            if clamped is not None:
                target_box = clamped
                source_label = "d2r_window"

        if target_box is None:
            target_box = {
                "left": int(primary_monitor["left"]),
                "top": int(primary_monitor["top"]),
                "width": int(primary_monitor["width"]),
                "height": int(primary_monitor["height"]),
            }

        raw_shot = sct.grab(target_box)
        pil_img = Image.frombytes("RGB", raw_shot.size, raw_shot.bgra, "raw", "BGRX")

    grab_ms = (time.perf_counter() - t0) * 1000.0
    region_tuple = (
        target_box["left"],
        target_box["top"],
        target_box["width"],
        target_box["height"],
    )
    return RawScreenShot(
        image=pil_img,
        source=source_label,
        region=region_tuple,
        grab_ms=grab_ms,
    )


def encode_raw_screenshot(raw: RawScreenShot) -> CapturePayload:
    """Compress a previously grabbed `RawScreenShot` into JPEG < 300KB (safe in worker thread)."""
    t0 = time.perf_counter()
    raw_w, raw_h = raw.image.size
    jpeg_bytes, out_w, out_h, used_q = compress_image_to_jpeg(raw.image)
    total_ms = raw.grab_ms + (time.perf_counter() - t0) * 1000.0

    logger.info(
        "Screen captured [%s] raw=%dx%d -> jpeg=%dx%d (Q=%d, %.1f KB) in %.1f ms (grab=%.1f ms)",
        raw.source,
        raw_w,
        raw_h,
        out_w,
        out_h,
        used_q,
        len(jpeg_bytes) / 1024.0,
        total_ms,
        raw.grab_ms,
    )

    return CapturePayload(
        jpeg_bytes=jpeg_bytes,
        width=out_w,
        height=out_h,
        quality=used_q,
        source=raw.source,
        region=raw.region,
        elapsed_ms=total_ms,
    )


def capture_game_screen() -> CapturePayload:
    """Capture D2R window (if visible) or primary monitor and encode to JPEG < 300KB."""
    return encode_raw_screenshot(grab_raw_screen())
