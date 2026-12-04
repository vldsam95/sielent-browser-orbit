"""Desktop operator journey in a loopback fixture with an isolated workspace."""

import hashlib
import io
import os
import re
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image

from social import actions, artifacts, auth, domain, runtime

STATIC = Path(__file__).resolve().parents[1] / "social" / "static"


def test_operator_pairs_host_and_identity(env, monkeypatch, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    owner, persona_id, profile_id, pool = env
    monkeypatch.setenv("ORBIT_EVIDENCE_DIR", str(tmp_path))
    for module in (actions, artifacts, runtime):
        monkeypatch.setattr(module, "connect", pool.connection)
    app = FastAPI()
    for router in (domain.router, runtime.router, actions.router, artifacts.router):
        app.include_router(router)
    # Access control is exercised by the API and real-bearer MCP tests.
    for dependency in (auth.admin, auth.actor):
        app.dependency_overrides[dependency] = lambda: owner
    app.get("/api/me")(lambda: {**owner, "username": "Fixture"})
    app.get("/")(lambda: FileResponse(STATIC / "index.html"))
    app.mount("/static", StaticFiles(directory=STATIC))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        worker = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            with pw.sync_playwright() as runner:
                executable = os.getenv("CHROME_PATH")
                browser = runner.chromium.launch(executable_path=executable)
                page = browser.new_page(viewport={"width": 1280, "height": 900})
                page.set_default_timeout(6000)
                errors = []
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(origin + "/#desktop")
                pw.expect(
                    page.get_by_role("heading", name="סביבות הרצה")
                ).to_be_visible()
                client = page.request.get(origin + "/static/desktop/orbit_bridge.py")
                manifest = page.request.get(
                    origin + "/static/desktop/orbit_bridge.sha256"
                )
                assert (
                    client.ok
                    and manifest.ok
                    and hashlib.sha256(client.body()).hexdigest() in manifest.text()
                )

                def btn(name, parent=page):
                    return parent.get_by_role("button", name=name, exact=True)

                modal = page.get_by_role("dialog")
                btn("רישום מחשב").click()
                modal.get_by_label("שם המחשב").fill("QA host")
                btn("רישום", modal).click()
                pw.expect(modal.get_by_label("מפתח לרכיב המקומי")).to_have_value(
                    re.compile(".+")
                )
                btn("סגירה", modal).click()
                btn("זהות חדשה").click()
                modal.get_by_label("שם הזהות").fill("QA identity")
                btn("שמירה", modal).click()
                btn("שיוך פרופילים").click()
                modal.get_by_role("checkbox").check()
                btn("שמירה", modal).click()
                pw.expect(page.get_by_text("פרופילים משויכים · 1")).to_be_visible()
                btn("עדכון הרשאה").click()
                modal.get_by_label("פעולה וגרסה").select_option(
                    label="content.draft.create · v1"
                )
                modal.get_by_label("מצב", exact=True).select_option("yes")
                modal.get_by_role("checkbox", name="תוכן").check()
                btn("שמירה", modal).click()
                pw.expect(
                    page.get_by_text("content.draft.create · v1", exact=True)
                ).to_be_visible()
                btn("השהיה").click()
                btn("חידוש").click()
                btn("ביטול מפתח").click()
                btn("ביטול המפתח", modal).click()
                pw.expect(page.get_by_text("המפתח בוטל", exact=False)).to_be_visible()
                # A previously attempted action gives the operator a result to review.
                with pool.connection() as db:
                    aid = db.execute(
                        """INSERT INTO action_executions(workspace_id,persona_id,profile_id,action_type,version,
                       strategy,parameters,status,requested_by,requested_role,request_key,digest,first_attempt_at)
                       VALUES(%s,%s,%s,'content.draft.create',1,'internal_draft','{}','uncertain','fixture','content',
                       'operator-history','fixture',now()) RETURNING id""",
                        (owner["workspace_id"], persona_id, profile_id),
                    ).fetchone()["id"]
                    db.execute(
                        """INSERT INTO action_transitions(execution_id,previous,status,actor,detail)
                       VALUES (%s,'attempted','uncertain','fixture','Needs review')""",
                        (aid,),
                    )
                btn("מעקב ביצוע ואימות").click()
                pw.expect(
                    page.locator(".stat").filter(has_text="תוצאה לא ודאית")
                ).to_contain_text("1")
                page.get_by_label("סינון לפי סוג פעולה").select_option("post.verify")
                pw.expect(
                    page.locator(".stat").filter(has_text="תוצאה לא ודאית")
                ).to_contain_text("0")
                pw.expect(btn("פתיחת היסטוריה")).to_have_count(0)
                page.get_by_label("סינון לפי סוג פעולה").select_option(
                    "content.draft.create"
                )
                btn("פתיחת היסטוריה").click()
                pw.expect(
                    modal.get_by_text("Needs review", exact=False)
                ).to_be_visible()
                btn("צירוף תמונה מושחרת", modal).click()
                image = io.BytesIO()
                Image.new("RGB", (2, 2)).save(image, format="PNG")
                modal.get_by_label("תמונה מושחרת").set_input_files(
                    {
                        "name": "reviewed.png",
                        "mimeType": "image/png",
                        "buffer": image.getvalue(),
                    }
                )
                modal.get_by_role("checkbox").check()
                btn("שמירה", modal).click()
                link = modal.get_by_role("link", name="פתיחת תמונה")
                pw.expect(link).to_be_visible()
                assert page.request.get(origin + link.get_attribute("href")).ok
                btn("פסילת התוצאה", modal).click()
                modal.get_by_label("סיבת הפסילה").fill(
                    "Duplicate confirmed by operator"
                )
                btn("פסילת התוצאה", modal).click()
                pw.expect(
                    modal.get_by_text("Duplicate confirmed by operator", exact=True)
                ).to_be_visible()
                btn("סגירה", modal).click()
                pw.expect(
                    page.locator(".stat").filter(has_text="נפסלו")
                ).to_contain_text("1")
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            worker.join(timeout=5)
