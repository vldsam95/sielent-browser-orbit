"""Convert uploads to bounded, metadata-free raster images for same-origin serving."""

import base64
import binascii
from io import BytesIO

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError


def encode(value):
    if not value:
        return None
    try:
        data = base64.b64decode(value, validate=True)
        if len(data) > 160_000:
            raise ValueError
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as src:
            if src.width * src.height > 4_000_000 or src.is_animated:
                raise ValueError
            image = ImageOps.exif_transpose(src).convert("RGBA")
            image.thumbnail((384, 384))
            result = BytesIO()
            image.save(result, "WEBP", quality=84)
            return result.getvalue()
    except (
        ValueError,
        OSError,
        binascii.Error,
        UnidentifiedImageError,
        Image.DecompressionBombError,
    ):
        raise HTTPException(422, "יש לבחור תמונת JPG, PNG או WebP בגודל תקין") from None


def store(c, row, image):
    key = (row["workspace_id"], row["id"])
    if image is None:
        c.execute(
            "DELETE FROM persona_avatars WHERE workspace_id=%s AND persona_id=%s", key
        )
    else:
        c.execute(
            """INSERT INTO persona_avatars VALUES(%s,%s,%s)
                     ON CONFLICT(workspace_id,persona_id) DO UPDATE SET image=EXCLUDED.image""",
            (*key, image),
        )
