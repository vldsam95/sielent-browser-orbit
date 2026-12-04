// The runtime credential belongs to a host. Agent MCP keys are issued separately.
let runtimeView = {
  hosts: [],
  identities: [],
  personas: [],
  profiles: [],
  policies: [],
};

function desktopGuide(identity) {
  const id = identity ? Number(identity.id) : "IDENTITY_ID";
  const command =
    "python orbit_bridge.py --server " + location.origin + " --identity " + id;
  const files =
    '<a class="btn small" download href="/static/desktop/orbit_bridge.py">הורדת לקוח Python</a> <a class="btn small" download href="/static/desktop/orbit_bridge.sha256">הורדת ערך SHA-256</a>';
  return (
    '<ol><li>במחשב המקומי נדרשת Python 3.10 ומעלה. שמרו את שני הקבצים באותה תיקייה.<div class="actions spacer">' +
    files +
    "</div></li>" +
    "<li>אמתו את שלמות הקובץ מתוך אותה תיקייה. ב־Windows PowerShell השתמשו ב־<code>Get-FileHash orbit_bridge.py -Algorithm SHA256</code>. ב־macOS או Linux השתמשו ב־<code>shasum -a 256 orbit_bridge.py</code>. השוו את הפלט לערך שבקובץ הבדיקה.</li>" +
    "<li>מנהל סביבת העבודה רושם מחשב, יוצר עליו זהות לפרסונה ומשייך אליה את הפרופילים המורשים. המזהה המספרי של הזהות מופיע ברשימה.</li>" +
    "<li>הריצו את הפקודה במחשב הרשום והזינו את מפתח המחשב כשתתבקשו. בסביבה שבה Python מותקנת בשם <code>python3</code>, החליפו את שם הפקודה בהתאם.<pre>" +
    esc(command) +
    "</pre>לכמה זהויות באותו מחשב, הוסיפו <code>--identity</code> ומזהה נוסף עבור כל זהות.</li>" +
    "<li>רעננו כאן ובדקו שהמחשב מחובר. הלקוח מושך פעולות פנימיות שהשרת אישר. אפשר להוסיף <code>--once</code> למחזור יחיד. חיבור סוכן תוכן אל MCP משתמש במפתח פרסונה נפרד.</li></ol>"
  );
}

function runtimeCard(row, titleText, subtitle, detail, actions) {
  return (
    '<div class="line-item"><div><strong>' +
    esc(titleText) +
    '</strong><div class="meta">' +
    esc(subtitle) +
    "</div>" +
    detail +
    '</div><div class="actions">' +
    actions +
    "</div></div>"
  );
}
function hostRow(h) {
  const state = h.revoked
    ? "המפתח בוטל"
    : h.paused
      ? "מושהה"
      : h.online
        ? "מחובר"
        : "לא מחובר";
  return runtimeCard(
    h,
    h.name,
    state + " · " + h.host_type + " · קיבולת " + h.capacity,
    h.last_heartbeat
      ? '<p class="meta">אות חיים אחרון · ' +
          esc(date(h.last_heartbeat)) +
          "</p>"
      : "",
    h.revoked
      ? ""
      : button(
          h.paused ? "חידוש" : "השהיה",
          h.paused ? "desktop-resume" : "desktop-pause",
          h.id,
          "small",
        ) +
          button("החלפת מפתח", "desktop-rotate", h.id, "small") +
          button("ביטול מפתח", "desktop-revoke", h.id, "small danger"),
  );
}
function identityRow(i) {
  const h = runtimeView.hosts.find((x) => x.id === i.host_id);
  const p = runtimeView.personas.find((x) => x.id === i.persona_id);
  const flags = {
    idle: "פנויה",
    active: "פעילה",
    stopping: "בתהליך עצירה",
    quarantined: "ממתינה לבירור",
    unknown: "לא ידוע",
    signed_in: "מחובר",
    signed_out: "מנותק",
    reauth_required: "נדרש אימות מחדש",
    ready: "מוכנה",
    degraded: "תקלה חלקית",
    error: "תקלה",
  };
  const health = i.reported_at
    ? '<p class="meta">דיווח מהמחשב · ' +
      esc(date(i.reported_at)) +
      " · " +
      esc(
        [i.engine, i.engine_version, flags[i.auth_state], flags[i.health]]
          .filter(Boolean)
          .join(" · "),
      ) +
      "</p>"
    : "";
  return runtimeCard(
    i,
    i.name + " · #" + i.id,
    (p?.name || "#" + i.persona_id) +
      " · " +
      (h?.name || "#" + i.host_id) +
      " · " +
      (flags[i.state] || i.state || ""),
    '<p class="meta">פרופילים משויכים · ' +
      esc((i.profile_ids || []).length) +
      "</p>" +
      health,
    button("שיוך פרופילים", "desktop-bind", i.id, "small") +
      button("הוראות הפעלה", "desktop-guide", i.id, "small"),
  );
}
async function desktopPage() {
  let html = title(
    "סביבות הרצה",
    "חיבור מחשב מקומי לפרסונה ולפרופילים שבניהולה.",
    go("מעקב ביצוע ואימות", "executions"),
  );
  if (!isAdmin()) return html + panel("התקנה במחשב המקומי", desktopGuide(null));
  const [hosts, identities, personas, profiles, policies] = await Promise.all([
    all("/runtime/hosts"),
    all("/runtime/identities"),
    all("/personas"),
    all("/profiles"),
    api("/action-registry/policies"),
  ]);
  runtimeView = { hosts, identities, personas, profiles, policies };
  const machinePanel = panel(
    "מחשבים",
    hosts.length
      ? hosts.map(hostRow).join("")
      : empty("agent", "טרם נרשם מחשב"),
    button("רישום מחשב", "desktop-host", "", "small primary", "plus"),
  );
  const identityPanel = panel(
    "זהויות הרצה",
    identities.length
      ? identities.map(identityRow).join("")
      : empty("users", "טרם הוגדרה זהות הרצה"),
    button("זהות חדשה", "desktop-identity", "", "small", "plus"),
  );
  const policyPanel = panel(
    "הרשאות לפעולות",
    policies.length
      ? policies
          .map((p) => {
            const profile = profiles.find((x) => x.id === p.profile_id);
            return runtimeCard(
              p,
              p.action_type + " · v" + p.version,
              (profile?.handle || "#" + p.profile_id) +
                " · " +
                (p.enabled ? "פעילה" : "מושבתת"),
              '<p class="meta">' +
                esc(
                  (p.allowed_roles || []).map((r) => tr[r] || r).join(" · "),
                ) +
                "</p>",
              "",
            );
          })
          .join("")
      : empty("shield", "טרם הוגדרו הרשאות לפרופילים"),
    button("עדכון הרשאה", "desktop-policy", "", "small"),
  );
  return (
    html +
    '<div class="grid"><div class="stack">' +
    machinePanel +
    identityPanel +
    policyPanel +
    '</div><div class="stack">' +
    panel("התקנה במחשב המקומי", desktopGuide(null)) +
    "</div></div>"
  );
}
function showHostKey(record) {
  modal(
    "מפתח המחשב",
    '<p>המפתח מוצג פעם אחת. הזינו אותו במחשב שנרשם ושמרו אותו במנהל הסודות שלכם.</p><label>מפתח לרכיב המקומי<input id="desktop-key" readonly class="ltr" value="' +
      esc(record.key) +
      '"></label><div class="spacer">' +
      button("העתקה", "desktop-copy") +
      "</div>",
  );
  render();
}
function hostRegistration() {
  form(
    "רישום מחשב",
    input("name", "שם המחשב") +
      select("host_type", "מערכת הפעלה", [
        ["windows", "Windows"],
        ["macos", "macOS"],
        ["linux", "Linux"],
        ["container", "מכולה"],
      ]) +
      input(
        "capacity",
        "מספר משימות במקביל",
        "number",
        1,
        true,
        'min="1" max="16" step="1"',
      ),
    async (v) =>
      showHostKey(
        await api("/runtime/hosts", "POST", {
          ...v,
          capacity: Number(v.capacity),
        }),
      ),
    "רישום",
  );
}
function identityRegistration() {
  const hosts = runtimeView.hosts.filter((h) => !h.revoked);
  if (!hosts.length || !runtimeView.personas.length)
    return modal(
      "זהות הרצה",
      "<p>יש לרשום מחשב וליצור פרסונה לפני הוספת זהות.</p>",
    );
  form(
    "זהות הרצה חדשה",
    input("name", "שם הזהות") +
      select(
        "host_id",
        "מחשב",
        hosts.map((h) => [h.id, h.name]),
      ) +
      select(
        "persona_id",
        "פרסונה",
        runtimeView.personas.map((p) => [p.id, p.name]),
      ),
    (v) =>
      saved(
        api("/runtime/identities", "POST", {
          ...v,
          host_id: Number(v.host_id),
          persona_id: Number(v.persona_id),
        }),
      ),
  );
}
function chooseProfiles(i) {
  const options = runtimeView.profiles.filter(
    (p) => p.persona_id === i.persona_id,
  );
  form(
    "שיוך פרופילים לזהות",
    "<p>סמנו את הפרופילים שהזהות מורשית לטפל בהם.</p>" +
      (options.length
        ? options
            .map(
              (p) =>
                '<label class="runtime-check"><input type="checkbox" name="binding" value="' +
                p.id +
                '" ' +
                ((i.profile_ids || []).includes(p.id) ? "checked" : "") +
                ">" +
                esc(p.handle + " · " + p.platform) +
                "</label>",
            )
            .join("")
        : "<p>טרם נוספו פרופילים לפרסונה זו.</p>"),
    async () => {
      const selected = Array.from(
        sheet.querySelectorAll('input[name="binding"]:checked'),
        (el) => Number(el.value),
      );
      await saved(
        api("/runtime/identities/" + i.id + "/profiles", "PUT", {
          profile_ids: selected,
        }),
      );
    },
  );
}
async function policyForm() {
  const result = await api("/action-registry/definitions");
  const available = (
    Array.isArray(result) ? result : result.definitions || []
  ).filter(
    (a) =>
      a.implemented && ["enabled", "tested", "validated"].includes(a.lifecycle),
  );
  if (!runtimeView.profiles.length || !available.length)
    return modal("הרשאות לפעולות", "<p>נדרשים פרופיל והגדרת פעולה מאושרת.</p>");
  form(
    "עדכון הרשאה לפרופיל",
    select(
      "profile_id",
      "פרופיל",
      runtimeView.profiles.map((p) => [p.id, p.handle + " · " + p.platform]),
    ) +
      select(
        "definition",
        "פעולה וגרסה",
        available.map((a, idx) => [idx, a.action_type + " · v" + a.version]),
      ) +
      select("enabled", "מצב", [
        ["no", "מושבתת"],
        ["yes", "פעילה"],
      ]) +
      "<fieldset><legend>תפקידים מורשים</legend>" +
      ["content", "monitor", "reply"]
        .map(
          (r) =>
            '<label class="runtime-check"><input type="checkbox" name="roles" value="' +
            r +
            '">' +
            esc(tr[r]) +
            "</label>",
        )
        .join("") +
      "</fieldset>",
    async (v) => {
      const d = available[Number(v.definition)];
      const roles = Array.from(
        sheet.querySelectorAll('input[name="roles"]:checked'),
        (el) => el.value,
      );
      await saved(
        api("/action-registry/policies", "POST", {
          profile_id: Number(v.profile_id),
          action_type: d.action_type,
          version: d.version,
          enabled: v.enabled === "yes",
          allowed_roles: roles,
        }),
      );
    },
  );
}
async function desktopAction(act, id) {
  if (!isAdmin()) return;
  const base = "/runtime/hosts/" + Number(id);
  switch (act) {
    case "desktop-host":
      return hostRegistration();
    case "desktop-copy":
      await navigator.clipboard.writeText(
        sheet.querySelector("#desktop-key").value,
      );
      return note("המפתח הועתק");
    case "desktop-rotate":
      return form(
        "החלפת מפתח מחשב",
        "<p>החלפה מבטלת את המפתח הנוכחי. יש לעדכן את הרכיב המקומי במפתח החדש.</p>",
        async () => showHostKey(await api(base + "/rotate", "POST", {})),
        "החלפת מפתח",
      );
    case "desktop-revoke":
      return confirmAction(
        "ביטול מפתח מחשב",
        "לבטל את גישת המחשב ולהפסיק קבלת משימות חדשות?",
        () => api(base + "/revoke", "POST", {}),
        "ביטול המפתח",
      );
    case "desktop-pause":
    case "desktop-resume":
      return saved(api(base + "/" + act.slice(8), "POST", {}));
    case "desktop-identity":
      return identityRegistration();
    case "desktop-bind":
      return chooseProfiles(
        runtimeView.identities.find((i) => String(i.id) === id),
      );
    case "desktop-guide":
      return modal(
        "התקנה במחשב המקומי",
        desktopGuide(runtimeView.identities.find((i) => String(i.id) === id)),
      );
    case "desktop-policy":
      return policyForm();
  }
}

const executionStates = {
  requested: "התקבלה בקשה",
  queued: "בתור",
  leased: "הוקצתה להרצה",
  running: "בהרצה",
  attempted: "בוצע ניסיון",
  observed: "נצפתה תוצאה",
  verified: "אומתה",
  failed: "נכשלה",
  uncertain: "תוצאה לא ודאית",
  cancelled: "בוטלה",
  invalidated: "נפסלה",
};
const outcomeLabel = (s) => executionStates[s] || s;
let evidenceStore = { enabled: false };
async function executionsPage() {
  const params = new URLSearchParams();
  if (filter) params.set("profile_id", filter);
  if (executionType) params.set("action_type", executionType);
  const selected = params.toString();
  const kinds = [
    ["", "כל סוגי הפעולות"],
    ["content.draft.create", "יצירת טיוטה"],
    ["post.verify", "בדיקת פוסט קיים"],
    ["post.publish", "פרסום פוסט"],
    ["video.upload", "העלאת סרטון"],
  ];
  const [profiles, items, totals, store, groups] = await Promise.all([
    all("/profiles"),
    api("/actions?limit=50&offset=" + page * 50 + "&" + selected),
    api("/action-registry/metrics?" + selected),
    isAdmin()
      ? api("/action-registry/evidence-storage").catch(() => ({
          enabled: false,
        }))
      : { enabled: false },
    api("/action-registry/metrics?group_by=action_type"),
  ]);
  const known = new Set(kinds.map(([key]) => key));
  for (const { action_type } of groups)
    if (!known.has(action_type)) kinds.push([action_type, action_type]);
  evidenceStore = store;
  const labels = {
    attempted: "פעולות שבוצע בהן ניסיון",
    verified: "מאומתות",
    failed: "כישלונות",
    uncertain: "תוצאה לא ודאית",
    invalidated: "נפסלו",
  };
  return (
    title(
      "מעקב ביצוע ואימות",
      "מדד הניסיונות סופר פעולות שתועד להן ניסיון ביצוע. מדדי התוצאה משקפים את המצב הנוכחי.",
      go("סביבות הרצה", "desktop"),
    ) +
    '<div class="filters">' +
    select(
      "execution-profile",
      "סינון לפי פרופיל",
      [
        ["", "כל הפרופילים"],
        ...profiles.map((p) => [p.id, p.handle + " · " + p.platform]),
      ],
      filter,
    ) +
    select("execution-type", "סינון לפי סוג פעולה", kinds, executionType) +
    "</div>" +
    '<div class="stats">' +
    Object.entries(labels)
      .map(
        ([k, label]) =>
          '<div class="stat"><div class="stat-head">' +
          label +
          '</div><b class="stat-number">' +
          esc(totals[k]) +
          "</b></div>",
      )
      .join("") +
    "</div>" +
    list(
      items,
      (row) =>
        card(
          row.action_type + " · #" + row.id,
          (profiles.find((p) => p.id === row.profile_id)?.handle ||
            "#" + row.profile_id) +
            " · " +
            date(row.created_at),
          '<p class="meta">שיטת ביצוע · ' + esc(row.strategy) + "</p>",
          button("פתיחת היסטוריה", "execution-history", row.id, "small"),
          status(outcomeLabel(row.status)),
        ),
      "pulse",
      "פעולות בסביבת העבודה",
    ) +
    pg(items.length)
  );
}
function historyGroup(title, items, format) {
  return (
    '<section class="history-block"><h3>' +
    esc(title) +
    "</h3>" +
    (items.length
      ? items
          .map(
            (row) =>
              '<div class="line-item"><div>' + format(row) + "</div></div>",
          )
          .join("")
      : '<p class="meta">אין רשומות בעמוד זה.</p>') +
    "</section>"
  );
}
async function historyPage(id, number = 0) {
  const [record, h] = await Promise.all([
    api("/actions/" + id),
    api("/actions/" + id + "/history?limit=20&offset=" + number * 20),
  ]);
  const canCorrect =
    isAdmin() &&
    ["attempted", "observed", "uncertain", "verified", "failed"].includes(
      record.status,
    );
  const current = String(id) + "." + number;
  let html =
    '<div class="stack"><p>' +
    esc(record.action_type) +
    " · " +
    esc(outcomeLabel(record.status)) +
    '</p><div class="actions">' +
    (canEdit() ? button("הוספת ראיה", "execution-evidence", id, "small") : "") +
    (canCorrect
      ? button("פסילת התוצאה", "execution-correct", current, "small danger")
      : "") +
    (isAdmin() && evidenceStore.enabled
      ? button("צירוף תמונה מושחרת", "execution-upload", id, "small")
      : "") +
    "</div>";
  html += historyGroup(
    "היסטוריית מצבים",
    h.transitions,
    (r) =>
      "<strong>" +
      esc(outcomeLabel(r.status)) +
      "</strong> · " +
      esc(date(r.at)) +
      '<p class="meta">' +
      esc(r.actor) +
      " · " +
      esc(r.detail) +
      "</p>",
  );
  html += historyGroup("ראיות", h.evidence, (r) => {
    const image =
      r.kind === "screenshot_ref" && isAdmin() && /^\d+$/.test(r.reference)
        ? '<a class="btn small" target="_blank" rel="noopener noreferrer" href="/api/actions/' +
          id +
          "/screenshots/" +
          r.reference +
          '">פתיחת תמונה</a>'
        : "";
    return (
      "<strong>#" +
      esc(r.id) +
      "</strong> · " +
      esc(r.detail) +
      '<p class="meta">' +
      esc(r.actor) +
      " · " +
      esc(date(r.recorded_at)) +
      "</p>" +
      link("למקור", r.source_url) +
      image
    );
  });
  html += historyGroup(
    "בדיקות אימות",
    h.verifications,
    (r) =>
      "<strong>" +
      esc(outcomeLabel(r.outcome)) +
      "</strong> · " +
      esc(r.verifier) +
      "<p>" +
      esc(r.detail) +
      "</p><details><summary>ערכים צפויים ונצפים</summary><p>צפוי</p><pre>" +
      esc(JSON.stringify(r.expected, null, 2)) +
      "</pre><p>נצפה</p><pre>" +
      esc(JSON.stringify(r.observed, null, 2)) +
      "</pre></details>",
  );
  html += historyGroup(
    "תיקונים",
    h.corrections,
    (r) =>
      "<strong>" +
      esc(r.reason) +
      '</strong><p class="meta">' +
      esc(r.actor) +
      " · " +
      esc(date(r.at)) +
      " · ראיה #" +
      esc(r.evidence_id) +
      "</p>",
  );
  html +=
    '<div class="actions">' +
    (number
      ? button(
          "לעמוד הקודם",
          "execution-history",
          id + "." + (number - 1),
          "small",
        )
      : "") +
    (Object.values(h).some((rows) => rows.length === 20)
      ? button(
          "לעמוד הבא",
          "execution-history",
          id + "." + (number + 1),
          "small",
        )
      : "") +
    "</div></div>";
  modal("היסטוריית פעולה #" + id, html);
}
async function addEvidence(id) {
  form(
    "הוספת ראיה",
    area("detail", "מה נצפה") +
      input("source_url", "מקור (HTTPS)", "url", "", false),
    async (v) => {
      await api("/actions/" + id + "/evidence", "POST", {
        kind: v.source_url ? "url" : "note",
        detail: v.detail,
        source_url: v.source_url || null,
      });
      await historyPage(id);
      note("הראיה נוספה");
    },
  );
}
async function correctExecution(id, offsetPage) {
  const h = await api(
    "/actions/" + id + "/history?limit=20&offset=" + offsetPage * 20,
  );
  if (!h.evidence.length) {
    modal(
      "פסילת תוצאה",
      "<p>יש לבחור ראיה השייכת לפעולה. אפשר להוסיף ראיה או לבחור עמוד היסטוריה שבו מופיעה ראיה.</p>" +
        button("הוספת ראיה", "execution-evidence", id) +
        " " +
        button("חזרה להיסטוריה", "execution-history", id),
    );
    return;
  }
  form(
    "פסילת התוצאה",
    select(
      "evidence_id",
      "ראיה לתיקון",
      h.evidence.map((r) => [
        r.id,
        "#" + r.id + " · " + r.detail.slice(0, 100),
      ]),
    ) + area("reason", "סיבת הפסילה"),
    async (v) => {
      await api("/actions/" + id + "/corrections", "POST", {
        reason: v.reason,
        evidence_id: Number(v.evidence_id),
      });
      await render();
      await historyPage(id);
      note("התוצאה נפסלה והתיקון תועד");
    },
    "פסילת התוצאה",
  );
}
function uploadReviewedImage(id) {
  if (!isAdmin() || !evidenceStore.enabled) return;
  form(
    "צירוף תמונה מושחרת",
    "<p>בחרו קובץ PNG חתוך לאחר הסרת פרטים רגישים. תקופת שמירה · " +
      esc(evidenceStore.retention_days) +
      " ימים.</p>" +
      input("png", "תמונה מושחרת", "file", "", true, 'accept="image/png"') +
      '<label class="runtime-check"><input type="checkbox" name="reviewed" required>בדקתי את התמונה והסתרתי פרטים רגישים.</label>',
    async () => {
      const file = sheet.querySelector("[name=png]").files[0];
      if (
        !file ||
        !file.size ||
        file.size > evidenceStore.max_bytes ||
        file.type !== "image/png"
      )
        throw new Error(
          "יש לבחור קובץ PNG עד " +
            Math.floor(evidenceStore.max_bytes / 1024) +
            " KiB",
        );
      const encoded = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = () => reject(new Error("הקובץ אינו קריא"));
        reader.readAsDataURL(file);
      });
      if (!sheet.querySelector("[name=reviewed]")?.checked) return;
      await api("/actions/" + id + "/screenshots", "POST", {
        png_base64: encoded,
        reviewed_and_redacted: true,
      });
      await historyPage(id);
      note("התמונה צורפה לראיות");
    },
  );
}
function executionAction(act, ref) {
  const [id, number] = String(ref).split(".").map(Number);
  if (!Number.isSafeInteger(id) || id < 1) return;
  switch (act) {
    case "execution-history":
      return historyPage(id, number || 0);
    case "execution-evidence":
      return addEvidence(id);
    case "execution-correct":
      return correctExecution(id, number || 0);
    case "execution-upload":
      return uploadReviewedImage(id);
  }
}
