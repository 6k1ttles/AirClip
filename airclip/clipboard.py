"""Cross-platform clipboard reading and image encoding helpers."""
from __future__ import annotations

import base64
import io

import pyperclip
from PIL import Image, ImageGrab


def image_to_png_bytes(image: Image.Image) -> bytes:
    """Encode a PIL Image into PNG bytes, normalizing unsupported color modes."""
    if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        image = image.convert("RGBA")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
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
    """Convert PNG bytes to TIFF bytes for macOS NSPasteboardTypeTIFF compatibility."""
    with Image.open(io.BytesIO(png_bytes)) as img:
        if img.mode not in ("RGB", "RGBA", "L", "LA"):
            img = img.convert("RGBA")
        buf = io.BytesIO()
        img.save(buf, format="TIFF")
    return buf.getvalue()


def read_clipboard() -> dict[str, str]:
    """Read an image or text from the system clipboard."""
    try:
        clip = ImageGrab.grabclipboard()
    except Exception:
        clip = None
    if isinstance(clip, Image.Image):
        try:
            png_bytes = image_to_png_bytes(clip)
        finally:
            clip.close()
        return {"type": "image", "data": base64.b64encode(png_bytes).decode("ascii")}
    text = str(pyperclip.paste() or "")
    if text and "\x00" not in text:
        return {"type": "text", "data": text}
    return {"type": "empty", "data": ""}
