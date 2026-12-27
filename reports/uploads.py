"""Upload validation: size, decoded content, EXIF stripping, GPS hint, thumbnail."""

import io
import logging
import uuid
from functools import partial

from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

MAX_UPLOAD_MB = 5
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_PIXELS = 24_000_000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def extract_gps_hint(uploaded):
    """Read EXIF GPS from an upload without modifying or storing the file."""
    if not uploaded:
        return None
    try:
        uploaded.seek(0)
        data = uploaded.read(MAX_UPLOAD_BYTES + 1)
        uploaded.seek(0)
        if not data or len(data) > MAX_UPLOAD_BYTES:
            return None
        with Image.open(io.BytesIO(data)) as img:
            return _extract_gps(img)
    except (Image.DecompressionBombError, Image.UnidentifiedImageError, OSError, ValueError):
        return None


def validate_and_clean_image(uploaded):
    """Return ``(cleaned_file, gps_hint, error)`` for a user-provided upload.

    ``gps_hint`` is intentionally removed from the stored image; the caller may
    use it only when the resident did not choose a map location.
    """
    if not uploaded:
        return None, None, None
    try:
        uploaded.seek(0)
        data = uploaded.read(MAX_UPLOAD_BYTES + 1)
    except (OSError, ValueError):
        return None, None, "Could not read that file."
    if len(data) > MAX_UPLOAD_BYTES:
        return None, None, f"Image is too large. The limit is {MAX_UPLOAD_MB} MB."
    if not data:
        return None, None, "The selected file is empty."

    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED_FORMATS:
                return None, None, "Use a JPEG, PNG, or WEBP image."
            probe.verify()
        img = Image.open(io.BytesIO(data))
        img.load()
    except (Image.DecompressionBombError, Image.UnidentifiedImageError, OSError, ValueError):
        return None, None, "That file is not a valid image."
    if img.width < 32 or img.height < 32:
        return None, None, "The image is too small to be useful. Use at least 32 x 32 pixels."
    if img.width * img.height > MAX_PIXELS:
        return None, None, "That image has too many pixels to process safely. Use a smaller photo."

    gps = _extract_gps(img)
    try:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            if "A" in img.getbands():
                background.paste(img, mask=img.getchannel("A"))
            else:
                background.paste(img)
            img = background
        elif img.mode == "L":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85, optimize=True)
        cleaned = ContentFile(buf.getvalue(), name=f"{uuid.uuid4().hex}.jpg")
    except (OSError, ValueError):
        return None, None, "Could not process that image."
    return cleaned, gps, None


def _delete_stored_upload(storage, name):
    try:
        storage.delete(name)
    except Exception as error:
        log.warning("Upload deletion failed on %s (%s)", type(storage).__name__, type(error).__name__)


def delete_upload_after_commit(field_file, *, using):
    if field_file:
        remove_upload = partial(_delete_stored_upload, field_file.storage, field_file.name)
        transaction.on_commit(remove_upload, using=using)


def is_public_media_path(path):
    """Only ready blurred public photos for public reports may be served anonymously."""
    if not path or not path.startswith("public/"):
        return False
    from .models import Report

    return (
        Report.objects.filter(public_image=path, public_image_status="ready")
        .exclude(needs_review=True)
        .exclude(flag_reason="spam")
        .exists()
    )


def media_allowed_for_user(user, path):
    """Allow originals and derived files only to signed-in users who can view the report."""
    if not path or not getattr(user, "is_authenticated", False):
        return False
    from django.db.models import Q

    from . import permissions as perm
    from .models import Report

    report = (
        Report.objects.filter(
            Q(image=path)
            | Q(image_thumb=path)
            | Q(resolution_image=path)
            | Q(public_image=path)
            | Q(photos__image=path)
            | Q(photos__image_thumb=path)
        )
        .distinct()
        .only("id", "citizen_id", "state", "assigned_to_id", "department")
        .first()
    )
    if report is None:
        return False
    return perm.can_view_report(user, report)


def make_thumbnail(image_field_file, size=(480, 480)):
    """Return a JPEG thumbnail, or ``None`` when the stored image is unreadable."""
    try:
        with image_field_file.open("rb") as source:
            img = Image.open(source)
            img.load()
            img.thumbnail(size)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=72, optimize=True)
            return ContentFile(buf.getvalue())
    except (Image.UnidentifiedImageError, OSError, ValueError):
        return None


def _extract_gps(img):
    """Read EXIF GPS before stripping it. Never log or persist raw EXIF."""
    try:
        exif = img.getexif()
        if not exif:
            return None
        gps_info = exif.get(34853)  # GPSInfo tag
        if not isinstance(gps_info, dict):
            # Pillow returns the IFD offset for some files; resolve the GPS IFD.
            try:
                gps_info = exif.get_ifd(34853)
            except (AttributeError, KeyError, TypeError, ValueError):
                gps_info = None
        if not gps_info:
            return None
        if isinstance(gps_info, dict) and 2 in gps_info and 4 in gps_info:
            lat_parts, lon_parts = gps_info[2], gps_info[4]
            lat_ref, lon_ref = gps_info.get(1, "N"), gps_info.get(3, "E")
        else:
            return None

        def degrees(parts):
            return float(parts[0]) + float(parts[1]) / 60 + float(parts[2]) / 3600

        lat = degrees(lat_parts) * (-1 if str(lat_ref).upper() == "S" else 1)
        lon = degrees(lon_parts) * (-1 if str(lon_ref).upper() == "W" else 1)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return (lat, lon)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
