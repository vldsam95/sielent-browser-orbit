"""Read a challenge in QA only using the disposable app's vault key."""

import json
from urllib.parse import urlparse
from social.login_challenge import cipher

CODE_LABEL = "קוד אימות"


def open_login(page, origin):
    if urlparse(origin).hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("Use a disposable loopback QA server")
    with page.expect_response("**/api/login-challenge") as received:
        page.goto(origin)
    return answer(received.value)


def answer(response):
    return json.loads(cipher().decrypt(response.json()["token"].encode()))[1]
