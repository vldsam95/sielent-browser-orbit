"""Synthetic UI evidence. Run with the repository venv and a dedicated *_qa database."""

import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import psycopg
import uvicorn
from playwright.sync_api import sync_playwright
from psycopg import sql

from social import auth
from social import domain as d
from social.install import SCHEMAS


def main():
    url = os.environ["DATABASE_URL"]
    directory = Path(sys.argv[1])
    directory.mkdir(parents=True, exist_ok=True)
    schema = "ui_qa_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as db:
        assert db.execute("SELECT current_database()").fetchone()[0].endswith("_qa")
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    with psycopg.connect(url, autocommit=True) as db:
        db.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        for part in SCHEMAS:
            db.execute(
                (
                    Path(__file__).resolve().parents[1] / "social" / (part + ".sql")
                ).read_text()
            )
    import functools

    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    from social import db as dbmod
    from social import main as appmod

    @functools.lru_cache()
    def testpool():
        return ConnectionPool(
            url,
            min_size=0,
            max_size=8,
            kwargs={"options": "-c search_path=" + schema, "row_factory": dict_row},
        )

    dbmod.pool = appmod.pool = testpool
    local = socket.socket()
    local.bind(("127.0.0.1", 0))
    local.listen()
    origin = "https://127.0.0.1:" + str(local.getsockname()[1])
    os.environ.update(
        PUBLIC_ORIGIN=origin,
        ORBIT_HQ_MODE="1",
        SOCIAL_CODEX_OWNER="1",
        SOCIAL_CODEX_WORKSPACE="1",
    )
    server = uvicorn.Server(
        uvicorn.Config(
            appmod.app,
            ssl_certfile=os.environ["QA_TLS_CERT"],
            ssl_keyfile=os.environ["QA_TLS_KEY"],
            log_level="error",
            access_log=False,
        )
    )
    thread = threading.Thread(target=lambda: server.run(sockets=[local]), daemon=True)
    thread.start()
    try:
        for _ in range(150):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started
        with d.connect() as db:
            db.execute("INSERT INTO workspaces(name) VALUES('QA')")
            db.execute(
                "INSERT INTO users(workspace_id,username,password_hash,role) VALUES(1,'qa','unused','admin')"
            )
            token = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO sessions VALUES(%s,1,now()+interval '1 hour')",
                (auth.digest(token),),
            )
        who = {"workspace_id": 1, "user_id": 1, "role": "admin"}
        persona = d.create_persona(
            d.PersonaIn(name="סטודיו הדס", brief="מחקר ועריכת תוכן בעברית"), who
        )
        other = d.create_persona(d.PersonaIn(name="מחברת מסעות"), who)
        pid = persona["id"]
        aid = d.create_profile(
            who, d.ProfileIn(persona_id=pid, platform="blog", handle="Hadas Studio")
        )["id"]
        task = d.add_task(
            d.TaskIn(persona_id=pid, kind="content", title="הכנת מדריך לקוראים"), who
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("QA_CHROME") or None)
            mainctx = browser.new_context(
                ignore_https_errors=True, viewport={"width": 1360, "height": 850}
            )
            mainctx.add_cookies(
                [
                    {
                        "name": auth.cookie,
                        "value": token,
                        "url": origin,
                        "httpOnly": True,
                        "secure": True,
                    }
                ]
            )
            tab = mainctx.new_page()
            errors = []
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.goto(origin + "/hq")
            tab.get_by_role("link", name="סטודיו הדס").wait_for()
            tab.screenshot(path=str(directory / "hq-desktop.png"))
            tab.locator("#language").click()
            tab.get_by_role("heading", name="Control center", exact=True).wait_for()
            assert tab.locator("html").get_attribute("dir") == "ltr"
            tab.locator("#language").click()
            tab.get_by_role("heading", name="מרכז השליטה", exact=True).wait_for()
            tab.set_viewport_size({"width": 390, "height": 844})
            assert tab.evaluate("document.documentElement.scrollWidth<=innerWidth")
            tab.screenshot(path=str(directory / "hq-mobile.png"))
            tab.get_by_role("link", name="סטודיו הדס").click()
            tab.get_by_role("link", name="הגדרות", exact=True).click()
            tab.get_by_role("button", name="קוד כניסה לפרסונה").click()
            tab.get_by_role("button", name="שמירה", exact=True).click()
            code = tab.locator("output").inner_text()
            isolated = browser.new_context(
                ignore_https_errors=True, viewport={"width": 1024, "height": 760}
            )
            view = isolated.new_page()
            view.on("pageerror", lambda error: errors.append(str(error)))
            view.goto(origin + "/p/" + str(pid))
            view.get_by_role("button", name="הזנת קוד").click()
            view.get_by_label("קוד חד־פעמי").fill(code)
            view.get_by_role("button", name="שמירה", exact=True).click()
            view.get_by_role("heading", name="סטודיו הדס", exact=True).wait_for()
            view.screenshot(path=str(directory / "persona.png"))
            assert isolated.request.get(origin + "/api/v2/hq").status in (401, 403)
            assert (
                isolated.request.get(
                    origin + "/api/v2/scoped/" + str(other["id"])
                ).status
                == 403
            )
            assert isolated.request.get(origin + "/api/personas").status in (401, 403)
            view.get_by_role("link", name="תור עבודה", exact=True).click()
            view.get_by_role("button", name="לקיחת משימה").click()
            view.get_by_role("button", name="שמירה", exact=True).click()
            view.get_by_role("button", name="שמירת תוצאה").click()
            view.get_by_label("תוצאה ומקור").fill("Internal QA verified")
            view.get_by_role("button", name="שמירה", exact=True).click()
            view.get_by_text("Internal QA verified", exact=True).wait_for()
            assert not errors, errors
            browser.close()
        print(
            "PASS desktop, mobile, isolated redemption, cross-scope denials and claimed task completion"
        )
    finally:
        server.should_exit = True
        thread.join(10)
        with psycopg.connect(url, autocommit=True) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    main()
