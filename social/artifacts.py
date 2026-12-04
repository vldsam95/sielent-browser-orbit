"""Optional private storage for operator-reviewed, already redacted PNG evidence."""

import base64
import binascii
import hashlib
import io
import os
import stat
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field

from . import actions, domain
from .auth import admin
from .db import connect

router = APIRouter(prefix="/api")
ADMIN = Depends(admin)
MAX_BYTES = 160 * 1024  # Base64 JSON fits the existing 256 KiB nginx limit.


class Screenshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    png_base64: str = Field(min_length=1, max_length=4 * ((MAX_BYTES + 2) // 3))
    reviewed_and_redacted: Literal[True]


def directory():
    value = os.environ.get("ORBIT_EVIDENCE_DIR")
    if not value:
        raise HTTPException(503, "Private evidence storage is disabled")
    root = Path(value)
    if (
        root.resolve().is_relative_to(Path(__file__).parent / "static")
        or not root.is_absolute()
        or root.is_symlink()
        or not root.is_dir()
        or stat.S_IMODE(root.stat().st_mode) & 0o077
    ):
        raise HTTPException(503, "Evidence directory requires private permissions")
    return root


@router.get("/action-registry/evidence-storage")
def availability(who=ADMIN):
    try:
        enabled = os.access(directory(), os.W_OK)
    except (HTTPException, OSError):
        enabled = False
    return {"enabled": enabled, "max_bytes": MAX_BYTES, "retention_days": 30}


def clean_png(encoded):
    try:
        source = base64.b64decode(encoded, validate=True)
        if len(source) > MAX_BYTES:
            raise ValueError()
        with Image.open(io.BytesIO(source), formats=["PNG"]) as img:
            if img.width * img.height > 2_100_000 or img.is_animated:
                raise ValueError()
            # Discard EXIF, text chunks, palettes and hidden RGB beneath alpha.
            rgba = img.convert("RGBA")
            opaque = Image.new("RGB", rgba.size, "white")
            opaque.paste(rgba, mask=rgba.getchannel("A"))
            out = io.BytesIO()
            opaque.save(out, format="PNG")
        result = out.getvalue()
        if len(result) > MAX_BYTES:
            raise ValueError()
        return result
    except (
        ValueError,
        binascii.Error,
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
    ):
        raise HTTPException(
            422, "Expected a reviewed PNG crop within the storage limits"
        ) from None


@router.post("/actions/{action_id}/screenshots", status_code=201)
def upload(action_id: int, body: Screenshot, who=ADMIN):
    root = directory()
    image = clean_png(body.png_base64)
    digest = hashlib.sha256(image).hexdigest()
    key = uuid4()
    path = root / str(key)
    # Commit file before the DB reference. A process crash in that gap can leave
    # an unreferenced file, which the offline housekeeping tool can safely remove.
    with connect() as db:
        action = domain.required(
            db.execute(
                "SELECT persona_id FROM action_executions WHERE workspace_id=%s AND id=%s FOR UPDATE",
                (who["workspace_id"], action_id),
            ).fetchone()
        )
        old = db.execute(
            """SELECT id,sha256,byte_size,expires_at FROM action_artifacts
               WHERE action_id=%s AND sha256=%s AND expires_at>now() AND purged_at IS NULL""",
            (action_id, digest),
        ).fetchone()
        if old:
            return old
        artifact = db.execute(
            """INSERT INTO action_artifacts(workspace_id,persona_id,action_id,object_key,sha256,byte_size,media_type,expires_at)
               VALUES(%s,%s,%s,%s,%s,%s,'image/png',now()+interval '30 days') RETURNING id,sha256,byte_size,expires_at""",
            (
                who["workspace_id"],
                action["persona_id"],
                action_id,
                key,
                digest,
                len(image),
            ),
        ).fetchone()
        actions.attach_artifact(
            db, who, action_id, artifact["id"], "Reviewed redacted PNG"
        )
        try:
            with open(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as stream:
                stream.write(image)
                stream.flush()
                os.fsync(stream.fileno())
            directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            raise HTTPException(503, "Evidence storage unavailable") from None
        return artifact


@router.get("/actions/{action_id}/screenshots/{artifact_id}")
def download(action_id: int, artifact_id: int, who=ADMIN):
    root = directory()
    with connect() as db:
        row = domain.required(
            db.execute(
                """SELECT object_key,sha256 FROM action_artifacts WHERE workspace_id=%s AND action_id=%s AND id=%s
               AND purged_at IS NULL AND expires_at>now()""",
                (who["workspace_id"], action_id, artifact_id),
            ).fetchone()
        )
    try:
        with (root / str(row["object_key"])).open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except OSError:
        raise HTTPException(503, "Evidence file unavailable") from None
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise HTTPException(503, "Evidence integrity check failed")
    return Response(
        data,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def expire(db):
    if not os.getenv("ORBIT_EVIDENCE_DIR"):
        return
    root = directory()
    for row in db.execute(
        """SELECT id,object_key FROM action_artifacts WHERE purged_at IS NULL AND expires_at<=now()
           ORDER BY expires_at LIMIT 20 FOR UPDATE SKIP LOCKED"""
    ).fetchall():
        (root / str(row["object_key"])).unlink(missing_ok=True)
        db.execute(
            "UPDATE action_artifacts SET purged_at=now() WHERE id=%s", (row["id"],)
        )


def inspect_files(clean_orphans=False):
    """Run with writers stopped when deleting. Return a non-secret integrity summary."""
    from time import time
    from uuid import UUID

    root = directory()
    valid = missing = damaged = orphans = removed = 0
    with connect() as db, db.cursor(name="orbit_evidence_integrity") as cursor:
        cursor.execute(
            """SELECT object_key,sha256 FROM action_artifacts WHERE purged_at IS NULL AND expires_at>now()"""
        )
        for row in cursor:
            try:
                with (root / str(row["object_key"])).open("rb") as stream:
                    data = stream.read(MAX_BYTES + 1)
            except FileNotFoundError:
                missing += 1
                continue
            if (
                len(data) <= MAX_BYTES
                and hashlib.sha256(data).hexdigest() == row["sha256"]
            ):
                valid += 1
            else:
                damaged += 1
    for path in root.iterdir():
        try:
            key = UUID(path.name)
        except ValueError:
            continue
        if (
            str(key) != path.name
            or path.is_symlink()
            or not path.is_file()
            or time() - path.stat().st_mtime < 86400
        ):
            continue
        with connect() as db:
            known = db.execute(
                "SELECT 1 FROM action_artifacts WHERE object_key=%s AND purged_at IS NULL",
                (key,),
            ).fetchone()
        if not known:
            orphans += 1
            if clean_orphans:
                path.unlink(missing_ok=True)
                removed += 1
    return {
        "verified": valid,
        "missing": missing,
        "damaged": damaged,
        "old_orphans": orphans,
        "removed": removed,
    }


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(
        description="Verify the private evidence directory against its restored database."
    )
    parser.add_argument(
        "--remove-old-orphans",
        action="store_true",
        help="requires stopped writers and a dedicated artifact directory",
    )
    counts = inspect_files(parser.parse_args().remove_old_orphans)
    print(json.dumps(counts))
    raise SystemExit(int(bool(counts["missing"] or counts["damaged"])))
