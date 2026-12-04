"""Browser regression for two subscription flows, Gemini choice and persona avatars."""
import os
import re
from uuid import uuid4
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright
from browser_login import CODE_LABEL, open_login

QA_MODELS = [{"id":"gemini-99.5-flash","name":"Gemini Flash (QA)"}]
QA_RETURN = "http://127.0.0.1:1455/auth/callback?state=QA&code=QA"


def run():
    origin = os.environ["QA_ORIGIN"]
    assert urlparse(origin).hostname in {"127.0.0.1", "::1", "localhost"}
    connected = False
    requests = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROME_PATH","/usr/bin/google-chrome"),
                                     args=["--no-sandbox"])
        page = browser.new_page(ignore_https_errors=True)

        def codex(route):
            nonlocal connected
            path = urlparse(route.request.url).path.rsplit("/", 1)[-1]
            if path == "status":
                answer = {"available": True, "connected": connected, "account": {"email":"orbit-qa@example.test","planType":"plus"} if connected else None}
            elif path == "login":
                mode = route.request.post_data_json["mode"]
                answer = ({"verification_url": "https://auth.openai.com/oauth/authorize?state=QA","mode":mode}
                          if mode == "tunnel" else
                          {"verification_url":"https://auth.openai.com/codex/device","user_code":"TEST-CODE"})
            elif path == "callback":
                assert route.request.post_data_json == {"url":QA_RETURN}
                connected = True
                answer = {"received":True}
            elif path == "logout":
                connected = False
                answer = {"connected":False}
            else:
                raise AssertionError(path)
            route.fulfill(json=answer)

        def gemini_generate(route):
            requests.append(route.request.post_data_json)
            route.fulfill(json={"text":"Synthetic Gemini draft"})

        page.route("**/api/llm/codex/**",codex)
        page.route("**/api/llm/models?provider=gemini", lambda r: r.fulfill(json={"configured":True,"models":QA_MODELS}))
        page.route("**/api/llm/generate", gemini_generate)
        code = open_login(page,origin)
        page.get_by_label("שם משתמש").fill(os.environ["QA_USERNAME"])
        page.get_by_label("סיסמה",exact=True).fill(os.environ["QA_PASSWORD"])
        page.get_by_label(CODE_LABEL).fill(code)
        page.get_by_role("button",name="כניסה למערכת").click()
        nav = page.get_by_role("navigation")
        modal=page.get_by_role("dialog")

        nav.get_by_role("button",name="הגדרות וחיבורים").click()
        page.get_by_role("button",name="הגדרת OpenRouter").click()
        expect(modal.get_by_label("מפתח OpenRouter")).to_have_attribute("type","password")
        modal.get_by_role("button",name="סגירה").click()
        page.get_by_role("button",name="ניהול חיבור המנוי").click()
        modal.get_by_role("button",name="התחברות עם ChatGPT").click()
        expect(modal.get_by_label("קוד מכשיר")).to_have_value("TEST-CODE")
        modal.get_by_role("button",name="סגירה").click()
        page.get_by_role("button",name="ניהול חיבור המנוי").click()
        modal.get_by_role("button",name="OAuth דרך מנהרה").click()
        expect(modal.locator("pre")).to_contain_text("127.0.0.1:1455:127.0.0.1:31455")
        modal.get_by_label("כתובת חזרה מ־OpenAI").fill(QA_RETURN)
        modal.get_by_role("button",name="שליחת כתובת החזרה").click()
        expect(modal).to_contain_text("מנוי ChatGPT מחובר")
        expect(modal).to_contain_text("orbit-qa@example.test")
        expect(page.locator("#settings-codex .is-connected")).to_have_text("מחובר")
        expect(page.locator("#settings-codex")).to_contain_text("plus")
        modal.get_by_role("button",name="ניתוק המנוי").click()
        modal.get_by_role("button",name="ניתוק המנוי").click()
        expect(modal).to_have_count(0)
        assert not connected

        name = "QA AI " + uuid4().hex[:8]
        nav.get_by_role("button",name="פרסונות",exact=True).click()
        page.get_by_role("button",name="פרסונה חדשה").first.click()
        modal.get_by_label("שם הפרסונה").fill(name)
        modal.get_by_label("סוג פרסונה").select_option("ai")
        modal.get_by_label("ספק AI מועדף").select_option("gemini")
        modal.get_by_label("מודל מועדף").select_option(QA_MODELS[0]["id"])
        modal.get_by_label("תמונת פרופיל").set_input_files("social/static/media/avatar-ai.webp")
        modal.get_by_role("button",name="שמירה").click()
        card=page.locator(".record").filter(has_text=name)
        expect(card.locator("img")).to_have_attribute("src", re.compile("/api/personas/"))
        expect(card).to_contain_text("Google Gemini")

        profile = page.request.get(origin+"/api/personas").json()[0]
        handle = "qa_" + uuid4().hex[:8]
        req = page.request.post(origin+"/api/profiles",headers={"Origin":origin},
            data={"persona_id":profile["id"],"platform":"medium","handle":handle})
        assert req.ok
        nav.get_by_role("button",name="סטודיו תוכן").click()
        page.get_by_role("button",name="כתיבה עם AI").click()
        modal.get_by_label("יעד לפרסום").select_option(str(req.json()["id"]))
        expect(modal.get_by_label("ספק AI")).to_have_value("gemini")
        expect(modal.get_by_label("מודל",exact=True)).to_have_value(QA_MODELS[0]["id"])
        modal.get_by_label("הנחיות לכתיבה").fill("QA prompt")
        modal.get_by_role("button",name="יצירת טקסט").click()
        expect(modal.get_by_label("תוכן",exact=True)).to_have_value("Synthetic Gemini draft")
        expect(modal.get_by_label("יעד לפרסום")).to_have_value(str(req.json()["id"]))
        assert requests == [{"provider":"gemini","model":QA_MODELS[0]["id"],"prompt":"QA prompt"}]
        browser.close()
    print("Browser passed: device and tunnel, profile image upload, saved model preference, Gemini draft handoff.")


if __name__ == "__main__":
    run()
