"""Cross-platform clipboard reading, lossless image encoding, and caching helpers."""
from __future__ import annotations

import base64
import io
import threading
from collections.abc import Callable

import pyperclip
from PIL import Image, ImageGrab

_cache_lock = threading.Lock()
_cache_seq: int | None = None
_cache_payload: dict[str, str] | None = None


def clear_clipboard_cache() -> None:
    """Reset the in-memory clipboard sequence cache."""
    global _cache_seq, _cache_payload
    with _cache_lock:
        _cache_seq = None
        _cache_payload = None


def image_to_png_bytes(image: Image.Image) -> bytes:
    """Encode a PIL Image into lossless PNG bytes, reusing existing PNG data when available."""
    if getattr(image, "format", None) == "PNG":
        fp = getattr(image, "fp", None)
        if isinstance(fp, io.BytesIO):
            return fp.getvalue()
    if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        image = image.convert("RGBA")
    buf = io.BytesIO()
    image.save(buf, format="PNG", compress_level=2)
    return buf.getvalue()


def png_bytes_to_dib_bytes(png_bytes: bytes) -> bytes:
    """Convert PNG bytes to Windows CF_DIB bytes (BMP without 14-byte file header)."""
    with Image.open(io.BytesIO(png_bytes)) as img:
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            rgb = bg
        else:
            rgb = img.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="BMP")
    bmp = buf.getvalue()
    if len(bmp) <= 14:
        raise ValueError("Invalid BMP output")
    return bmp[14:]


def png_bytes_to_tiff_bytes(png_bytes: bytes) -> bytes:
    """Convert PNG bytes to lossless compressed TIFF bytes for macOS NSPasteboardTypeTIFF."""
    with Image.open(io.BytesIO(png_bytes)) as img:
        if img.mode not in ("RGB", "RGBA", "L", "LA"):
            img = img.convert("RGBA")
        buf = io.BytesIO()
        img.save(buf, format="TIFF", compression="tiff_adobe_deflate")
    return buf.getvalue()


def inspect_png_image(png_bytes: bytes, thumb_size: int = 44) -> tuple[int, int, str]:
    """Return image dimensions and a small PNG data-URL thumbnail for UI history previews."""
    with Image.open(io.BytesIO(png_bytes)) as img:
        width, height = img.size
        thumb = img.convert("RGBA")
        thumb.thumbnail((thumb_size, thumb_size), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format="PNG", compress_level=2)
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    return width, height, data_url


def make_preview_data_url(png_bytes: bytes, max_side: int = 760) -> str:
    """Return a crisp PNG data-URL resized to fit max_side so WebView avoids multi-MB blobs."""
    with Image.open(io.BytesIO(png_bytes)) as img:
        if max(img.size) <= max_side and len(png_bytes) <= 512 * 1024:
            return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        preview = img.convert("RGBA")
        preview.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        preview.save(buf, format="PNG", compress_level=2)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def read_clipboard(
    sequence_fn: Callable[[], int] | None = None,
    image_reader: Callable[[], bytes | None] | None = None,
) -> dict[str, str]:
    """Read an image or text from the system clipboard, caching by clipboard sequence number."""
    global _cache_seq, _cache_payload
    seq = sequence_fn() if sequence_fn is not None else None
    if seq is not None:
        with _cache_lock:
            if seq == _cache_seq and _cache_payload is not None:
                return _cache_payload

    payload: dict[str, str] | None = None
    if image_reader is not None:
        png_bytes = image_reader()
        if png_bytes:
            payload = {"type": "image", "data": base64.b64encode(png_bytes).decode("ascii")}
    else:
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            clip = None
        if isinstance(clip, Image.Image):
            try:
                png_bytes = image_to_png_bytes(clip)
            finally:
                clip.close()
            payload = {"type": "image", "data": base64.b64encode(png_bytes).decode("ascii")}

    if payload is None:
        text = str(pyperclip.paste() or "")
        if text and "\x00" not in text:
            payload = {"type": "text", "data": text}
        else:
            payload = {"type": "empty", "data": ""}

    if seq is not None:
        with _cache_lock:
            _cache_seq = seq
            _cache_payload = payload
    return payload
