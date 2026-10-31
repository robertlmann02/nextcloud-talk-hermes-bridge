#!/usr/bin/env python3
"""Resolve Nextcloud Talk image/file shares to readable local media for Hermes vision."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from .media_backend import copy_local, download_media, file_info

from .talk_voice_transcribe import (
    _extract_file_path,
    _extract_share_id,
    _path_exists,
    resolve_share_path,
    resolve_user_file_path,
)

MEDIA_CACHE_DIR = Path(os.environ.get("TALK_MEDIA_CACHE_DIR", str(Path.home() / ".cache" / "talk-media-vision")))
MAX_IMAGE_BYTES = int(os.environ.get("TALK_IMAGE_MAX_BYTES", str(25 * 1024 * 1024)))


def _run(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    """Run optional local helper commands without letting missing tools crash extraction."""
    try:
        return subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))
    except PermissionError as exc:
        return subprocess.CompletedProcess(cmd, 126, "", str(exc))
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(cmd, 124, exc.stdout or "", exc.stderr or str(exc))
    except OSError as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def _safe_suffix(path: Path, display_name: str = "") -> str:
    suffix = path.suffix or Path(display_name).suffix or ".image"
    suffix = suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}:
        suffix = ".image"
    return suffix


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except PermissionError:
        st = _run(["sudo", "-n", "stat", "-c", "%s", str(path)], timeout=10)
        if st.returncode != 0:
            return -1
        try:
            return int(st.stdout.strip())
        except Exception:
            return -1
    except OSError:
        return -1


def _copy_to_cache(src: Path, display_name: str = "") -> Path | None:
    return copy_local(src, MEDIA_CACHE_DIR, _safe_suffix(src, display_name), MAX_IMAGE_BYTES, privileged=True)


def resolve_talk_media_path(params) -> Path | None:
    share_id = _extract_share_id(params)
    path = resolve_share_path(share_id) if share_id else None
    if not path:
        path = resolve_user_file_path(_extract_file_path(params))
    if path and _path_exists(path):
        return path
    return download_media(str(file_info(params).get('link') or ''), MEDIA_CACHE_DIR, '.image', MAX_IMAGE_BYTES)


def describe_talk_image_for_vision(params, display_name: str = "uploaded image") -> str:
    path = resolve_talk_media_path(params)
    if not path:
        return ""
    readable = _copy_to_cache(path, display_name=display_name)
    if not readable:
        return ""
    return (
        f"Local readable Talk image file for Hermes vision: {readable}\n"
        "Instruction: before answering about this upload, call the vision_analyze tool on that local image path. "
        "Do not ask the user to re-upload it or perform an extra picture step."
    )
