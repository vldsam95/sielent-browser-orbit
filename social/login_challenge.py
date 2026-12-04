"""Short-lived numeric login challenges. The answer stays inside an encrypted token."""

import base64
import hashlib
import json
import os
import secrets
from functools import lru_cache
from io import BytesIO

from cryptography.fernet import Fernet, InvalidToken
from PIL import Image, ImageDraw, ImageFont

TTL_SECONDS = 180
_rng = secrets.SystemRandom()


@lru_cache(maxsize=1)
def cipher():
    # Derive a key for this purpose so provider vault records cannot be used as challenges.
    material = b"orbit-login-challenge-v1\0" + os.environ["VAULT_KEY"].encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(material).digest()))


def picture(code):
    image = Image.new("RGB", (220, 60), "#d5f2eb")
    draw = ImageDraw.Draw(image)
    for _ in range(260):
        draw.point(
            (_rng.randrange(220), _rng.randrange(60)),
            _rng.choice(("#bee4dd", "#84bcb5", "#fafefa")),
        )
    for _ in range(3):
        draw.arc(
            (_rng.randrange(-40, 40), -40, _rng.randrange(200, 290), 100),
            _rng.randrange(0, 180),
            _rng.randrange(181, 360),
            fill="#a0c9c3",
        )
    font = ImageFont.load_default(size=37)
    for index, digit in enumerate(code):
        glyph = Image.new("RGBA", (36, 56))
        ImageDraw.Draw(glyph).text(
            (18, 26), digit, anchor="mm", font=font, fill="#0c3845"
        )
        glyph = glyph.rotate(_rng.randint(-12, 12), resample=Image.Resampling.BICUBIC)
        image.paste(glyph, (21 + index * 36, _rng.randrange(1, 5)), glyph)
    output = BytesIO()
    image.save(output, "PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()


def issue(ip):
    code = f"{secrets.randbelow(100_000):05d}"
    nonce = secrets.token_hex(16)
    token = cipher().encrypt(json.dumps([ip, code, nonce]).encode()).decode()
    return {"token": token, "image": picture(code)}


def consume(c, ip, token, answer):
    if not token:
        return False
    try:
        source, expected, nonce = json.loads(
            cipher().decrypt(token.encode(), ttl=TTL_SECONDS)
        )
    except (InvalidToken, ValueError):
        return False
    if source != ip:
        return False
    # Reserve a challenge on the first submitted answer, even when wrong.
    # This shares the login transaction so concurrent requests cannot both pass.
    once = c.execute(
        """INSERT INTO login_challenge_uses(digest,expires_at)
           VALUES(%s,now()+interval '3 minutes') ON CONFLICT DO NOTHING RETURNING 1""",
        (hashlib.sha256(nonce.encode()).hexdigest(),),
    ).fetchone()
    return bool(once) and answer.isascii() and secrets.compare_digest(expected, answer)
