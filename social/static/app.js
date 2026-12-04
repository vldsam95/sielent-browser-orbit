"use strict";

const app = document.querySelector("#app");
const sheet = document.querySelector("#sheet");
const toast = document.querySelector("#toast");
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const paths = {
  home: '<path d="M3 10 12 3l9 7v10H15v-6H9v6H3z"/>',
  users:
    '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2M16 5a3 3 0 0 1 0 6m1 3a5 5 0 0 1 4 5"/>',
  link: '<path d="m10 14 4-4m-7 2-2 2a4 4 0 0 0 6 6l3-3m-4-10 3-3a4 4 0 0 1 6 6l-2 2"/>',
  edit: '<path d="m4 16-1 5 5-1 12-12-4-4zM14 6l4 4"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 11h18"/>',
  agent:
    '<rect x="3" y="7" width="18" height="13" rx="4"/><path d="M12 4v3m-5 6h1m8 0h1m-7 4h4"/>',
  book: '<path d="M12 6v14M3 4c4-.5 6 .2 9 2 3-1.8 5-2.5 9-2v14c-4-.5-6 .2-9 2-3-1.8-5-2.5-9-2z"/>',
  pulse: '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
  settings:
    '<path d="M4 6h5m4 0h7M4 12h9m4 0h3M4 18h2m4 0h10"/><circle cx="11" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
  plus: '<path d="M12 5v14m-7-7h14"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  time: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6l4 2"/>',
  key: '<circle cx="8" cy="9" r="5"/><path d="m12 13 8 8 2-2-2-2 1-1-2-2-2 1"/>',
  x: '<path d="m5 5 14 14M19 5 5 19"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  refresh: '<path d="M20 10a8 8 0 1 0-1 7m1-13v6h-6"/>',
  globe:
    '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
  shield:
    '<path d="m12 3 8 3v6c0 5-4 8-8 10-4-2-8-5-8-10V6z"/><path d="m8 12 3 3 5-6"/>',
  stack: '<path d="m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/>',
  send: '<path d="m3 10 18-7-6 18-4-7zM11 14l10-11"/>',
};
const icon = (n) =>
  '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">' +
  (paths[n] || paths.stack) +
  "</svg>";
const brand =
  '<span class="brand"><span class="mark"><i></i></span>Orbit<small>SOCIAL<br>STUDIO</small></span>';
const parentPage = { schedules: "tasks", relationships: "profiles" };
const nav = {
  desktop: ["סביבות הרצה", "agent"],
  executions: ["מעקב ביצוע ואימות", "pulse"],
  schedules: ["משימות חוזרות", "calendar"],
  relationships: ["קשרים בין פרופילים", "link"],
  home: ["סקירת פעילות", "home"],
  personas: ["פרסונות", "users"],
  profiles: ["פרופילים", "link"],
  drafts: ["סטודיו תוכן", "edit"],
  calendar: ["לוח תזמונים", "calendar"],
  insights: ["מדדי ערוצים", "pulse"],
  tasks: ["משימות סוכנים", "agent"],
  wiki: ["זיכרון פרסונה", "book"],
  events: ["יומן פעילות", "pulse"],
  settings: ["הגדרות וחיבורים", "settings"],
};
const tr = {
  admin: "מנהל מערכת",
  owner: "מנהל מערכת",
  editor: "עורך",
  viewer: "צפייה",
  brand: "מותג",
  creator: "יוצר",
  ai: "דמות AI",
  content: "תוכן",
  monitor: "ניטור",
  reply: "הצעת תגובה",
  draft: "טיוטה",
  scheduled: "מתוזמן",
  publishing: "בתהליך פרסום",
  published: "פורסם",
  manual: "ממתין לפרסום ידני",
  uncertain: "נדרש בירור מול הספק",
  failed: "נכשל",
  cancelled: "בוטל",
  open: "פתוחה",
  pending: "ממתינה",
  claimed: "בטיפול",
  completed: "הושלמה",
  done: "הושלמה",
  active: "פעיל",
  connected: "מחובר",
  revoked: "בוטל",
};
const status = (x) =>
  '<span class="chip ' + esc(x) + '">' + esc(tr[x] || x) + "</span>";
const date = (v, short = false) =>
  v
    ? new Intl.DateTimeFormat(
        "he-IL",
        short
          ? { day: "numeric", month: "numeric" }
          : {
              day: "numeric",
              month: "short",
              hour: "2-digit",
              minute: "2-digit",
            },
      ).format(new Date(v))
    : "";
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const button = (label, action, args = "", kind = "", i = "") =>
  '<button type="button" class="btn ' +
  kind +
  '" data-act="' +
  action +
  '" data-id="' +
  esc(args) +
  '">' +
  (i ? icon(i) : "") +
  esc(label) +
  "</button>";
const go = (label, tab) => button(label, "nav", tab, "small");
const empty = (i, title, sub = "", action = "") =>
  '<div class="empty"><span class="tile-icon">' +
  icon(i) +
  "</span><strong>" +
  esc(title) +
  "</strong>" +
  (sub ? "<p>" + esc(sub) + "</p>" : "") +
  action +
  "</div>";
const fieldIcons = {
  username: "users",
  password: "key",
  challenge_answer: "shield",
  name: "users",
  handle: "users",
  url: "link",
  title: "edit",
  scheduled_at: "calendar",
  source_url: "link",
  api_key: "key",
  niche: "globe",
  model: "agent",
};
const fieldLabel = (name, label) =>
  fieldIcons[name]
    ? '<span class="field-label">' +
      icon(fieldIcons[name]) +
      esc(label) +
      "</span>"
    : esc(label);
const input = (
  name,
  label,
  type = "text",
  v = "",
  required = true,
  attrs = "",
) =>
  "<label>" +
  fieldLabel(name, label) +
  '<input name="' +
  name +
  '" type="' +
  type +
  '" value="' +
  esc(v) +
  '" ' +
  (required ? "required " : "") +
  attrs +
  "></label>";
const area = (name, label, v = "", required = true) =>
  "<label>" +
  esc(label) +
  '<textarea aria-label="' +
  esc(label) +
  '" name="' +
  name +
  '" ' +
  (required ? "required" : "") +
  ">" +
  esc(v) +
  "</textarea></label>";
const select = (name, label, options, v = "", required = true) =>
  "<label>" +
  fieldLabel(name, label) +
  '<select name="' +
  name +
  '" aria-label="' +
  esc(label) +
  '"' +
  (required ? " required>" : ">") +
  options
    .map(
      ([id, n]) =>
        '<option value="' +
        esc(id) +
        '" ' +
        (String(id) === String(v) ? "selected" : "") +
        ">" +
        esc(n) +
        "</option>",
    )
    .join("") +
  "</select></label>";
const safeUrl = (v) => {
  try {
    const u = new URL(v);
    return ["https:", "http:"].includes(u.protocol) &&
      !u.username &&
      !u.password
      ? u.href
      : "";
  } catch {
    return "";
  }
};
const link = (label, url) =>
  safeUrl(url)
    ? '<a class="btn small" rel="noopener noreferrer" target="_blank" href="' +
      esc(safeUrl(url)) +
      '">' +
      esc(label) +
      "</a>"
    : "";
let user = null,
  tab = "home",
  viewToken = 0,
  rows = [],
  people = [],
  profiles = [],
  wikiId = 0,
  page = 0,
  filter = "",
  executionType = "",
  timer,
  modalToken = 0;
const canEdit = () => user && user.role !== "viewer",
  isAdmin = () => user && ["admin", "owner"].includes(user.role);
function note(message) {
  clearTimeout(timer);
  toast.textContent = message;
  toast.hidden = false;
  timer = setTimeout(() => (toast.hidden = true), 4200);
}
async function api(path, method = "GET", data) {
  let r;
  try {
    r = await fetch("/api" + path, {
      method,
      credentials: "same-origin",
      headers: data ? { "Content-Type": "application/json" } : {},
      body: data ? JSON.stringify(data) : undefined,
    });
  } catch {
    throw new Error("החיבור לשרת נכשל. אפשר לנסות שוב.");
  }
  const result = await r.json().catch(() => null);
  if (!r.ok) {
    if (r.status === 401 && user) {
      user = null;
      close();
      login();
    }
    let msg =
      typeof result?.detail === "string"
        ? result.detail
        : Array.isArray(result?.detail)
          ? result.detail
              .map((x) => x.loc.slice(1).join(".") + " · " + x.msg)
              .join(" / ")
          : "הבקשה נכשלה (" + r.status + ")";
    if ((r.status === 429 || r.status === 403) && path === "/login")
      msg = "בוצעו ניסיונות רבים מדי. אפשר לנסות שוב לאחר תום החסימה.";
    if (r.status === 401 && path !== "/login")
      msg = "נדרשת התחברות עם שם משתמש וסיסמה תקינים.";
    throw new Error(msg);
  }
  return result;
}
function login() {
  document.title = "כניסה · Orbit";
  app.innerHTML =
    '<main id="main" class="login-wrap"><img class="login-scene" src="/static/media/orbit-editorial.webp" alt="" width="1000" height="1250" fetchpriority="high"><section class="login-form" aria-labelledby="login-heading">' +
    '<div class="login-heading">' +
    brand +
    '<h1 id="login-heading">כניסה לסביבת העבודה</h1><p>מרכז הניהול לפרסונות, תוכן וסוכנים.</p></div><form class="stack" id="login-form">' +
    input(
      "username",
      "שם משתמש",
      "text",
      "",
      true,
      'autocomplete="username" autocapitalize="none"',
    ) +
    input(
      "password",
      "סיסמה",
      "password",
      "",
      true,
      'autocomplete="current-password"',
    ) +
    '<div class="login-challenge"><div class="challenge-display"><div class="challenge-code"><img width="220" height="60" alt="תמונה עם קוד אימות בן חמש ספרות" hidden><span class="challenge-status" role="status"></span></div><button id="refresh-challenge" type="button" class="btn challenge-refresh">' +
    icon("refresh") +
    "קוד חדש</button></div>" +
    input(
      "challenge_answer",
      "קוד אימות",
      "text",
      "",
      true,
      'dir="ltr" inputmode="numeric" autocomplete="off" spellcheck="false" maxlength="5" pattern="[0-9]{5}" placeholder="5 ספרות מהתמונה"',
    ) +
    '</div><div role="alert" class="err-inline"></div><button type="submit" class="btn primary" disabled>כניסה למערכת</button></form></section></main>';
  const form = document.querySelector("#login-form");
  const submit = form.querySelector('[type="submit"]');
  const refresh = form.querySelector("#refresh-challenge");
  const picture = form.querySelector(".challenge-code img");
  const challengeStatus = form.querySelector(".challenge-status");
  const error = form.querySelector(".err-inline");
  let token = "";

  async function loadChallenge() {
    token = "";
    form.elements.challenge_answer.value = "";
    submit.disabled = refresh.disabled = true;
    picture.hidden = true;
    challengeStatus.textContent = "טוען קוד אימות…";
    try {
      const challenge = await api("/login-challenge");
      picture.src = challenge.image;
      await picture.decode();
      picture.hidden = false;
      challengeStatus.textContent = "";
      token = challenge.token;
    } catch {
      challengeStatus.textContent = "הקוד לא נטען. לחצו על קוד חדש.";
    } finally {
      submit.disabled = !token;
      refresh.disabled = false;
    }
  }
  refresh.onclick = async () => {
    await loadChallenge();
    if (token) form.elements.challenge_answer.focus();
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!token || submit.disabled) return;
    submit.disabled = refresh.disabled = true;
    error.className = "err-inline";
    error.textContent = "";
    const data = Object.fromEntries(new FormData(form));
    try {
      user = await api("/login", "POST", { ...data, challenge_token: token });
      if (new URLSearchParams(location.search).get("next") === "hq") { location.replace("/hq"); return; }
      render();
    } catch (failure) {
      error.className = "err-inline error";
      error.textContent = failure.message;
      await loadChallenge();
    }
  };
  loadChallenge();
}
async function withForm(f, callback) {
  const b = f.querySelector("[type=submit],button:not([type])");
  if (b.disabled) return;
  b.disabled = true;
  const fail = f.querySelector(".err-inline");
  fail.className = "err-inline";
  fail.textContent = "";
  try {
    await callback(Object.fromEntries(new FormData(f)));
  } catch (e) {
    fail.className = "err-inline error";
    fail.textContent = e.message;
  } finally {
    b.disabled = false;
  }
}
function close() {
  modalToken++;
  if (sheet.open) sheet.close();
  sheet.innerHTML = "";
}
function modal(title, html) {
  modalToken++;
  sheet.innerHTML =
    '<header class="sheet-head"><h2 id="sheet-title">' +
    esc(title) +
    '</h2><button class="icon-btn" aria-label="סגירה" data-act="close">' +
    icon("x") +
    "</button></header><section>" +
    html +
    "</section>";
  if (!sheet.open) sheet.showModal();
  sheet.scrollTop = 0;
}
function form(title, fields, save, caption = "שמירה") {
  modal(
    title,
    '<form id="edit-form" class="stack">' +
      fields +
      '<div class="err-inline" role="alert"></div><div class="form-actions"><button class="btn primary" type="submit">' +
      esc(caption) +
      "</button>" +
      button("ביטול", "close") +
      "</div></form>",
  );
  sheet.querySelector("form").onsubmit = async (e) => {
    e.preventDefault();
    await withForm(e.currentTarget, save);
  };
}
async function saved(work, msg = "נשמר בהצלחה") {
  await work;
  close();
  note(msg);
  await render();
}
function panel(title, html, other = "") {
  return (
    '<section class="panel"><div class="section-head"><h2>' +
    esc(title) +
    "</h2>" +
    other +
    "</div>" +
    html +
    "</section>"
  );
}
function title(name, sub = "", action = "") {
  return (
    '<div class="title-line"><div><h1>' +
    esc(name) +
    "</h1>" +
    (sub ? '<p class="sub">' + esc(sub) + "</p>" : "") +
    '</div><div class="actions">' +
    action +
    "</div></div>"
  );
}
function card(name, meta, detail = "", actions = "", tag = "", visual = "") {
  return (
    '<article class="record">' +
    visual +
    '<div class="copy"><div class="row"><h3>' +
    esc(name) +
    "</h3>" +
    tag +
    '</div><p class="meta">' +
    esc(meta) +
    "</p>" +
    detail +
    '</div><div class="actions">' +
    actions +
    "</div></article>"
  );
}
function shell() {
  const groups = [
    [
      "סביבת עבודה",
      ["home", "personas", "profiles", "drafts", "calendar", "insights"],
    ],
    ["סוכנים וידע", ["tasks", "wiki", "events", "desktop"]],
    ["ניהול", ["settings"]],
  ];
  return (
    '<div class="layout"><aside class="sidebar">' +
    brand +
    '<nav aria-label="ניווט ראשי">' +
    groups
      .map(
        ([label, items]) =>
          '<div class="nav-title">' +
          label +
          "</div>" +
          items
            .map(
              (id) =>
                '<button class="nav-btn ' +
                ((parentPage[tab] || tab) === id ? "on" : "") +
                '" ' +
                ((parentPage[tab] || tab) === id ? 'aria-current="page"' : "") +
                ' data-act="nav" data-id="' +
                id +
                '">' +
                icon(nav[id][1]) +
                nav[id][0] +
                "</button>",
            )
            .join(""),
      )
      .join("") +
    '</nav><button class="user-button" data-act="nav" data-id="settings"><span class="avatar">' +
    esc(user.username.slice(0, 1).toUpperCase()) +
    '</span><span class="name-stack">' +
    esc(user.username) +
    "<small>" +
    esc(tr[user.role] || user.role) +
    '</small></span></button></aside><button tabindex="-1" class="scrim" aria-label="סגירת תפריט" data-act="menu"></button><div class="workspace"><header class="topbar"><div class="crumb"><button class="icon-btn mobile-nav" data-act="menu" aria-label="ניווט">' +
    icon("menu") +
    "</button><span>סביבת העבודה</span> / <span>" +
    nav[tab][0] +
    '</span></div><div class="toolbar"><span class="top-date">' +
    new Intl.DateTimeFormat("he-IL", {
      weekday: "long",
      month: "long",
      day: "numeric",
    }).format(new Date()) +
    '</span><button class="icon-btn" data-act="refresh" title="רענון" aria-label="רענון">' +
    icon("refresh") +
    '</button></div></header><main id="main" aria-busy="true">טוען נתונים…</main></div></div>'
  );
}
async function all(path) {
  const out = [];
  for (let offset = 0; ; offset += 100) {
    const chunk = await api(path + "?limit=100&offset=" + offset);
    out.push(...chunk);
    if (chunk.length < 100) return out;
  }
}
const personName = (id) => people.find((p) => p.id === id)?.name || "#" + id;
const profileName = (id) => {
  const p = profiles.find((x) => x.id === id);
  return p ? p.handle + " · " + p.platform : "#" + id;
};
const personaOpts = () => people.map((p) => [p.id, p.name]);
const profileOpts = () =>
  profiles.map((p) => [
    p.id,
    personName(p.persona_id) + " / " + p.platform + " / " + p.handle,
  ]);
const pg = (n, limit = 50) =>
  page > 0 || n === limit
    ? '<div class="pager">' +
      (page > 0 ? button("הקודם", "prev", "", "small") : "") +
      "<span>עמוד " +
      (page + 1) +
      "</span>" +
      (n === limit ? button("הבא", "next", "", "small") : "") +
      "</div>"
    : "";
const bodyOf = (r) => r.body || r.brief || "";
function list(items, build, i, msg) {
  return items.length
    ? '<div class="records">' + items.map(build).join("") + "</div>"
    : panel(msg, empty(i, "אין רשומות להצגה"));
}
const CREATE = {
  schedules: "תזמון משימה חוזרת",
  relationships: "הוספת קשר",
  personas: "פרסונה חדשה",
  profiles: "הוספת פרופיל",
  drafts: "טיוטה חדשה",
  tasks: "משימה חדשה",
  insights: "הוספת מדידה",
  wiki: "דף ידע חדש",
};
const addBtn = (t) =>
  canEdit() && CREATE[t] ? button(CREATE[t], "new", t, "primary", "plus") : "";
const evtNames = {
  "persona.created": "נוצרה פרסונה",
  "profile.created": "נוסף פרופיל",
  "draft.created": "נוצרה טיוטה",
  "draft.updated": "עודכנה טיוטה",
  "post.published": "תועד פרסום",
  "draft.scheduled": "תוזמן פרסום",
  "task.created": "נפתחה משימה",
  "task.completed": "משימה הושלמה",
  "wiki.updated": "עודכן דף ידע",
  "task.claimed": "משימה הוקצתה",
  "post.scheduled": "פרסום תוזמן",
  "post.cancelled": "פרסום בוטל",
  "agent.issued": "נוצר מפתח סוכן",
  "agent.revoked": "בוטל מפתח סוכן",
  "insight.recorded": "נרשמה מדידת ערוץ",
  "persona.updated": "עודכנה פרסונה",
};
const eventLine = (x) =>
  '<div class="line-item"><div><strong>' +
  esc(evtNames[x.kind] || x.kind) +
  '</strong><div class="meta">' +
  esc(typeof x.detail === "object" ? JSON.stringify(x.detail) : x.detail) +
  "</div></div><time>" +
  esc(date(x.created_at)) +
  "</time></div>";
const eventTime = new Intl.DateTimeFormat("he-IL", {
  dateStyle: "short",
  timeStyle: "medium",
});
let eventCursors = [null];
function eventsTable(result) {
  const columns = [
    "מזהה אירוע",
    "מועד מקומי",
    "פעולה",
    "פרסונה",
    "מבצע",
    "מזהה ישות",
    "פרטים",
  ];
  const body = result.items
    .map((e) => {
      const author =
        e.author_name || (e.author === "scheduler" ? "מתזמן" : e.author);
      const cells = [
        esc(e.id),
        '<time datetime="' +
          esc(e.created_at) +
          '">' +
          esc(eventTime.format(new Date(e.created_at))) +
          "</time>",
        esc(evtNames[e.kind] || e.kind),
        esc(e.persona_name || (e.persona_id == null ? "סביבת העבודה" : "#" + e.persona_id)),
        "<bdi>" + esc(author) + "</bdi>",
        esc(e.entity_id),
        esc(e.detail || "—"),
      ];
      return "<tr>" + cells.map((v) => "<td>" + v + "</td>").join("") + "</tr>";
    })
    .join("");
  const pager =
    '<nav class="pager event-pager" aria-label="דפדוף ביומן">' +
    (page > 0 ? button("הקודם", "prev", "", "small") : "") +
    "<span>עמוד " +
    (page + 1) +
    "</span>" +
    (result.next_cursor
      ? button("הבא", "next", result.next_cursor, "small")
      : "") +
    "</nav>";
  return panel(
    "אירועים",
    result.items.length
      ? '<div class="event-table-scroll" tabindex="0" role="region" aria-label="טבלת אירועים"><table class="event-table"><thead><tr>' +
          columns
            .map((label) => '<th scope="col">' + label + "</th>")
            .join("") +
          "</tr></thead><tbody>" +
          body +
          "</tbody></table></div>" +
          pager
      : "<p>אין אירועים להצגה.</p>" + (page > 0 ? pager : ""),
  );
}
function chart(list) {
  const today = new Date().toISOString().slice(0, 10);
  const series = new Map((list || []).map((v) => [v.day, Number(v.count)]));
  list = Array.from({ length: 7 }, (_, i) => {
    const day = new Date(Date.parse(today) + (i - 6) * 86400000)
      .toISOString()
      .slice(0, 10);
    return { day, count: series.get(day) || 0 };
  });
  const max = Math.max(...list.map((x) => Number(x.count)), 1);
  return (
    '<div class="bars">' +
    list
      .map(
        (x) =>
          '<div class="bars-wrap" title="' +
          esc(date(x.day, true) + " · " + x.count) +
          '"><span class="bar-value">' +
          esc(x.count) +
          '</span><svg class="chart-bar" viewBox="0 0 30 100" preserveAspectRatio="none" role="img" aria-label="' +
          esc(date(x.day, true) + " · " + x.count) +
          '"><rect rx="3" width="30" y="' +
          (100 - (Number(x.count) * 100) / max) +
          '" height="' +
          (Number(x.count) * 100) / max +
          '"/></svg></div>',
      )
      .join("") +
    '</div><div class="range-line"><span>' +
    esc(date(list[0].day, true)) +
    "</span><span>" +
    esc(date(list.at(-1).day, true)) +
    "</span></div>"
  );
}
function dash(m, events) {
  const stats = [
    ["פרסונות", m.personas, "users", ""],
    ["פרופילים", m.profiles, "globe", "blue"],
    ["בתזמון", m.scheduled, "calendar", "violet"],
    ["משימות פתוחות", m.open_tasks, "agent", "gold"],
  ];
  const next = !m.personas
    ? [
        "הוספת הפרסונה הראשונה",
        "לכל מותג, יוצר או דמות AI אפשר לרכז ערוצים, הנחיות ותוכן.",
        go("לפרסונות", "personas"),
      ]
    : !m.profiles
      ? [
          "חיבור פרופיל לפרסונה",
          "הוסיפו את הערוץ הראשון כדי להכין עבורו טיוטה.",
          go("לפרופילים", "profiles"),
        ]
      : [
          "תור העבודה",
          m.needs_review +
            " טיוטות ממתינות לאישור · " +
            m.manual +
            " פרסומים לביצוע ידני",
          go("לסטודיו", "drafts"),
        ];
  const health = m.scheduler?.healthy ? "המתזמן פעיל" : "נדרשת בדיקת מתזמן";
  return (
    title("סקירת פעילות", "", addBtn("drafts")) +
    '<section class="hero"><div class="hero-copy"><div class="kicker">' +
    icon("pulse") +
    " מרכז הבקרה</div><h2>" +
    esc(next[0]) +
    "</h2><p>" +
    esc(next[1]) +
    '</p><div class="spacer">' +
    next[2] +
    "</div></div>" +
    '<div class="hero-image" aria-hidden="true"><img src="/static/media/orbit-personas.webp" width="720" height="720" alt=""></div></section><div class="stats">' +
    stats
      .map(
        ([label, val, i, color]) =>
          '<div class="stat"><div class="stat-head">' +
          label +
          '<span class="mini ' +
          color +
          '">' +
          icon(i) +
          '</span></div><b class="stat-number">' +
          esc(val) +
          "</b></div>",
      )
      .join("") +
    '</div><div class="grid">' +
    panel(
      "פעילות בסביבת העבודה",
      chart(m.activity),
      '<span class="meta">7 ימים · UTC</span>',
    ) +
    panel(
      "פעילות אחרונה",
      events.length
        ? events.map(eventLine).join("")
        : empty("time", "יומן הפעילות ריק", "פעולות בסביבת העבודה יופיעו כאן."),
      go("ליומן", "events"),
    ) +
    '</div><section class="health-strip"><span>' +
    icon("time") +
    " " +
    esc(health) +
    "</span><span>" +
    esc(m.published) +
    " פרסומים שהושלמו</span><span>" +
    esc(m.needs_attention || 0) +
    " פרסומים לבדיקה</span></section>"
  );
}
function draftCard(x) {
  const editable =
    ["draft", "scheduled", "manual", "failed", "cancelled"].includes(
      x.status,
    ) && canEdit();
  const b =
    button("קריאה", "read", x.id, "small") +
    (editable ? button("עריכה", "draft-edit", x.id, "small") : "") +
    (isAdmin() && x.status === "draft"
      ? button("אישור ותזמון", "approve", x.id, "small primary")
      : "") +
    (canEdit() && ["draft", "scheduled", "failed", "manual"].includes(x.status)
      ? button("ביטול", "cancel", x.id, "small danger")
      : "") +
    (isAdmin() && ["manual", "uncertain"].includes(x.status)
      ? button("תיעוד פרסום", "reconcile", x.id, "small primary")
      : "") +
    (isAdmin() && x.status === "uncertain"
      ? button("בדקתי והפרסום חסר", "confirm-absent", x.id, "small")
      : "") +
    link("לפרסום", x.url);
  return card(
    x.title,
    profileName(x.profile_id) +
      (x.scheduled_at ? " · " + date(x.scheduled_at) : ""),
    x.detail ? '<p class="sub">' + esc(x.detail) + "</p>" : "",
    b,
    status(x.status),
  );
}
function taskCard(x) {
  const mine = x.owner === "user:" + user.user_id,
    expired = x.lease_until && new Date(x.lease_until) < new Date();
  return card(
    x.title,
    personName(x.persona_id) + " · " + (tr[x.kind] || x.kind),
    '<p class="text-body">' + esc(x.result || x.brief) + "</p>",
    canEdit() && x.status !== "done"
      ? mine && !expired
        ? button("סיום משימה", "finish", x.id, "small primary")
        : x.status === "open" || expired
          ? button("לקיחת משימה", "claim", x.id, "small")
          : ""
      : "",
    status(x.status),
  );
}
const providerNames = {
  openrouter: "OpenRouter",
  gemini: "Google Gemini",
  codex: "מנוי ChatGPT",
};
function avatarUrl(x) {
  return x.avatar_revision
    ? "/api/personas/" + Number(x.id) + "/avatar?v=" + Number(x.avatar_revision)
    : "/static/media/avatar-" +
        (["brand", "creator", "ai"].includes(x.kind) ? x.kind : "brand") +
        ".webp";
}
function peopleCard(x) {
  return card(
    x.name,
    [x.niche, providerNames[x.llm_provider]].filter(Boolean).join(" · "),
    x.brief ? '<p class="text-body">' + esc(x.brief) + "</p>" : "",
    button("זיכרון פרסונה", "wiki-for", x.id, "small", "book") +
      (canEdit() ? button("עריכה", "persona-edit", x.id, "small") : ""),
    status(x.kind),
    '<img class="persona-avatar" width="64" height="64" loading="lazy" alt="" src="' +
      avatarUrl(x) +
      '">',
  );
}
function profileCard(x) {
  return card(
    x.handle,
    personName(x.persona_id),
    link("לדף הפרופיל", x.url),
    button("גישה וחיבור", "connection", x.id, "small", "link"),
    status(x.platform),
  );
}
function wikiCard(x) {
  return card(
    x.title,
    "גרסה " + x.revision + " · " + date(x.updated_at),
    '<p class="meta">מקור · ' + esc(x.source) + "</p>",
    button("פתיחת דף", "wiki-read", x.slug, "small") +
      button("גרסאות", "history", x.slug, "small") +
      (canEdit() ? button("עריכה", "wiki-edit", x.slug, "small") : ""),
  );
}
function connectionStatus(label, active) {
  return (
    '<span class="integration-status' +
    (active ? " is-connected" : "") +
    '">' +
    esc(label) +
    "</span>"
  );
}
function codexIdentity(state) {
  if (!state?.connected || !state.account) return "";
  const { email, planType } = state.account;
  return (
    '<div class="meta integration-identity">' +
    [email, planType]
      .filter(Boolean)
      .map((v) => "<bdi>" + esc(v) + "</bdi>")
      .join(" · ") +
    "</div>"
  );
}
function codexStatusLine(state) {
  return (
    connectionStatus(
      state?.connected
        ? "מחובר"
        : state?.pending
          ? "ממתין לאישור"
          : state?.available
            ? "לא מחובר"
            : "בדיקת החיבור אינה זמינה",
      state?.connected,
    ) + codexIdentity(state)
  );
}
function routerStatusLine(state) {
  return connectionStatus(
    state?.source === "workspace"
      ? "מפתח סביבת העבודה מוגדר"
      : state?.source === "server"
        ? "מפתח השרת בשימוש"
        : state
          ? "מפתח טרם הוגדר"
          : "בדיקת המפתח אינה זמינה",
    state?.configured,
  );
}
function settings(users, keys, providers, codex, openrouter) {
  const account = panel(
    "החשבון שלי",
    '<div class="line-item"><span dir="auto">' +
      esc(user.username) +
      "</span>" +
      status(user.role) +
      '</div><div class="actions spacer">' +
      button("החלפת סיסמה", "password", "", "small", "key") +
      button("יציאה מהמערכת", "logout", "", "small") +
      "</div>",
  );
  const usersPanel = panel(
    "משתמשי סביבת העבודה",
    users
      .map(
        (u) =>
          '<div class="line-item"><div>' +
          esc(u.username) +
          '<div class="meta">' +
          esc(tr[u.role]) +
          " · " +
          (u.active ? "פעיל" : "מושבת") +
          '</div></div><div class="actions">' +
          (u.active && u.role !== "admin"
            ? button("איפוס סיסמה", "reset", u.id, "small") +
              button("השבתה", "disable", u.id, "small danger")
            : "") +
          "</div></div>",
      )
      .join(""),
    button("משתמש חדש", "new-user", "", "small", "plus"),
  );
  const keyPanel = panel(
    "מפתחות לסוכני MCP",
    '<p class="sub">בחרו בין מפתח לפרסונה ותפקיד לבין מפתח מנהל לכל סביבת העבודה.</p>' +
      keys
        .map(
          (k) =>
            '<div class="line-item"><div><strong>' +
            esc(k.name) +
            '</strong><div class="meta">' +
            esc(["workspace_admin","hq_coordinator"].includes(k.role) ? "כל הפרסונות" : personName(k.persona_id)) +
            " · " +
            esc(k.role === "hq_coordinator" ? "תיאום עבודת עריכה" : k.role === "workspace_admin" ? "מנהל סביבת העבודה" : tr[k.role]) +
            "</div></div>" +
            (k.revoked_at
              ? status("revoked")
              : button("ביטול מפתח", "revoke", k.id, "small danger")) +
            "</div>",
        )
        .join("") +
      '<div class="actions spacer">' +
      button("יצירת מפתח", "new-key", "", "small primary", "key") +
      button("חיבור סוכן", "mcp-help", "", "small") +
      "</div>",
  );
  const conPanel = panel(
    "אפליקציות OAuth",
    providers
      .map(
        (p) =>
          '<div class="line-item"><div><strong>' +
          esc(p.provider) +
          '</strong><div class="meta">' +
          (p.configured ? "אפליקציה הוגדרה" : "נדרשים פרטי אפליקציה") +
          "</div></div>" +
          button("הגדרה", "provider", p.provider, "small") +
          "</div>",
      )
      .join(""),
  );
  return (
    title("הגדרות וחיבורים") +
    '<div class="grid"><div class="stack">' +
    account +
    (isAdmin()
      ? usersPanel +
        panel(
          "מנוי ChatGPT",
          '<div id="settings-codex" role="status">' +
            codexStatusLine(codex) +
            '</div><div class="actions spacer">' +
            button("ניהול חיבור המנוי", "codex-status") +
            "</div>",
        ) +
        panel(
          "OpenRouter",
          '<div role="status">' +
            routerStatusLine(openrouter) +
            '</div><div class="actions spacer">' +
            button(
              "הגדרת OpenRouter",
              "openrouter-config",
              "",
              "small",
              "key",
            ) +
            "</div>",
        ) +
        panel(
          "Google Gemini",
          '<p class="sub">חיבור מפתח מ־Google AI Studio לכתיבת טיוטות.</p>' +
            button("הגדרת Gemini", "gemini-config", "", "small", "key"),
        )
      : "") +
    '</div><div class="stack">' +
    (isAdmin()
      ? keyPanel + conPanel
      : panel(
          "סוכני MCP",
          '<p class="sub">מנהל סביבת העבודה יכול להנפיק מפתח לסוכן.</p>' +
            button("חיבור סוכן", "mcp-help", "", "small"),
        )) +
    "</div></div>"
  );
}
let providerRows = [];
async function render() {
  if (!user) return login();
  const req = ++viewToken,
    t = Object.hasOwn(nav, location.hash.slice(1))
      ? location.hash.slice(1)
      : "home";
  if (tab !== t) {
    page = 0;
    filter = "";
    executionType = "";
    eventCursors = [null];
  }
  tab = t;
  document.title = nav[t][0] + " · Orbit";
  app.innerHTML = shell();
  const main = document.querySelector("#main");
  const args =
    "?limit=50&offset=" +
    page * 50 +
    (filter && ["profiles", "personas"].includes(t)
      ? "&q=" + encodeURIComponent(filter)
      : "") +
    (filter && t === "insights"
      ? "&profile_id=" + encodeURIComponent(filter)
      : "");
  try {
    let html,
      r = [],
      p = people,
      s = profiles,
      providers = providerRows;
    if (t === "home") {
      const [m, events] = await Promise.all([
        api("/metrics"),
        api("/events?limit=5"),
      ]);
      html = dash(m, events);
    } else if (t === "desktop") {
      html = await desktopPage();
    } else if (t === "executions") {
      html = await executionsPage();
    } else if (t === "events") {
      const cursor = eventCursors[page];
      const result = await api(
        "/events/page" +
          (cursor ? "?before=" + encodeURIComponent(cursor) : ""),
      );
      html = title("יומן פעילות") + eventsTable(result);
    } else if (t === "settings") {
      const [users, keys, pr, list, codex, openrouter] = isAdmin()
        ? await Promise.all([
            api("/users"),
            all("/agent-keys"),
            api("/providers"),
            all("/personas"),
            api("/llm/codex/status").catch(() => null),
            api("/llm/openrouter").catch(() => null),
          ])
        : [[], [], [], [], null, null];
      if (req !== viewToken) return;
      people = p = list;
      providers = pr;
      html = settings(users, keys, providers, codex, openrouter);
    } else if (t === "wiki") {
      p = await all("/personas");
      if (req !== viewToken) return;
      wikiId = p.some((x) => x.id === wikiId) ? wikiId : p[0]?.id || 0;
      r = wikiId
        ? await api(
            "/personas/" +
              wikiId +
              "/wiki" +
              args +
              "&q=" +
              encodeURIComponent(filter),
          )
        : [];
      html = title(
        nav[t][0],
        "הנחיות, מקורות והחלטות לפי פרסונה.",
        wikiId
          ? addBtn(t) +
              '<a class="btn" download href="/api/personas/' +
              wikiId +
              '/context.json">ייצוא זיכרון</a>'
          : "",
      );
      html += wikiId
        ? '<div class="filters">' +
          select(
            "wiki-persona",
            "בחירת פרסונה",
            p.map((x) => [x.id, x.name]),
            wikiId,
          ) +
          '<form class="row" id="wiki-search">' +
          input("q", "חיפוש בדפי הידע", "search", filter, false) +
          '<button class="btn">חיפוש</button></form></div>' +
          list(r, wikiCard, "book", "דפי ידע") +
          pg(r.length)
        : panel(
            "זיכרון לפרסונה",
            empty(
              "book",
              "הוסיפו פרסונה כדי לפתוח עבורה זיכרון",
              "",
              go("לפרסונות", "personas"),
            ),
          );
    } else {
      [r, p, s] = await Promise.all([
        api("/" + t + args),
        [
          "profiles",
          "tasks",
          "schedules",
          "relationships",
          "drafts",
          "calendar",
          "insights",
        ].includes(t)
          ? all("/personas")
          : Promise.resolve([]),
        ["drafts", "calendar", "insights", "relationships"].includes(t)
          ? all("/profiles")
          : Promise.resolve([]),
      ]);
      if (req !== viewToken) return;
      people = p;
      profiles = s;
      const builders = {
        schedules: scheduleCard,
        relationships: relationshipCard,
        personas: peopleCard,
        profiles: profileCard,
        drafts: draftCard,
        calendar: draftCard,
        tasks: taskCard,
        insights: insightCard,
      };
      const d = {
        schedules: "פתיחת משימות פנימיות לסוכנים לפי ימים ושעות.",
        relationships: "שיוך פרופילים עם בעלים משותפים או קשר מערכתי.",
        personas: "מותגים, יוצרים ודמויות AI בסביבת העבודה.",
        profiles: "חשבונות וערוצים לפי פרסונה.",
        drafts: "עריכה, אישור ומעקב אחר פרסומים.",
        calendar: "פרסומים בתור לפי מועד · " + zone,
        tasks: "משימות תוכן, ניטור והצעות תגובה.",
        insights: "מדידות שדווחו לכל פרופיל, עם תקופת המדידה וקישור למקור.",
      };
      html = title(
        nav[t][0],
        d[t],
        addBtn(t) +
          (t === "drafts" && canEdit()
            ? button("כתיבה עם AI", "generate", "", "", "agent")
            : ""),
      );
      const section = parentPage[t] || t;
      if (section === "profiles" || section === "tasks") {
        const targets =
          section === "profiles"
            ? ["profiles", "relationships"]
            : ["tasks", "schedules"];
        html +=
          '<div class="tabs" aria-label="תצוגה">' +
          targets
            .map(
              (item) =>
                '<button type="button" class="tab ' +
                (item === t ? "active" : "") +
                '" ' +
                (item === t ? 'aria-current="page"' : "") +
                ' data-act="nav" data-id="' +
                item +
                '">' +
                esc(nav[item][0]) +
                "</button>",
            )
            .join("") +
          "</div>";
      }
      if (["personas", "profiles"].includes(t)) {
        html +=
          '<form class="filters" id="record-search">' +
          input(
            "q",
            t === "profiles"
              ? "חיפוש לפי חשבון, פלטפורמה או פרסונה"
              : "חיפוש לפי שם או תחום",
            "search",
            filter,
            false,
            'maxlength="240"',
          ) +
          '<button class="btn">חיפוש</button></form>';
      }
      if (t === "insights" && profiles.length) {
        html +=
          '<div class="filters">' +
          select(
            "insight-profile",
            "סינון לפי פרופיל",
            [["", "כל הפרופילים"], ...profileOpts()],
            filter,
          ) +
          "</div>";
      }
      html += list(r, builders[t], nav[t][1], nav[t][0]);
      html += pg(r.length);
    }
    if (req !== viewToken) return;
    rows = r;
    profiles = s;
    people = p;
    providerRows = providers;
    main.innerHTML = html;
    main.setAttribute("aria-busy", "false");
    const address = new URL(location.href);
    if (t === "profiles" && address.searchParams.has("connect_profile")) {
      const id = Number(address.searchParams.get("connect_profile"));
      address.searchParams.delete("connect_profile");
      history.replaceState(null, "", address);
      if (Number.isSafeInteger(id) && id > 0) await connection({id}, req);
    }
    const executionProfile = app.querySelector("[name=execution-profile]");
    const executionKind = app.querySelector("[name=execution-type]");
    if (executionProfile && executionKind) {
      executionProfile.onchange = executionKind.onchange = () => {
        filter = executionProfile.value;
        executionType = executionKind.value;
        page = 0;
        render();
      };
    }
    const pick = app.querySelector("[name=wiki-persona]");
    if (pick)
      pick.onchange = () => {
        wikiId = Number(pick.value);
        page = 0;
        render();
      };
    const insightProfile = app.querySelector('[name="insight-profile"]');
    if (insightProfile)
      insightProfile.onchange = () => {
        filter = insightProfile.value;
        page = 0;
        render();
      };
    const search = app.querySelector("#wiki-search,#record-search");
    if (search)
      search.onsubmit = (e) => {
        e.preventDefault();
        filter = search.elements.q.value.trim();
        page = 0;
        render();
      };
  } catch (e) {
    if (req === viewToken && user)
      main.innerHTML =
        '<div class="error" role="alert">' +
        esc(e.message) +
        '</div><div class="spacer">' +
        button("ניסיון נוסף", "refresh") +
        "</div>";
  }
}
function navigate(t) {
  close();
  if (location.hash === "#" + t) return render();
  location.hash = t;
}
function providerOptions() {
  return Object.entries(providerNames).filter(
    ([id]) => id !== "codex" || isAdmin(),
  );
}
const modelEndpoint = (p) =>
  p === "codex" ? "/llm/codex/models" : "/llm/models?provider=" + p;

async function loadModels(provider, selectModel, wanted = "", message = null) {
  const p = provider.value;
  const request = Symbol();
  selectModel.catalogRequest = request;
  selectModel.replaceChildren(
    new Option(p ? "טוען מודלים…" : "לפי בחירה בכל עבודה", ""),
  );
  selectModel.disabled = !!p;
  if (!p) return;
  const addMessage = (text) => {
    if (message) message.textContent = text;
  };
  addMessage("");
  try {
    const catalog = await api(modelEndpoint(p));
    if (selectModel.catalogRequest !== request || !selectModel.isConnected)
      return;
    const models = catalog.models || [];
    selectModel.replaceChildren(
      new Option("ברירת מחדל", ""),
      ...models.map((m) => new Option(m.name, m.id)),
    );
    if (wanted && !models.some((m) => m.id === wanted))
      selectModel.append(new Option(wanted + " · לא זמין כרגע", wanted));
    selectModel.value = wanted;
    if (!models.length)
      addMessage(
        p === "gemini"
          ? "יש להגדיר מפתח Gemini בהגדרות."
          : "אין מודלים זמינים כרגע.",
      );
  } catch (error) {
    if (selectModel.catalogRequest !== request || !selectModel.isConnected)
      return;
    selectModel.replaceChildren(new Option(wanted || "קטלוג לא זמין", wanted));
    addMessage(error.message);
  } finally {
    if (selectModel.catalogRequest === request) selectModel.disabled = false;
  }
}

async function avatarPayload(file) {
  if (!file?.size) return null;
  if (
    file.size > 10_000_000 ||
    !["image/jpeg", "image/png", "image/webp"].includes(file.type)
  )
    throw new Error("בחרו תמונת JPG, PNG או WebP עד 10MB.");
  let image;
  try {
    image = await createImageBitmap(file);
  } catch {
    throw new Error("לא ניתן לקרוא את התמונה שנבחרה.");
  }
  try {
    const edge = Math.min(image.width, image.height);
    const c = document.createElement("canvas");
    c.width = c.height = 384;
    c.getContext("2d").drawImage(
      image,
      (image.width - edge) / 2,
      (image.height - edge) / 2,
      edge,
      edge,
      0,
      0,
      384,
      384,
    );
    return c.toDataURL("image/webp", 0.85).split(",")[1];
  } finally {
    image.close();
  }
}
function personaForm(x = {}) {
  const imageControl =
    '<label>תמונת פרופיל<input name="avatar_file" type="file" accept="image/jpeg,image/png,image/webp"></label>' +
    (x.avatar_revision
      ? '<label class="check-field"><input type="checkbox" name="remove_avatar">הסרת התמונה שהועלתה</label>'
      : "");
  const options = providerOptions();
  if (x.llm_provider && !options.some(([id]) => id === x.llm_provider))
    options.push([x.llm_provider, providerNames[x.llm_provider]]);
  form(
    x.id ? "עריכת פרסונה" : "פרסונה חדשה",
    '<div class="persona-photo"><img class="persona-avatar" alt="" src="' +
      avatarUrl(x) +
      '">' +
      imageControl +
      "</div>" +
      input("name", "שם הפרסונה", "text", x.name, true, 'maxlength="180"') +
      select(
        "kind",
        "סוג פרסונה",
        [
          ["brand", "מותג"],
          ["creator", "יוצר"],
          ["ai", "דמות AI"],
        ],
        x.kind,
      ) +
      input(
        "niche",
        "תחום פעילות",
        "text",
        x.niche,
        false,
        'maxlength="300" placeholder="למשל חינוך, עיצוב או פנאי"',
      ) +
      area("brief", "הנחיות לפרסונה", x.brief, false) +
      select(
        "llm_provider",
        "ספק AI מועדף",
        [["", "לפי בחירה בכל עבודה"], ...options],
        x.llm_provider || "",
        false,
      ) +
      "<label>" +
      fieldLabel("model", "מודל מועדף") +
      '<select name="llm_model" aria-label="מודל מועדף"></select></label><small class="meta model-note" role="status"></small>',
    async (v) => {
      const avatar = await avatarPayload(v.avatar_file);
      const data = {
        name: v.name,
        kind: v.kind,
        niche: v.niche,
        brief: v.brief,
        llm_provider: v.llm_provider || null,
        llm_model: v.llm_provider ? (v.llm_model ?? x.llm_model ?? "") : "",
        ...(x.id ? { revision: x.revision } : {}),
      };
      if (avatar !== null || v.remove_avatar) data.avatar = avatar || "";
      await saved(
        api(
          x.id ? "/personas/" + x.id : "/personas",
          x.id ? "PUT" : "POST",
          data,
        ),
      );
    },
  );
  const f = sheet.querySelector("form");
  const provider = f.elements.llm_provider,
    model = f.elements.llm_model,
    message = f.querySelector(".model-note");
  provider.onchange = () => loadModels(provider, model, "", message);
  loadModels(provider, model, x.llm_model, message);
}
async function requirePeople() {
  people = await all("/personas");
  if (!people.length) {
    modal(
      "נדרשת פרסונה",
      empty(
        "users",
        "צרו תחילה פרסונה שתשויך לרשומה",
        "",
        go("לפרסונות", "personas"),
      ),
    );
    return false;
  }
  return true;
}
async function profileForm() {
  if (!(await requirePeople())) return;
  form(
    "הוספת פרופיל",
    select("persona_id", "פרסונה", personaOpts()) +
      input(
        "platform",
        "פלטפורמה (באנגלית)",
        "text",
        "",
        true,
        'list="platforms" pattern="[a-z0-9][a-z0-9_\\-]{0,63}" maxlength="64" dir="ltr"',
      ) +
      '<datalist id="platforms">' +
      [
        "google",
        "gmail",
        "tumblr",
        "medium",
        "wordpress",
        "blogger",
        "facebook",
        "instagram",
        "youtube",
        "linkedin",
        "x",
        "reddit",
        "tiktok",
        "mastodon",
        "pinterest",
      ]
        .map((x) => '<option value="' + x + '">')
        .join("") +
      "</datalist>" +
      input(
        "handle",
        "שם משתמש או כתובת מייל",
        "text",
        "",
        true,
        'maxlength="180"',
      ) +
      input("url", "קישור HTTPS לפרופיל", "url", "", false),
    (v) =>
      saved(
        api("/profiles", "POST", {
          ...v,
          platform: v.platform.toLowerCase(),
          persona_id: Number(v.persona_id),
        }),
      ),
  );
}
async function draftForm(x = {}, initial = "") {
  [profiles, people] = await Promise.all([all("/profiles"), all("/personas")]);
  if (!profiles.length) {
    modal(
      "נדרש פרופיל",
      empty(
        "globe",
        "הוסיפו פרופיל לפני יצירת הטיוטה",
        "",
        go("לפרופילים", "profiles"),
      ),
    );
    return;
  }
  const options = x.id
    ? profileOpts().filter(
        ([id]) =>
          profiles.find((p) => p.id === id)?.persona_id === x.persona_id,
      )
    : profileOpts();
  const key = crypto.randomUUID();
  form(
    x.id ? "עריכת טיוטה" : "טיוטה חדשה",
    select("profile_id", "יעד לפרסום", options, x.profile_id) +
      input("title", "כותרת", "text", x.title, true, 'maxlength="180"') +
      area("body", "תוכן", x.body || initial) +
      select(
        "follow_up",
        "לאחר הפרסום",
        [
          ["no", "סיום"],
          ["yes", "פתיחת משימת ניטור"],
        ],
        x.follow_up ? "yes" : "no",
      ) +
      (x.status === "scheduled"
        ? '<p class="sub">שמירת עריכה מחזירה את הפרסום לאישור מחדש.</p>'
        : ""),
    (v) =>
      saved(
        api(x.id ? "/drafts/" + x.id : "/drafts", x.id ? "PUT" : "POST", {
          ...v,
          profile_id: Number(v.profile_id),
          follow_up: v.follow_up === "yes",
          ...(x.id ? { revision: x.revision } : { request_key: key }),
        }),
      ),
  );
}
async function taskForm(recurring = false) {
  if (!(await requirePeople())) return;
  form(
    recurring ? "תזמון משימה חוזרת" : "משימה חדשה",
    select("persona_id", "פרסונה", personaOpts()) +
      select("kind", "תפקיד סוכן", [
        ["content", "כתיבת תוכן"],
        ["monitor", "ניטור"],
        ["reply", "הצעת תגובה"],
      ]) +
      input("title", "כותרת המשימה") +
      area("brief", "הנחיות", "", false) +
      (recurring
        ? select("frequency", "תדירות", [
            ["daily", "מדי יום"],
            ["weekly", "מדי שבוע"],
          ]) + input("next_run_at", "פתיחה ראשונה · " + zone, "datetime-local")
        : ""),
    (v) => {
      const data = { ...v, persona_id: Number(v.persona_id) };
      if (recurring) {
        data.timezone = zone;
        data.next_run_at = new Date(v.next_run_at).toISOString();
      }
      return saved(api(recurring ? "/schedules" : "/tasks", "POST", data));
    },
  );
}
function wikiForm(x = {}) {
  const id = wikiId;
  form(
    x.slug ? "עריכת דף ידע" : "דף ידע חדש",
    (x.slug
      ? ""
      : input(
          "slug",
          "מזהה קבוע באנגלית",
          "text",
          "",
          true,
          'dir="ltr" maxlength="64" pattern="[a-z0-9][a-z0-9_\\-]{0,63}"',
        )) +
      input("title", "כותרת", "text", x.title) +
      area("body", "ידע והנחיות", x.body) +
      input("source", "מקור או אסמכתה", "text", x.source),
    (v) => {
      const slug = x.slug || v.slug;
      delete v.slug;
      return saved(
        api("/personas/" + id + "/wiki/" + encodeURIComponent(slug), "PUT", {
          ...v,
          revision: x.revision || 0,
        }),
      );
    },
  );
}
const forms = {
  schedules: () => taskForm(true),
  relationships: relationshipForm,
  personas: personaForm,
  profiles: profileForm,
  drafts: draftForm,
  tasks: taskForm,
  wiki: wikiForm,
  insights: insightForm,
};
function confirmAction(titleText, info, callback, caption) {
  form(titleText, "<p>" + esc(info) + "</p>", () => saved(callback()), caption);
}
function approve(x) {
  let now = new Date(Date.now() + 60000);
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
  form(
    "אישור ותזמון",
    '<div class="copy"><strong>' +
      esc(x.title) +
      '</strong><p class="meta">' +
      esc(profileName(x.profile_id)) +
      '</p><p class="text-body">' +
      esc(x.body) +
      "</p></div>" +
      input("scheduled_at", "מועד פרסום · " + zone, "datetime-local", local),
    (v) =>
      saved(
        api("/drafts/" + x.id + "/approve", "POST", {
          revision: x.revision,
          scheduled_at: new Date(v.scheduled_at).toISOString(),
        }),
        "הפרסום אושר ותוזמן",
      ),
    "אישור ותזמון",
  );
}
async function connection(target, requestToken = viewToken) {
  const c = await api("/connections/" + target.id);
  if (requestToken !== viewToken) return;
  const x = c.profile || target;
  const actions =
    link("כניסה אצל הספק", c.login_url) +
    link("שינוי סיסמה אצל הספק", c.password_url);
  modal(
    "גישה וחיבור",
    '<div class="stack"><div><strong>' +
      esc(x.handle) +
      '</strong><p class="sub">' +
      esc(x.platform) +
      " · " +
      esc(personName(x.persona_id)) +
      "</p></div><div>" +
      status(
        c.connected
          ? c.provider === "google"
            ? "זהות אומתה"
            : "connected"
          : ["google", "tumblr", "wordpress"].includes(c.provider)
            ? "טרם חובר"
            : "ניהול ידני",
      ) +
      "</div>" +
      (c.identity ? "<div>זהות מאומתת · " + esc(c.identity) + "</div>" : "") +
      (c.expires_at && c.provider !== "google"
        ? '<p class="meta">תוקף הרשאה · ' + esc(date(c.expires_at)) + "</p>"
        : "") +
      (c.provider === "google"
        ? '<p class="meta">Google מאמת את זהות החשבון. פתיחת Gmail ושינוי הסיסמה מתבצעים אצל Google.</p>'
        : "") +
      '<div class="actions">' +
      actions +
      "</div>" +
      (["google", "tumblr", "wordpress"].includes(c.provider) && !c.configured
        ? '<p class="sub">חיבור OAuth דורש הגדרת אפליקציה בהגדרות המערכת.</p>'
        : "") +
      '<div class="actions">' +
      (isAdmin() && c.configured
        ? button(
            c.connected ? "חיבור מחדש" : "חיבור חשבון",
            "connect",
            x.id,
            "primary",
            "link",
          )
        : "") +
      (isAdmin() && c.connected
        ? button("ניתוק", "disconnect", x.id, "danger")
        : "") +
      "</div></div>",
  );
}
function keyHelp() {
  return (
    '<p>במסוף מקומי אפשר להפעיל סוכן Codex עם מנוי ChatGPT. בכניסה בוחרים בהזדהות עם ChatGPT. את מפתח הסוכן מזינים לאחר פקודת הקריאה המוסתרת.</p><pre>codex login\nread -rs -p "Social agent key: " SOCIAL_AGENT_KEY\nexport SOCIAL_AGENT_KEY\ncodex mcp add social --url ' +
    esc(location.origin) +
    '/mcp --bearer-token-env-var SOCIAL_AGENT_KEY\ncodex</pre><p class="meta">פרומפט התחלתי לסוכן</p><p>פתח את כלי social. קרא את זיכרון הפרסונה ואת המשימות הפתוחות בתחום ההרשאה שלך. במפתח מנהל פתח את workspace_catalog לבחירת פעולה. טען מחדש את הקשר הפרסונה בכל מעבר.</p><a href="/static/skills/orbit-social/SKILL.md" download="SKILL.md">הורדת הוראות Skill</a>'
  );
}
async function newKey() {
  const response = await fetch("/static/skills/orbit-social/SKILL.md");
  if (!response.ok) throw new Error("טעינת הוראות החיבור נכשלה");
  const skill = (await response.text()).replaceAll("https://orbit.example.com", location.origin);
  const target = [...(people.length ? [] : [["", "בחרו הרשאה"]]), ...personaOpts(), ["workspace", "כל סביבת העבודה · הרשאת מנהל"]];
  form(
    "יצירת מפתח לסוכן",
    input("name", "שם הסוכן") +
      select("persona_id", "הרשאה לפרסונה", target, people.length ? people[0].id : "") +
      select("role", "תפקיד", [
        ["content", "כתיבת תוכן"],
        ["monitor", "ניטור"],
        ["reply", "הצעת תגובה"],
      ]) +
      '<p id="workspace-grant" hidden>המפתח מאפשר קריאה ועריכה בכל הפרסונות, אישור פרסומים וניהול הגדרות ומשתמשים.</p>',
    async (v) => {
      const workspace = v.persona_id === "workspace";
      const payload = workspace ? {name: v.name, role: "workspace_admin"}
        : {...v, persona_id: Number(v.persona_id)};
      const out = await api("/agent-keys", "POST", payload);
      const prompt = skill + "\n\nOne-time connection block (private)\nGrant: " +
        (workspace ? "workspace administrator" : "persona " + v.persona_id + ", role " + v.role) +
        "\nAuthorization: Bearer " + out.key;
      modal(
        "המפתח נוצר",
        '<p>העתיקו את המפתח למשתנה הסביבה של הסוכן. ניתן להציג אותו פעם אחת.</p><label>מפתח MCP<input class="ltr" readonly id="one-key" value="' +
          esc(out.key) +
          '"></label><div class="spacer">' +
          button("העתקה", "copy-key") +
          "</div>" +
          '<label>הוראות סוכן ומפתח חד־פעמי<textarea dir="ltr" readonly id="agent-prompt" rows="8">' +
          esc(prompt) + '</textarea></label>' +
          button("העתקת הוראות ומפתח", "copy-agent-prompt") +
          ' <a href="/static/skills/orbit-social/SKILL.md" download="SKILL.md">הורדת Skill ללא מפתח</a>',
      );
      render();
    },
  );
  const scope = sheet.querySelector('[name="persona_id"]');
  const role = sheet.querySelector('[name="role"]');
  function updateScope() {
    role.disabled = scope.value === "workspace";
    role.closest("label").hidden = role.disabled;
    sheet.querySelector("#workspace-grant").hidden = !role.disabled;
  }
  scope.onchange = updateScope;
  updateScope();
}
async function generate() {
  await Promise.all([
    all("/personas").then((v) => (people = v)),
    all("/profiles").then((v) => (profiles = v)),
  ]);
  const opts = profileOpts();
  if (!opts.length) return draftForm();
  form(
    "כתיבה עם AI",
    select("profile_id", "יעד לפרסום", opts) +
      select("provider", "ספק AI", providerOptions()) +
      "<label>" +
      fieldLabel("model", "מודל") +
      '<select name="model" aria-label="מודל" required></select></label><small class="meta model-note" role="status"></small>' +
      area("prompt", "הנחיות לכתיבה") +
      '<p class="meta">ההנחיות יישלחו לספק שנבחר. הטקסט ייפתח לעריכה ולאישור.</p>',
    async (v) => {
      if (!v.model) throw new Error("בחרו מודל זמין לפני יצירת הטיוטה.");
      const current = modalToken;
      const result =
        v.provider === "codex"
          ? await api("/llm/codex/generate", "POST", {
              model: v.model,
              prompt: v.prompt,
            })
          : await api("/llm/generate", "POST", {
              provider: v.provider,
              model: v.model,
              prompt: v.prompt,
            });
      if (current === modalToken)
        await draftForm({ profile_id: Number(v.profile_id) }, result.text);
    },
    "יצירת טקסט",
  );
  const f = sheet.querySelector("form");
  const target = f.elements.profile_id,
    provider = f.elements.provider,
    model = f.elements.model;
  const message = f.querySelector(".model-note");
  const preferred = () =>
    people.find(
      (p) =>
        p.id ===
        profiles.find((v) => v.id === Number(target.value))?.persona_id,
    );
  const apply = () => {
    const p = preferred();
    provider.value = providerOptions().some(([id]) => id === p?.llm_provider)
      ? p.llm_provider
      : "openrouter";
    loadModels(
      provider,
      model,
      provider.value === p?.llm_provider ? p?.llm_model : "",
      message,
    );
  };
  provider.onchange = () => loadModels(provider, model, "", message);
  target.onchange = apply;
  apply();
}

async function configureOpenRouter() {
  const state = await api("/llm/openrouter");
  form(
    "OpenRouter",
    routerStatusLine(state) +
      '<p class="sub">מפתח חדש ייבדק מול OpenRouter ויישמר מוצפן לסביבת העבודה.</p>' +
      input(
        "api_key",
        "מפתח OpenRouter",
        "password",
        "",
        true,
        'autocomplete="off" dir="ltr" spellcheck="false" maxlength="256"',
      ) +
      '<div class="actions">' +
      link("מפתחות ב־OpenRouter", "https://openrouter.ai/settings/keys") +
      (state.source === "workspace"
        ? button(
            "הסרת מפתח סביבת העבודה",
            "openrouter-delete",
            "",
            "danger small",
          )
        : "") +
      "</div>",
    (v) =>
      saved(
        api("/llm/openrouter", "PUT", { key: v.api_key }),
        "מפתח OpenRouter אומת ונשמר",
      ),
  );
}
async function configureGemini() {
  const state = await api("/llm/gemini");
  form(
    "Google Gemini",
    '<p class="sub">' +
      (state.configured
        ? "מפתח מוצפן מוגדר בסביבת העבודה. שמירת מפתח מעדכנת אותו."
        : "הזינו מפתח מ־Google AI Studio.") +
      "</p>" +
      input(
        "api_key",
        "מפתח Gemini",
        "password",
        "",
        true,
        'autocomplete="off" dir="ltr" spellcheck="false" maxlength="256"',
      ) +
      '<div class="actions">' +
      link("Google AI Studio", "https://aistudio.google.com/api-keys") +
      (state.configured
        ? button("הסרת מפתח", "gemini-delete", "", "danger small")
        : "") +
      "</div>",
    (v) =>
      saved(
        api("/llm/gemini", "PUT", { key: v.api_key }),
        "מפתח וקטלוג Gemini אומתו",
      ),
  );
}
async function action(act, id) {
  if (act.startsWith("desktop-")) return desktopAction(act, id);
  if (act.startsWith("execution-")) return executionAction(act, id);
  const r = rows.find((x) => String(x.id) === id),
    w = rows.find((x) => x.slug === id);
  switch (act) {
    case "nav":
      return navigate(id);
    case "menu": {
      const layout = document.querySelector(".layout"),
        open = layout.classList.toggle("show-nav");
      layout
        .querySelector(".mobile-nav")
        .setAttribute("aria-expanded", String(open));
      if (open) layout.querySelector(".sidebar nav button.on")?.focus();
      else layout.querySelector(".mobile-nav")?.focus();
      return;
    }
    case "refresh":
      if (tab === "events") {
        page = 0;
        eventCursors = [null];
      }
      return render();
    case "prev":
      page = Math.max(0, page - 1);
      return render();
    case "next":
      if (tab === "events") eventCursors[page + 1] = id;
      page++;
      return render();
    case "close":
      return close();
    case "new":
      return forms[id]();
    case "pause-schedule":
    case "resume-schedule":
      return saved(
        api(
          "/schedules/" +
            id +
            "/" +
            (act === "pause-schedule" ? "pause" : "resume"),
          "POST",
          {},
        ),
      );
    case "edit-relationship":
      return relationshipForm(r);
    case "delete-relationship":
      return confirmAction(
        "הסרת קשר",
        "להסיר את הקשר בין הפרופילים שנבחרו?",
        () => api("/relationships/" + id, "DELETE"),
        "הסרת קשר",
      );
    case "insight-edit":
      return insightForm(r);
    case "persona-edit":
      return personaForm(r);
    case "wiki-for":
      wikiId = Number(id);
      return navigate("wiki");
    case "draft-edit":
      return draftForm(r.body === undefined ? await api("/drafts/" + id) : r);
    case "read": {
      const detail = r.body === undefined ? await api("/drafts/" + id) : r;
      return modal(
        detail.title,
        '<div class="stack">' +
          status(detail.status) +
          '<p class="text-body">' +
          esc(detail.body) +
          "</p><div>" +
          link("לפרסום", detail.url) +
          "</div></div>",
      );
    }
    case "approve":
      return approve(r);
    case "cancel":
      return confirmAction(
        "ביטול הפרסום",
        "לבטל את הפרסום ״" + r.title + "״?",
        () => api("/drafts/" + id + "/cancel", "POST", {}),
        "ביטול הפרסום",
      );
    case "confirm-absent":
      return form(
        "החזרה לטיוטה לאחר בדיקה",
        "<p>בדקו את רשימת הפרסומים אצל הספק. לאחר התיעוד ניתן יהיה לערוך ולאשר תזמון חדש.</p>" +
          input(
            "evidence",
            "היכן ומתי בדקתם?",
            "text",
            "",
            true,
            'maxlength="180"',
          ),
        (v) =>
          saved(
            api("/drafts/" + id + "/confirm-absent", "POST", {
              ...v,
              revision: r.revision,
            }),
          ),
      );
    case "reconcile":
      return form(
        "תיעוד פרסום שבוצע",
        "<p>הדביקו קישור לפרסום הקיים לאחר בדיקה בחשבון היעד.</p>" +
          input("url", "כתובת הפרסום", "url"),
        (v) => saved(api("/drafts/" + id + "/complete", "POST", v)),
      );
    case "claim":
      return saved(
        api("/tasks/" + id + "/claim", "POST", {}),
        "המשימה הוקצתה לך",
      );
    case "finish":
      return form("סיום משימה", area("result", "תוצאה ואסמכתאות"), (v) =>
        saved(api("/tasks/" + id + "/complete", "POST", v)),
      );
    case "wiki-read":
      return modal(
        w.title,
        '<p class="text-body">' +
          esc(w.body) +
          '</p><p class="meta">מקור · ' +
          esc(w.source) +
          "</p>",
      );
    case "wiki-edit":
      return wikiForm(w);
    case "history": {
      const history = await all(
        "/personas/" + wikiId + "/wiki/" + encodeURIComponent(id) + "/history",
      );
      return modal(
        "גרסאות · " + w.title,
        '<div class="stack">' +
          history
            .map(
              (h) =>
                "<details><summary>גרסה " +
                esc(h.revision) +
                " · " +
                esc(date(h.updated_at)) +
                "</summary><strong>" +
                esc(h.title) +
                '</strong><p class="text-body">' +
                esc(h.body) +
                '</p><p class="meta">מקור · ' +
                esc(h.source) +
                "</p></details>",
            )
            .join("") +
          "</div>",
      );
    }
    case "connection":
      return connection(r);
    case "connect": {
      const c = await api("/connections/" + id + "/start", "POST", {});
      const url = safeUrl(c.url);
      if (!url || !url.startsWith("https://"))
        throw new Error("כתובת ההרשאה אינה תקינה");
      location.assign(url);
      return;
    }
    case "disconnect":
      return confirmAction(
        "ניתוק החיבור",
        "לנתק את הרשאת הפרופיל מהמערכת?",
        () => api("/connections/" + id + "/disconnect", "POST", {}),
        "ניתוק",
      );
    case "provider": {
      const p = providerRows.find((v) => v.provider === id);
      return form(
        "הגדרת אפליקציה · " + id,
        (p.configured
          ? '<p class="error">שמירת פרטי האפליקציה מחדש תחייב אישור מחודש לפרופילים המחוברים דרך ספק זה.</p>'
          : "") +
          '<p class="meta">כתובת החזרה שיש להגדיר אצל הספק</p><input class="ltr" aria-label="OAuth callback" readonly value="' +
          esc(p.callback_url) +
          '">' +
          input(
            "client_id",
            "Client ID",
            "text",
            "",
            true,
            'dir="ltr" autocomplete="off"',
          ) +
          input(
            "client_secret",
            "Client Secret",
            "password",
            "",
            true,
            'autocomplete="off"',
          ),
        (v) => saved(api("/providers/" + encodeURIComponent(id), "POST", v)),
      );
    }
    case "logout":
      await api("/logout", "POST", {});
      user = null;
      close();
      rows = [];
      profiles = [];
      people = [];
      page = 0;
      login();
      return;
    case "password":
      return form(
        "החלפת סיסמה",
        input(
          "current_password",
          "סיסמה נוכחית",
          "password",
          "",
          true,
          'autocomplete="current-password"',
        ) +
          input(
            "new_password",
            "סיסמה חדשה",
            "password",
            "",
            true,
            'minlength="12" autocomplete="new-password"',
          ),
        (v) => saved(api("/password", "POST", v)),
      );
    case "new-user":
      return form(
        "משתמש חדש",
        input("username", "שם משתמש") +
          input(
            "password",
            "סיסמה ראשונית",
            "password",
            "",
            true,
            'minlength="12" autocomplete="new-password"',
          ) +
          select("role", "הרשאת משתמש", [
            ["editor", "עריכה"],
            ["viewer", "צפייה"],
          ]),
        (v) => saved(api("/users", "POST", v)),
      );
    case "reset":
      return form(
        "איפוס סיסמת משתמש",
        input(
          "new_password",
          "סיסמה חדשה",
          "password",
          "",
          true,
          'minlength="12" autocomplete="new-password"',
        ),
        (v) => saved(api("/users/" + id + "/password", "POST", v)),
      );
    case "disable":
      return confirmAction(
        "השבתת משתמש",
        "הגישה למערכת תיסגר וכל החיבורים הפעילים של המשתמש יפקעו.",
        () => api("/users/" + id + "/disable", "POST", {}),
        "השבתה",
      );
    case "new-key":
      return newKey();
    case "copy-agent-prompt":
      await navigator.clipboard.writeText(sheet.querySelector("#agent-prompt").value);
      return note("הוראות החיבור והמפתח הועתקו");
    case "copy-key":
      await navigator.clipboard.writeText(
        document.querySelector("#one-key").value,
      );
      return note("המפתח הועתק");
    case "revoke":
      return confirmAction(
        "ביטול מפתח",
        "לבטל את ההרשאה של המפתח הזה?",
        () => api("/agent-keys/" + id + "/revoke", "POST", {}),
        "ביטול מפתח",
      );
    case "mcp-help":
      return modal("חיבור סוכן באמצעות MCP", keyHelp());
    case "generate":
      return generate();
    case "openrouter-config":
      return configureOpenRouter();
    case "openrouter-delete":
      return confirmAction(
        "הסרת מפתח OpenRouter",
        "להסיר את מפתח סביבת העבודה? אם הוגדר מפתח בשרת, המערכת תחזור להשתמש בו.",
        () => api("/llm/openrouter", "DELETE"),
        "הסרת מפתח",
      );
    case "gemini-config":
      return configureGemini();
    case "gemini-delete":
      return confirmAction(
        "הסרת מפתח Gemini",
        "להסיר את המפתח מסביבת העבודה?",
        () => api("/llm/gemini", "DELETE"),
        "הסרת מפתח",
      );
    case "copy-ssh":
      await navigator.clipboard.writeText(id);
      return note("פקודת SSH הועתקה");
    case "codex-tunnel":
      return codexLogin("tunnel");
    case "codex-cancel":
      await api("/llm/codex/cancel", "POST", {});
      return codexPanel();
    case "codex-status":
      return codexPanel();
    case "codex-login":
      return codexLogin();
    case "codex-refresh": {
      const state = await api("/llm/codex/status");
      if (
        !state.connected &&
        sheet.querySelector("#device-code, #orbit-callback")
      )
        return note("טרם התקבל אישור מהספק");
      return codexPanel(state);
    }
    case "codex-logout":
      return confirmAction(
        "ניתוק מנוי ChatGPT",
        "לנתק את הרשאת Codex לכתיבת טיוטות במערכת?",
        () => api("/llm/codex/logout", "POST", {}),
        "ניתוק המנוי",
      );
  }
}
document.addEventListener("click", async (e) => {
  const target = e.target.closest("[data-act]");
  if (!target) return;
  const { act, id = "" } = target.dataset;
  if (target.disabled) return;
  target.disabled = true;
  try {
    await action(act, id);
  } catch (error) {
    note(error.message);
  } finally {
    target.disabled = false;
  }
});
sheet.addEventListener("click", (e) => {
  if (e.target === sheet) {
    const b = sheet.getBoundingClientRect();
    if (
      e.clientX < b.left ||
      e.clientY < b.top ||
      e.clientX > b.right ||
      e.clientY > b.bottom
    )
      close();
  }
});
sheet.addEventListener("cancel", () => close());
window.addEventListener("hashchange", () => {
  close();
  if (user) render();
});
async function boot() {
  try {
    user = await api("/me");
    if (new URLSearchParams(location.search).get("next") === "hq") { location.replace("/hq"); return; }
    await render();
  } catch (e) {
    login();
    if (!e.message.includes("התחברות")) note(e.message);
  }
}
boot();

function insightCard(x) {
  const nums = [
    ["עוקבים בסוף התקופה", x.followers],
    ["צפיות", x.views],
    ["אינטראקציות", x.engagements],
  ].filter((pair) => pair[1] != null);
  return card(
    profileName(x.profile_id),
    x.period_start + " – " + x.period_end,
    '<div class="row spacer">' +
      nums
        .map(
          ([k, v]) =>
            '<span class="chip">' +
            esc(k) +
            " · " +
            esc(Number(v).toLocaleString("he-IL")) +
            "</span>",
        )
        .join("") +
      "</div>",
    link("מקור", x.source_url) +
      (canEdit() ? button("תיקון מדידה", "insight-edit", x.id, "small") : ""),
  );
}
async function insightForm(x = {}) {
  [profiles, people] = await Promise.all([all("/profiles"), all("/personas")]);
  if (!profiles.length) {
    modal(
      "נדרש פרופיל",
      empty(
        "globe",
        "הוסיפו פרופיל לפני תיעוד מדידה",
        "",
        go("לפרופילים", "profiles"),
      ),
    );
    return;
  }
  const today = new Date().toISOString().slice(0, 10);
  form(
    x.id ? "תיקון מדידה" : "הוספת מדידה",
    select(
      "profile_id",
      "פרופיל",
      x.id
        ? profileOpts().filter(([id]) => id === x.profile_id)
        : profileOpts(),
      x.profile_id,
    ) +
      input(
        "period_start",
        "תחילת תקופה",
        "date",
        x.period_start,
        true,
        'max="' + today + '" ' + (x.id ? "readonly" : ""),
      ) +
      input(
        "period_end",
        "סוף תקופה",
        "date",
        x.period_end,
        true,
        'max="' + today + '" ' + (x.id ? "readonly" : ""),
      ) +
      '<p class="meta">יש להזין מדד אחד לפחות. אפשר להשאיר מדד חסר ריק.</p>' +
      input(
        "followers",
        "עוקבים בסוף התקופה",
        "number",
        x.followers,
        false,
        'min="0" step="1"',
      ) +
      input(
        "views",
        "צפיות בתקופה",
        "number",
        x.views,
        false,
        'min="0" step="1"',
      ) +
      input(
        "engagements",
        "אינטראקציות בתקופה",
        "number",
        x.engagements,
        false,
        'min="0" step="1"',
      ) +
      input("source_url", "קישור לדוח המקור", "url", x.source_url),
    (v) => {
      for (const k of ["followers", "views", "engagements"])
        v[k] = v[k] === "" ? null : Number(v[k]);
      if ([v.followers, v.views, v.engagements].every((n) => n === null))
        throw new Error("יש להזין מדד אחד לפחות");
      return saved(
        api("/insights", "POST", {
          ...v,
          profile_id: Number(v.profile_id),
          ...(x.id ? { revision: x.revision } : {}),
        }),
      );
    },
  );
}

function scheduleCard(x) {
  const next = new Intl.DateTimeFormat("he-IL", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: x.timezone,
  }).format(new Date(x.next_run_at));
  return card(
    x.title,
    personName(x.persona_id) +
      " · " +
      tr[x.kind] +
      " · " +
      (x.frequency === "daily" ? "מדי יום" : "מדי שבוע"),
    '<p class="sub">' +
      (x.active ? "הפתיחה הבאה · " : "המועד שנשמר · ") +
      esc(next) +
      " · " +
      esc(x.timezone) +
      "</p>" +
      (x.brief ? '<p class="text-body">' + esc(x.brief) + "</p>" : ""),
    canEdit()
      ? button(
          x.active ? "השהיה" : "חידוש",
          x.active ? "pause-schedule" : "resume-schedule",
          x.id,
          "small",
        )
      : "",
    status(x.active ? "פעיל" : "מושהה"),
  );
}
function relationshipCard(x) {
  return card(
    profileName(x.source_profile_id) + " ↔ " + profileName(x.target_profile_id),
    x.kind === "shared_owner" ? "בעלות משותפת" : "קשר מערכתי",
    '<p class="text-body">' + esc(x.note) + "</p>",
    canEdit()
      ? button("עריכת קשר", "edit-relationship", x.id, "small") +
          button("הסרת קשר", "delete-relationship", x.id, "small danger")
      : "",
  );
}
async function relationshipForm(x = {}) {
  [profiles, people] = await Promise.all([all("/profiles"), all("/personas")]);
  if (profiles.length < 2) {
    return modal(
      "קשרים בין פרופילים",
      empty(
        "link",
        "יש להוסיף לפחות שני פרופילים כדי ליצור קשר",
        "",
        go("לפרופילים", "profiles"),
      ),
    );
  }
  const pair = x.id
    ? "<p>" +
      esc(profileName(x.source_profile_id)) +
      " ↔ " +
      esc(profileName(x.target_profile_id)) +
      "</p>"
    : select("source_profile_id", "פרופיל ראשון", profileOpts()) +
      select("target_profile_id", "פרופיל שני", profileOpts(), profiles[1].id);
  form(
    x.id ? "עריכת קשר" : "הוספת קשר",
    pair +
      select(
        "kind",
        "סוג הקשר",
        [
          ["shared_owner", "בעלות משותפת"],
          ["editorial", "קשר מערכתי"],
        ],
        x.kind,
      ) +
      area("note", "הערה", x.note, false),
    (v) => {
      if (x.id)
        return saved(
          api("/relationships/" + x.id, "PUT", {
            kind: v.kind,
            note: v.note,
            revision: x.revision,
          }),
        );
      if (v.source_profile_id === v.target_profile_id)
        throw new Error("יש לבחור שני פרופילים שונים");
      return saved(
        api("/relationships", "POST", {
          ...v,
          source_profile_id: Number(v.source_profile_id),
          target_profile_id: Number(v.target_profile_id),
        }),
      );
    },
  );
}

async function codexPanel(state) {
  if (!isAdmin()) return;
  const title = "חיבור מנוי ChatGPT";
  if (!state) {
    modal(title, '<p role="status">בודק את מצב החיבור…</p>');
    const current = modalToken;
    try {
      state = await api("/llm/codex/status");
    } catch (e) {
      if (current === modalToken)
        modal(title, '<p class="error">' + esc(e.message) + "</p>");
      return;
    }
    if (current !== modalToken) return;
  }
  const inline = document.querySelector("#settings-codex");
  if (inline) inline.innerHTML = codexStatusLine(state);
  if (!state.available) {
    modal(
      title,
      "<p>שירות Codex אינו זמין כרגע.</p>" +
        button("בדיקת מצב מחדש", "codex-refresh", ""),
    );
    return;
  }
  if (!state.connected) {
    modal(
      title,
      '<div class="stack"><strong>המנוי אינו מחובר</strong><p class="sub">אפשר לבחור קוד מכשיר או OAuth בדפדפן עם מנהרה.</p><div class="actions">' +
        button("התחברות עם ChatGPT", "codex-login", "", "small") +
        button("OAuth דרך מנהרה", "codex-tunnel", "", "primary", "link") +
        (state.pending ? button("ביטול ניסיון החיבור", "codex-cancel") : "") +
        "</div></div>",
    );
    return;
  }
  modal(
    title,
    '<div class="stack"><div><strong>מנוי ChatGPT מחובר</strong>' +
      codexIdentity(state) +
      '</div><div class="actions">' +
      button("רענון מצב", "codex-refresh") +
      button("ניתוק המנוי", "codex-logout", "", "danger") +
      "</div></div>",
  );
}
async function codexLogin(mode = "device") {
  const current = modalToken;
  const result = await api("/llm/codex/login", "POST", { mode });
  if (current !== modalToken) return;
  const url = new URL(result.verification_url);
  if (url.origin !== "https://auth.openai.com")
    throw new Error("כתובת אימות לא תקינה");
  if (mode === "tunnel") {
    const command =
      "ssh -p 5545 -o ExitOnForwardFailure=yes -N -L 127.0.0.1:1455:127.0.0.1:31455 YOUR_SSH_USER@orbit.example.com";
    form(
      "חיבור OAuth דרך מנהרה",
      "<p>החליפו את YOUR_SSH_USER בשם המשתמש שלכם בשרת. הפעילו את המנהרה מהמחשב שבו ייפתח הדפדפן, ואז אשרו אצל OpenAI.</p>" +
        '<pre dir="ltr" class="tunnel-command">' +
        esc(command) +
        '</pre><div class="actions">' +
        button("העתקת פקודת SSH", "copy-ssh", command, "small") +
        link("פתיחת אימות OpenAI", url.href) +
        button("בדיקת מצב החיבור", "codex-refresh") +
        button("ביטול ניסיון החיבור", "codex-cancel") +
        '</div><p class="meta">אם הדפדפן נעצר ב־localhost לאחר האישור, הדביקו כאן את כתובת החזרה המלאה משורת הכתובת.</p>' +
        input(
          "url",
          "כתובת חזרה מ־OpenAI",
          "url",
          "",
          true,
          'id="orbit-callback" dir="ltr" maxlength="10000" autocomplete="off" placeholder="http://localhost:1455/auth/callback?…"',
        ),
      async (v) => {
        await api("/llm/codex/callback", "POST", v);
        note("כתובת החזרה התקבלה. בודקים את החיבור.");
        await codexPanel();
      },
      "שליחת כתובת החזרה",
    );
    return;
  }
  modal(
    "אישור החיבור אצל OpenAI",
    '<div class="stack"><p>פתחו את אתר האימות, הזינו את הקוד ואשרו את החיבור. בסיום חזרו לכאן לבדיקת המצב.</p><label>קוד מכשיר<input class="ltr" aria-label="קוד מכשיר" id="device-code" readonly value="' +
      esc(result.user_code) +
      '"></label><div class="actions">' +
      link("פתיחת אתר האימות", url.href) +
      button("בדיקת מצב החיבור", "codex-refresh") +
      button("ביטול ניסיון החיבור", "codex-cancel") +
      "</div></div>",
  );
}
