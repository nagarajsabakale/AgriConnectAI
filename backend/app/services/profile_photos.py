"""Validated, metadata-stripped profile photo storage."""

import io
import re
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError


PROFILE_PHOTO_PATTERN = re.compile(r"^profile-[0-9a-f]{32}\.jpg$")
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000


class ProfilePhotoError(ValueError):
    pass


def save_profile_photo(upload, folder: str) -> str:
    if upload is None or not upload.filename:
        raise ProfilePhotoError("Choose a photo to upload.")
    raw = upload.stream.read(MAX_PHOTO_BYTES + 1)
    if len(raw) > MAX_PHOTO_BYTES:
        raise ProfilePhotoError("Profile photo must be 2 MB or smaller.")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise ProfilePhotoError("Upload a JPEG, PNG, or WEBP image.")
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise ProfilePhotoError("Image dimensions are too large.")
            image.verify()
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source)
            image.thumbnail((1200, 1200))
            if image.mode in {"RGBA", "LA"}:
                background = Image.new("RGB", image.size, "white")
                alpha = image.getchannel("A")
                background.paste(image, mask=alpha)
                image = background
            else:
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=86, optimize=True)
    except ProfilePhotoError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ProfilePhotoError("The selected file is not a valid supported image.") from exc

    directory = Path(folder)
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"profile-{uuid.uuid4().hex}.jpg"
    destination = directory / filename
    temporary = directory / f".{filename}.tmp"
    try:
        temporary.write_bytes(output.getvalue())
        temporary.replace(destination)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise ProfilePhotoError("Profile photo could not be saved. Please try again.") from exc
    return filename


def remove_profile_photo(filename: str | None, folder: str) -> None:
    if not filename or not PROFILE_PHOTO_PATTERN.fullmatch(filename):
        return
    try:
        (Path(folder) / filename).unlink(missing_ok=True)
    except OSError:
        # Missing old files do not invalidate the user's profile update.
        pass
