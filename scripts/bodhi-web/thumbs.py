"""缩略图生成 + 缓存。

输入：图片或视频路径（相对 ROOT），尺寸（256/512/1024）；
输出：缓存路径 + 字节流。

cache 路径：.cache/thumbs/<size>/<sha1-of-relpath-and-mtime>.<ext>
"""
from __future__ import annotations

import hashlib
import io
import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / ".cache" / "thumbs"

SIZES = {"sm": 256, "md": 512, "lg": 1024}
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}


def _key(rel: str, size: int, mtime: float) -> str:
    h = hashlib.sha1(f"{rel}:{mtime}".encode()).hexdigest()[:16]
    return f"{h}_{size}.jpg"


def _has_alpha(im: Image.Image) -> bool:
    return im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)


def _checker(w: int, h: int, c: int = 12) -> Image.Image:
    """棋盘底（浅灰/深灰），用于显出 PNG 透明区——透明=棋盘可见，黑底图=纯黑可辨。"""
    bg = Image.new("RGBA", (w, h), (210, 210, 210, 255))
    dark = Image.new("RGBA", (c, c), (150, 150, 150, 255))
    for y in range(0, h, c):
        for x in range(0, w, c):
            if (x // c + y // c) % 2:
                bg.paste(dark, (x, y))
    return bg


def thumb(rel: str, size_label: str = "sm") -> Path | None:
    """rel 相对 ROOT；size_label sm/md/lg；返回 cache 路径或 None。"""
    if size_label not in SIZES:
        return None
    size = SIZES[size_label]
    src = ROOT / rel
    if not src.exists():
        return None
    suffix = src.suffix.lower()
    mtime = src.stat().st_mtime
    cache_path = CACHE_DIR / size_label / _key(rel, size, mtime)
    if cache_path.exists():
        return cache_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if suffix in IMG_EXT:
        try:
            with Image.open(src) as im:
                if _has_alpha(im):                       # 透明 PNG → 合成到棋盘底，透明区可见
                    im = im.convert("RGBA")
                    im.thumbnail((size, size), Image.LANCZOS)
                    bg = _checker(im.width, im.height)
                    bg.alpha_composite(im)
                    im = bg.convert("RGB")
                else:
                    im = im.convert("RGB")
                    im.thumbnail((size, size), Image.LANCZOS)
                im.save(cache_path, format="JPEG", quality=82, optimize=True)
            return cache_path
        except Exception:
            return None
    if suffix in VIDEO_EXT:
        # ffmpeg 抽首帧（实际取 t=0.5s 避免黑帧）→ pipe → PIL 缩放
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-ss", "0.5", "-i", str(src),
                 "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                capture_output=True, timeout=20,
            )
            if r.returncode != 0 or not r.stdout:
                return None
            with Image.open(io.BytesIO(r.stdout)) as im:
                im = im.convert("RGB")
                im.thumbnail((size, size), Image.LANCZOS)
                im.save(cache_path, format="JPEG", quality=82, optimize=True)
            return cache_path
        except Exception:
            return None
    return None
