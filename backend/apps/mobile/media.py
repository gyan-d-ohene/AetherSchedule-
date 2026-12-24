"""Mobile media serving — /uploads/mobile/<videos|images|stories>/<file> and
/api/v1/mobile/media/<sub>/<file>. Supports HTTP range requests (video
scrubbing) via FileResponse."""
from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, HttpResponse

from core.api import ApiError

VIDEO_MAX_BYTES = 120 * 1024 * 1024
IMAGE_MAX_BYTES = 12 * 1024 * 1024
ALLOWED_VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".m4v": "video/x-m4v"}
ALLOWED_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def save_media(file_obj, *, kind: str) -> str:
    """Persist an uploaded media file, return its public-relative path
    ('mobile/videos/<id>.<ext>'). Extension-derived content types, hard size
    limits, UUID filenames (never trust client names)."""
    import os

    ext = os.path.splitext(file_obj.name or "")[1].lower()[:8]
    if kind in ("video", "story_video"):
        table, limit, sub = ALLOWED_VIDEO_TYPES, VIDEO_MAX_BYTES, "videos" if kind == "video" else "stories"
    elif kind in ("image", "thumbnail", "story_image", "cover"):
        table, limit, sub = ALLOWED_IMAGE_TYPES, IMAGE_MAX_BYTES, "images"
    else:
        raise ValueError("unsupported media kind")
    if ext not in table:
        raise ValueError(f"unsupported media type '{ext or 'unknown'}' (allowed: mp4, mov, webm, jpg, png, webp)")
    if file_obj.size and file_obj.size > limit:
        raise ValueError(f"file too large (limit {limit // (1024 * 1024)} MB)")

    target_dir = Path(settings.UPLOADS_DIR) / "mobile" / sub
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    with open(target_dir / name, "wb") as fh:
        for chunk in file_obj.chunks():
            fh.write(chunk)
    return f"mobile/{sub}/{name}"


def media_url(rel: str) -> str:
    if not rel:
        return ""
    if rel.startswith(("http://", "https://", "/")):
        return rel
    return f"/uploads/mobile/{rel}"


def _serve(filename: str):
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise ApiError(404, "not_found", "File not found.")
    parts = filename.split("/", 1)
    if len(parts) != 2 or parts[0] not in ("videos", "images", "stories"):
        raise ApiError(404, "not_found", "File not found.")
    base = (Path(settings.UPLOADS_DIR) / "mobile" / parts[0]).resolve()
    target = (base / parts[1]).resolve()
    if target.parent != base or not target.is_file():
        raise ApiError(404, "not_found", "File not found.")
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    resp = FileResponse(open(target, "rb"), content_type=ctype)
    resp["Cache-Control"] = "public, max-age=604800, immutable"
    resp["Accept-Ranges"] = "bytes"
    return resp


def media_response(request, filename: str):
    """Site-root serving: /uploads/mobile/<sub>/<name> (mounted in core.public_urls
    alongside avatar serving)."""
    try:
        return _serve(filename)
    except ApiError as exc:
        return HttpResponse(str(exc.message), status=exc.status)


def media_response_api(request, filename: str):
    """API-surface serving: /api/v1/mobile/media/<sub>/<name>."""
    from core.api import error_response

    try:
        return _serve(filename)
    except ApiError as exc:
        return error_response(exc.status, exc.code, exc.message)
