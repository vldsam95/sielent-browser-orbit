"use strict";
const inEnglish = localStorage.getItem("orbit.hq.language") !== "he";
const L = (he, en) => (inEnglish ? en : he);
document.documentElement.lang = inEnglish ? "en" : "he";
document.documentElement.dir = inEnglish ? "ltr" : "rtl";
const languageButton = document.getElementById("language");
languageButton.textContent = inEnglish ? "עברית" : "English";
languageButton.onclick = () => {
  localStorage.setItem("orbit.hq.language", inEnglish ? "he" : "en");
  location.reload();
};
if (inEnglish) {
  document.querySelector(".skip").textContent = "Skip to content";
  document.getElementById("nav").setAttribute("aria-label", "Navigation");
  for (const [id, text] of Object.entries({
    refresh: "Refresh",
    cancel: "Close",
    location: "Control center",
    view: "Loading…",
    save: "Save",
  }))
    document.getElementById(id).textContent = text;
}

const $ = (id) => document.getElementById(id);
const path = location.pathname.split("/"),
  pid = Number(path[2]) || null,
  scoped = path[1] === "p";
const base = "/api/v2/personas/",
  current = base + pid;
let data,
  offset = 0,
  generation = 0;
const pages = {
  home: L("סקירה", "Overview"),
  personas: L("פרסונות", "Personas"),
  tasks: L("תור עבודה", "Work queue"),
  calendar: L("לוח זמנים", "Calendar"),
  assets: L("נכסים", "Assets"),
  inbox: L("דואר קהל", "Audience inbox"),
  drafts: L("טיוטות", "Drafts"),
  wiki: L("ידע והנחיות", "Knowledge and guidance"),
  activity: L("יומן פעילות", "Activity log"),
  settings: L("הגדרות", "Settings"),
};
const words = {
  brand: L("מותג", "Brand"),
  creator: L("יוצר", "Creator"),
  ai: L("דמות AI", "AI character"),
  open: L("פנויה", "Open"),
  claimed: L("בטיפול", "Claimed"),
  done: L("הושלמה", "Completed"),
  content: L("תוכן", "Content"),
  reply: L("מענה", "Reply"),
  monitor: L("סקירה", "Monitoring"),
  draft: L("טיוטה", "Draft"),
  published: L("פורסם", "Published"),
  uncertain: L("דורש בירור", "Needs review"),
  daily: L("יומי", "Daily"),
  weekly: L("שבועי", "Weekly"),
  complete: L("מלאה", "Complete"),
  partial: L("חלקית", "Partial"),
  blocked: L("חסומה", "Blocked"),
  scheduled: L("מתוזמנת", "Scheduled"),
  manual: L("ידני", "Manual"),
  failed: L("נכשל", "Failed"),
};
const t = (x) => words[x] || x;
const fmt = (v) =>
  v
    ? new Intl.DateTimeFormat(inEnglish ? "en-GB" : "he-IL", {
        dateStyle: "short",
        timeStyle: "short",
        timeZone: "Asia/Jerusalem",
      }).format(new Date(v))
    : L("טרם דווח", "No report yet");
const el = (tag, txt, cls) => {
  const n = document.createElement(tag);
  if (txt != null) n.textContent = txt;
  if (cls) n.className = cls;
  return n;
};
function link(txt, url, cls) {
  const a = el("a", txt, cls);
  a.href = url;
  return a;
}
function btn(txt, fn, cls) {
  const b = el("button", txt, cls);
  b.type = "button";
  b.addEventListener("click", fn);
  return b;
}
function box(parent, title) {
  const n = el("section", null, "panel");
  n.append(el("h2", title));
  parent.append(n);
  return n;
}
function row(parent, title, detail = "") {
  const r = el("article", null, "item");
  r.append(el("strong", title));
  if (detail) r.append(el("p", detail, "muted"));
  parent.append(r);
  return r;
}
function empty(n, txt) {
  n.append(el("p", txt, "muted"));
}
function actions(n, ...children) {
  const a = el("div", null, "actions");
  a.append(...children);
  n.append(a);
}
function name(id) {
  return (
    data.personas.find((x) => x.id === id)?.name ||
    L("פרסונה ", "Persona ") + id
  );
}
function assetName(id) {
  return (
    data.assets.find((x) => x.id === id)?.handle || L("נכס ", "Asset ") + id
  );
}
function field(key, label, type = "text", opts = {}) {
  return { key, label, type, ...opts };
}
const kinds = [
  ["content", L("תוכן", "Content")],
  ["monitor", L("סקירה", "Monitoring")],
  ["reply", L("מענה", "Reply")],
];
const profileField = () =>
  field("profile_id", L("נכס", "Asset"), "select", {
    options: data.assets.map((a) => [a.id, a.handle]),
  });
async function api(url, method = "GET", payload) {
  const options = {
    method,
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    cache: "no-store",
  };
  if (payload !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  const res = await fetch(url, options);
  if (!res.ok) {
    const msg = await res.json().catch(() => ({}));
    const e = new Error(msg.detail || L("שגיאה ", "Error ") + res.status);
    e.status = res.status;
    throw e;
  }
  return res.json();
}
function modal(title, fields, submit) {
  const f = $("form"),
    area = $("fields");
  area.replaceChildren();
  $("formTitle").textContent = title;
  $("error").textContent = "";
  $("save").hidden = false;
  $("save").textContent = L("שמירה", "Save");
  $("save").disabled = false;
  for (const spec of fields) {
    const l = el("label", spec.label);
    let i;
    if (spec.type === "select") {
      i = el("select");
      for (const [v, n] of spec.options) {
        const o = el("option", n);
        o.value = v;
        i.append(o);
      }
    } else {
      i = el(spec.type === "textarea" ? "textarea" : "input");
      if (i.tagName === "INPUT") i.type = spec.type;
    }
    i.name = spec.key;
    i.required = !spec.optional;
    i.autocomplete = "off";
    if (spec.value != null) i.value = spec.value;
    if (spec.max) i.maxLength = spec.max;
    l.append(i);
    area.append(l);
  }
  f.onsubmit = async (e) => {
    e.preventDefault();
    $("save").disabled = true;
    $("error").textContent = "";
    try {
      const result = await submit(Object.fromEntries(new FormData(f)));
      if (result) {
        area.replaceChildren(
          el("p", result.caption),
          el("output", result.value),
        );
        $("save").hidden = true;
      } else {
        $("dialog").close();
        await load();
      }
    } catch (err) {
      $("error").textContent = err.message;
    } finally {
      $("save").disabled = false;
    }
  };
  if (!$("dialog").open) $("dialog").showModal();
}
$("cancel").onclick = () => $("dialog").close();
$("dialog").addEventListener("close", () => $("fields").replaceChildren());
function addPersona() {
  modal(
    L("פרסונה חדשה", "New persona"),
    [
      field("name", L("שם", "Name")),
      field("kind", L("סוג", "Type"), "select", {
        options: [
          ["brand", L("מותג", "Brand")],
          ["creator", L("יוצר", "Creator")],
          ["ai", L("דמות AI", "AI character")],
        ],
      }),
      field("niche", L("תחום", "Focus"), "text", { optional: true }),
      field("brief", L("מטרות והקשר", "Goals and context"), "textarea", {
        optional: true,
      }),
    ],
    async (v) => {
      const x = await api("/api/personas", "POST", v);
      location.assign("/personas/" + x.id);
    },
  );
}
function taskForm(schedule = false) {
  const fs = [
    field("title", L("שם המשימה", "Task title")),
    field("kind", L("סוג", "Type"), "select", { options: kinds }),
    field(
      "brief",
      L("הקשר ותוצר נדרש", "Context and required outcome"),
      "textarea",
      { optional: true },
    ),
  ];
  if (!schedule)
    fs.push(
      field("profile_id", L("נכס", "Asset"), "select", {
        options: [
          ["", L("משימה כללית", "General task")],
          ...data.assets.map((a) => [a.id, a.handle]),
        ],
        optional: true,
      }),
      field(
        "due_at",
        L("מועד יעד לפי השעון במכשיר", "Due date in device time"),
        "datetime-local",
        {
          optional: true,
        },
      ),
      field("priority", L("עדיפות", "Priority"), "select", {
        value: 1,
        options: [
          [0, L("נמוכה", "Low")],
          [1, L("רגילה", "Normal")],
          [2, L("גבוהה", "High")],
          [3, L("דחופה", "Urgent")],
        ],
      }),
    );
  if (schedule)
    fs.push(
      field("frequency", L("חזרה", "Repeat"), "select", {
        options: [
          ["daily", L("יומית", "Daily")],
          ["weekly", L("שבועית", "Weekly")],
        ],
      }),
      field(
        "first",
        L("מועד ראשון לפי השעון במכשיר", "First occurrence in device time"),
        "datetime-local",
      ),
      field("timezone", L("אזור זמן לחזרות", "Recurrence time zone"), "text", {
        value: Intl.DateTimeFormat().resolvedOptions().timeZone,
      }),
    );
  modal(
    schedule
      ? L("תזמון עבודה פנימית", "Schedule internal work")
      : L("משימה חדשה", "New task"),
    fs,
    async (v) => {
      if (schedule) {
        v.next_run_at = new Date(v.first).toISOString();
        delete v.first;
      }
      if (schedule)
        await api("/api/schedules", "POST", { ...v, persona_id: pid });
      else
        await api(current + "/tasks", "POST", {
          ...v,
          profile_id: Number(v.profile_id) || null,
          due_at: v.due_at ? new Date(v.due_at).toISOString() : null,
          priority: Number(v.priority),
        });
    },
  );
}
function newAsset() {
  modal(
    L("הוספת נכס", "Add asset"),
    [
      field(
        "platform",
        L(
          "פלטפורמה באנגלית, למשל instagram",
          "Platform identifier, e.g. instagram",
        ),
      ),
      field("handle", L("שם החשבון", "Account name")),
      field("url", L("כתובת HTTPS", "HTTPS URL"), "url", { optional: true }),
    ],
    async (v) => {
      if (v.url) {
        const u = new URL(v.url);
        u.search = "";
        u.hash = "";
        v.url = u.href;
      }
      await api("/api/profiles", "POST", { ...v, persona_id: pid });
    },
  );
}
function wikiForm(old) {
  modal(
    old
      ? L("עריכת עמוד", "Edit page")
      : L("עמוד ידע חדש", "New knowledge page"),
    [
      ...(old
        ? []
        : [
            field(
              "slug",
              L(
                "מזהה באנגלית, מספרים ומקפים",
                "Identifier using letters, numbers and hyphens",
              ),
            ),
          ]),
      field("title", L("כותרת", "Title"), "text", { value: old?.title }),
      field("body", L("תוכן", "Content"), "textarea", { value: old?.body }),
      field("source", L("מקור", "Source"), "text", { value: old?.source }),
    ],
    async (v) => {
      const slug = old?.slug || v.slug;
      delete v.slug;
      await api(
        (pid ? current : "/api/v2") + "/wiki/" + encodeURIComponent(slug),
        "PUT",
        { ...v, revision: old?.revision || 0 },
      );
    },
  );
}
function newDraft() {
  const key = crypto.randomUUID();
  modal(
    L("טיוטה חדשה", "New draft"),
    [
      profileField(),
      field("title", L("כותרת", "Title")),
      field("body", L("תוכן", "Content"), "textarea"),
    ],
    async (v) => {
      await api(current + "/drafts", "POST", {
        ...v,
        profile_id: Number(v.profile_id),
        request_key: key,
      });
    },
  );
}
function scan() {
  modal(
    L("תיעוד בדיקת תיבה", "Record inbox scan"),
    [
      profileField(),
      field("coverage", L("מה נבדק", "Coverage"), "select", {
        options: [
          ["partial", L("חלק מהתיבה", "Part of the inbox")],
          ["complete", L("כל התיבה", "Entire inbox")],
          ["blocked", L("הגישה הייתה חסומה", "Access was blocked")],
        ],
      }),
    ],
    async (v) => {
      await api(current + "/scans", "POST", {
        ...v,
        profile_id: Number(v.profile_id),
      });
    },
  );
}
function observation() {
  modal(
    L("תיעוד פנייה שנצפתה", "Record observed message"),
    [
      profileField(),
      field(
        "source_ref",
        L("מזהה קבוע של הפנייה אצל המקור", "Stable source item ID"),
      ),
      field("url", L("קישור למקור", "Source link"), "url"),
      field(
        "excerpt",
        L("תקציר ללא מידע רגיש", "Summary without sensitive information"),
        "textarea",
        { max: 600 },
      ),
    ],
    async (v) => {
      await api(current + "/observations", "POST", {
        ...v,
        profile_id: Number(v.profile_id),
      });
    },
  );
}
function mutate(title, url) {
  modal(title, [], async () => {
    await api(url, "POST", {});
  });
}
function coverage(a) {
  if (!a.checked_at) return L("טרם נבדק", "Never checked");
  return (
    (a.coverage === "complete" &&
    Date.parse(data.as_of) - Date.parse(a.checked_at) < 86400000
      ? L("בדיקה מלאה ועדכנית", "Complete and current")
      : L("הכיסוי אינו מלא או עדכני", "Coverage is partial or stale")) +
    " · " +
    fmt(a.checked_at)
  );
}
function list(n, items, draw, none) {
  if (!items.length) empty(n, none);
  else for (const i of items) draw(i);
}
function personaTable(parent) {
  const n = box(parent, L("פרסונות", "Personas"));
  if (!scoped)
    actions(n, btn(L("פרסונה חדשה", "New persona"), addPersona, "primary"));
  if (!data.personas.length) {
    empty(n, L("עדיין אין פרסונות בעמוד הזה.", "No personas on this page."));
    return;
  }
  const s = el("div", null, "scroll"),
    tb = el("table"),
    head = el("tr");
  for (const x of [
    L("פרסונה", "Persona"),
    L("נכסים", "Assets"),
    L("משימות פנויות", "Available tasks"),
    "SIELENT",
  ])
    head.append(el("th", x));
  const th = el("thead");
  th.append(head);
  tb.append(th);
  const body = el("tbody");
  for (const p of data.personas) {
    const tr = el("tr"),
      first = el("td");
    first.append(link(p.name, "/personas/" + p.id));
    tr.append(
      first,
      el("td", p.asset_count),
      el("td", p.ready),
      el("td", p.browser_id ? L("משויך", "Linked") : L("טרם שויך", "Unlinked")),
    );
    body.append(tr);
  }
  tb.append(body);
  s.append(tb);
  n.append(s);
}
function taskList(parent, items) {
  const n = box(parent, L("תור עבודה", "Work queue"));
  if (pid && !scoped)
    actions(
      n,
      btn(L("משימה חדשה", "New task"), () => taskForm(), "primary"),
    );
  list(
    n,
    items,
    (x) => {
      const r = row(
        n,
        x.title,
        [name(x.persona_id), t(x.kind), t(x.status)].join(" · "),
      );
      if (x.profile_id) r.append(el("small", assetName(x.profile_id)));
      if (x.due_at)
        r.append(el("p", L("מועד יעד · ", "Due \u00b7 ") + fmt(x.due_at)));
      if (x.brief) r.append(el("p", x.brief));
      if (x.result) r.append(el("p", x.result));
      if (!pid) {
        r.append(
          link(
            L("לסביבת הפרסונה", "Open persona workspace"),
            "/personas/" + x.persona_id + "#tasks",
          ),
        );
        return;
      }
      if (x.blocked_reason) {
        r.append(
          el(
            "p",
            L("חסומה · ", "Blocked \u00b7 ") + x.blocked_reason,
            "problem",
          ),
        );
        if (!scoped)
          actions(
            r,
            btn(L("שחרור חסימה", "Unblock"), () =>
              mutate(
                L("לשחרר את המשימה?", "Unblock this task?"),
                current + "/tasks/" + x.id + "/unblock",
              ),
            ),
          );
        return;
      }
      if (x.status !== "done") {
        const b = btn(L("לקיחת משימה", "Claim task"), () =>
          mutate(
            L("לקחת את המשימה לטיפול?", "Claim this task?"),
            current + "/tasks/" + x.id + "/claim",
          ),
        );
        actions(r, b);
        if (x.status === "claimed")
          actions(
            r,
            btn(L("דיווח חסימה", "Report blocker"), () =>
              modal(
                L("חסימת משימה", "Block task"),
                [field("reason", L("סיבה", "Reason"), "textarea")],
                async (v) => {
                  await api(current + "/tasks/" + x.id + "/block", "POST", v);
                },
              ),
            ),
            btn(L("שמירת תוצאה", "Save result"), () =>
              modal(
                L("סיום משימה", "Complete task"),
                [
                  field(
                    "result",
                    L("תוצאה ומקור", "Result and source"),
                    "textarea",
                  ),
                ],
                async (v) => {
                  await api(
                    current + "/tasks/" + x.id + "/complete",
                    "POST",
                    v,
                  );
                },
              ),
            ),
          );
      }
    },
    L("אין משימות בעמוד הזה.", "No tasks on this page."),
  );
}
function assets(parent) {
  const n = box(parent, L("נכסים", "Assets"));
  if (pid && !scoped) actions(n, btn(L("הוספת נכס", "Add asset"), newAsset));
  list(
    n,
    data.assets,
    (a) => {
      const r = row(n, a.handle, t(a.platform) + " · " + name(a.persona_id));
      r.append(
        el("p", L("בדיקת תיבה · ", "Inbox check \u00b7 ") + coverage(a)),
      );
      if (pid && !scoped)
        actions(
          r,
          pauseButton(current + "/assets/" + a.id + "/pause", a.hub_paused),
        );
      if (a.url && scoped) r.append(link(L("פתיחת הנכס", "Open asset"), a.url));
      else if (a.url) r.append(el("small", a.url));
    },
    L("עדיין לא נרשמו נכסים בעמוד הזה.", "No assets registered on this page."),
  );
}
function inbox(parent) {
  const n = box(parent, L("דואר קהל", "Audience inbox"));
  if (pid && data.assets.length)
    actions(
      n,
      btn(L("תיעוד פנייה", "Record message"), observation, "primary"),
      btn(L("תיעוד בדיקה", "Record scan"), scan),
    );
  list(
    n,
    data.inbox,
    (x) => {
      const r = row(
        n,
        x.excerpt,
        assetName(x.profile_id) +
          " · " +
          fmt(x.observed_at) +
          " · " +
          (x.resolved_at ? L("טופלה", "Resolved") : L("פתוחה", "Open")),
      );
      if (pid && !x.resolved_at)
        actions(
          r,
          btn(L("סימון כטופלה", "Mark resolved"), () =>
            mutate(
              L("לסמן את הפנייה כטופלה?", "Mark this message as resolved?"),
              current + "/observations/" + x.id + "/resolve",
            ),
          ),
        );
    },
    L(
      "אין פניות מתועדות בעמוד הזה. מצב התיבה תלוי בכיסוי הבדיקה של כל נכס.",
      "No messages recorded on this page. Inbox coverage depends on the latest scan for each asset.",
    ),
  );
  assets(parent);
}
function wiki(parent) {
  const n = box(
    parent,
    pid
      ? L("ידע של הפרסונה", "Persona knowledge")
      : L("ידע גלובלי", "Global knowledge"),
  );
  actions(
    n,
    btn(L("עמוד חדש", "New page"), () => wikiForm(), "primary"),
  );
  list(
    n,
    pid ? data.wiki : data.global_wiki,
    (x) => {
      const r = row(
        n,
        x.title,
        L("גרסה ", "Revision ") + x.revision + " · " + fmt(x.updated_at),
      );
      r.append(
        el("p", x.body),
        el("small", L("מקור · ", "Source \u00b7 ") + x.source),
      );
      actions(
        r,
        btn(L("עריכה", "Edit"), () => wikiForm(x)),
      );
    },
    L("עדיין אין עמודי ידע.", "No knowledge pages yet."),
  );
}
function calendar(parent) {
  const n = box(parent, L("מועדים קרובים", "Upcoming work"));
  if (pid && !scoped)
    actions(
      n,
      btn(
        L("תזמון חוזר", "Recurring schedule"),
        () => taskForm(true),
        "primary",
      ),
    );
  list(
    n,
    data.schedules,
    (x) => {
      const r = row(
        n,
        x.title,
        (x.active ? L("פעיל", "Active") : L("מושהה", "Paused")) +
          " · " +
          fmt(x.next_run_at) +
          " · " +
          t(x.frequency) +
          " · " +
          x.timezone,
      );
      if (pid && !scoped)
        actions(
          r,
          btn(x.active ? L("השהיה", "Pause") : L("הפעלה", "Resume"), () =>
            mutate(
              L("לשנות את התזמון?", "Change this schedule?"),
              "/api/schedules/" + x.id + (x.active ? "/pause" : "/resume"),
            ),
          ),
        );
    },
    L(
      "אין משימות חוזרות פעילות בעמוד הזה.",
      "No active recurring tasks on this page.",
    ),
  );
  for (const x of data.drafts.filter((x) => x.scheduled_at))
    row(n, x.title, fmt(x.scheduled_at) + " · " + t(x.status));
}
function drafts(parent) {
  const n = box(parent, L("טיוטות ופרסומים", "Drafts and publications"));
  if (pid && data.assets.length)
    actions(n, btn(L("טיוטה חדשה", "New draft"), newDraft, "primary"));
  list(
    n,
    data.drafts,
    (x) => {
      const r = row(
        n,
        x.title,
        assetName(x.profile_id) +
          " · " +
          t(x.status) +
          L(" · גרסה ", " \u00b7 revision ") +
          x.revision +
          (x.reviewed
            ? L(" · נבדקה על ידי הבעלים", " \u00b7 reviewed by owner")
            : ""),
      );
      if (pid)
        actions(
          r,
          btn(L("קריאת הטיוטה", "Read draft"), async () => {
            try {
              const d = await api(current + "/drafts/" + x.id);
              modal(
                L("טיוטה · ", "Draft \u00b7 ") + d.title,
                [],
                async () => {},
              );
              $("fields").append(el("p", d.body));
              $("save").hidden = true;
              if (!scoped && d.status === "draft" && !x.reviewed) {
                $("save").hidden = false;
                $("save").textContent = L(
                  "אישור עריכה בלבד",
                  "Approve editorial content only",
                );
                $("form").onsubmit = async (e) => {
                  e.preventDefault();
                  try {
                    await api(current + "/drafts/" + x.id + "/review", "POST", {
                      revision: d.revision,
                    });
                    $("dialog").close();
                    await load();
                  } catch (err) {
                    $("error").textContent = err.message;
                  }
                };
              }
            } catch (err) {
              $("notice").textContent = err.message;
            }
          }),
        );
      else
        r.append(
          link(L("לבדיקה", "Review"), "/personas/" + x.persona_id + "#drafts"),
        );
    },
    L("אין טיוטות בעמוד הזה.", "No drafts on this page."),
  );
}
function pauseButton(url, paused) {
  return btn(
    paused
      ? L("חידוש לקיחת משימות", "Resume task claims")
      : L("השהיית לקיחת משימות", "Pause task claims"),
    () =>
      modal(
        paused
          ? L("לחדש לקיחת משימות?", "Resume task claims?")
          : L("לעצור לקיחת משימות חדשות?", "Pause new task claims?"),
        [],
        async () => {
          await api(url, "PUT", { paused: !paused });
        },
      ),
  );
}
function settings(parent) {
  const n = box(parent, L("סביבת העבודה", "Workspace"));
  const paused = pid ? data.personas[0].hub_paused : data.paused;
  row(
    n,
    L("לקיחת משימות", "Task claims"),
    data.paused || paused ? L("מושהית", "Paused") : L("פעילה", "Active"),
  );
  if (!scoped)
    actions(n, pauseButton(pid ? current + "/pause" : "/api/v2/pause", paused));
  row(
    n,
    L("שליחה חיצונית אוטומטית", "Automatic external dispatch"),
    data.external_dispatch === "disabled"
      ? L("כבויה", "Disabled")
      : L("מצב מורשת", "Legacy mode"),
  );
  if (!pid) {
    row(
      n,
      L("מתזמן", "Scheduler"),
      data.worker
        ? (data.worker.healthy
            ? L("פעיל · ", "Healthy \u00b7 ")
            : L("דיווח ישן · ", "Stale report \u00b7 ")) +
            fmt(data.worker.last_tick)
        : L("טרם התקבל דיווח", "No report received"),
    );
    actions(
      n,
      link(
        L("ניהול מפתחות והגדרות מתקדמות", "Manage keys and advanced settings"),
        "/studio",
        "button",
      ),
    );
    return;
  }
  const p = data.personas[0];
  row(
    n,
    L("שיוך SIELENT", "SIELENT Browser binding"),
    p.browser_id || L("טרם שויך", "Unlinked"),
  );
  row(n, L("דיווח מהמכשיר", "Device report"), fmt(p.last_heartbeat));
  if (!scoped) {
    actions(
      n,
      btn(L("שיוך לפי מזהה SIELENT", "Bind SIELENT Browser by ID"), () =>
        modal(
          L("שיוך SIELENT", "SIELENT Browser binding"),
          [
            field(
              "browser_id",
              L("מזהה מהפקודה sielent.exe persona list", "Persona ID from sielent.exe persona list"),
            ),
          ],
          async (v) => {
            await api(current + "/binding", "POST", v);
          },
        ),
      ),
      btn(L("קוד כניסה לפרסונה", "Persona enrollment code"), () =>
        modal(L("הפקת קוד חד־פעמי", "Issue one-time code"), [], async () => {
          const res = await api(current + "/enroll", "POST", {});
          return {
            caption: L(
              "יש להזין בסביבת הפרסונה בתוך חמש דקות. הקוד תקף פעם אחת.",
              "Enter in the persona workspace within five minutes. The code can be used once.",
            ),
            value: res.code,
          };
        }),
      ),
      btn(L("ביטול כל הגישות לפרסונה", "Revoke persona sessions"), () =>
        mutate(
          L(
            "לבטל את כל קודי הכניסה והחיבורים של הפרסונה?",
            "Revoke all enrollment codes and sessions for this persona?",
          ),
          current + "/revoke",
        ),
      ),
    );
    if (p.browser_id) {
      const r = row(
        n,
        L(
          "פתיחת סביבת הפרסונה ממחשב Windows",
          "Open persona workspace from Windows",
        ),
      );
      r.append(
        el(
          "code",
          '& "$env:LOCALAPPDATA\\Programs\\SielentBrowser-1.3.0\\sielent.exe" browser launch --persona ' +
            p.browser_id.replaceAll("-", "") +
            " --control false --url " +
            location.origin +
            "/p/" +
            pid,
        ),
      );
    }
  }
}
function show() {
  const page = Object.hasOwn(pages, location.hash.slice(1))
      ? location.hash.slice(1)
      : "home",
    v = $("view");
  v.replaceChildren();
  const nav = $("nav");
  nav.replaceChildren();
  $("tools").replaceChildren();
  for (const [key, label] of Object.entries(pages)) {
    if (pid && key === "personas") continue;
    const a = link(label, "#" + key);
    if (page === key) a.setAttribute("aria-current", "page");
    nav.append(a);
  }
  if (pid)
    $("tools").append(
      btn(L("העתקת הקשר", "Copy context"), async () => {
        try {
          await navigator.clipboard.writeText(
            JSON.stringify(
              { persona: data.personas[0], wiki: data.wiki, tasks: data.tasks },
              null,
              2,
            ),
          );
          $("notice").textContent = L("ההקשר הועתק", "Context copied");
        } catch {
          modal(L("העתקת הקשר", "Copy context"), [], async () => {});
          $("fields").append(
            el(
              "pre",
              JSON.stringify(
                {
                  persona: data.personas[0],
                  wiki: data.wiki,
                  tasks: data.tasks,
                },
                null,
                2,
              ),
            ),
          );
          $("save").hidden = true;
        }
      }),
    );
  if (!scoped) {
    if (pid) $("tools").append(link(L("חזרה ל־HQ", "Return to HQ"), "/hq"));
    else
      $("tools").append(
        link(
          L("תדריך לסוכן", "Agent brief"),
          "/hq/agent-brief?format=markdown",
        ),
      );
  }
  const p = pid ? data.personas[0] : null;
  $("location").textContent = scoped
    ? L("סביבת פרסונה", "Persona workspace")
    : pid
      ? L("ניהול פרסונה", "Persona administration")
      : L("מרכז שליטה", "Control center");
  v.append(
    el(
      "h1",
      page === "home"
        ? p
          ? p.name
          : L("מרכז השליטה", "Control center")
        : pages[page],
    ),
    el(
      "small",
      L("מעודכן ל־", "Updated ") +
        fmt(data.as_of) +
        L(" · שעון ירושלים", " \u00b7 Jerusalem time"),
    ),
  );
  document.title = (p ? p.name + " · " : "") + pages[page] + " · ORBIT";
  if (page === "home") {
    if (p && p.brief) v.append(el("p", p.brief));
    const counts = el("div", null, "counts");
    for (const [key, label, num] of [
      [
        "tasks",
        L("משימות פנויות", "Available tasks"),
        data.totals.ready,
      ],
      [
        "inbox",
        L("פניות פתוחות שתועדו", "Recorded open messages"),
        data.totals.observed_open,
      ],
      [
        "drafts",
        L("דורשות בירור", "Need review"),
        data.totals.review,
      ],
    ]) {
      const a = link(label, "#" + key, "metric");
      a.prepend(el("strong", num));
      counts.append(a);
    }
    v.append(counts);
    if (!pid) personaTable(v);
    taskList(v, data.tasks.filter((x) => x.status !== "done").slice(0, 5));
    if (pid) assets(v);
  } else if (page === "personas" && !pid) personaTable(v);
  else if (page === "tasks") taskList(v, data.tasks);
  else if (page === "calendar") calendar(v);
  else if (page === "assets") assets(v);
  else if (page === "inbox") inbox(v);
  else if (page === "drafts") drafts(v);
  else if (page === "wiki") wiki(v);
  else if (page === "settings") settings(v);
  else if (page === "activity") {
    const n = box(v, L("פעולות שנרשמו", "Recorded actions"));
    list(
      n,
      data.activity,
      (x) =>
        row(
          n,
          x.kind,
          name(x.persona_id) + " · " + fmt(x.created_at) + " · " + x.author,
        ),
      L("אין עדיין פעילות.", "No activity yet."),
    );
  }
  const f = el("footer", null, "actions");
  if (offset > 0)
    f.append(
      btn(L("העמוד הקודם", "Previous page"), () => {
        offset -= 50;
        load();
      }),
    );
  if (Object.values(data).some((x) => Array.isArray(x) && x.length === 50))
    f.append(
      btn(L("העמוד הבא", "Next page"), () => {
        offset += 50;
        load();
      }),
    );
  v.append(f);
}
async function load() {
  const g = ++generation;
  try {
    const result = await api(
      (pid ? (scoped ? "/api/v2/scoped/" + pid : current) : "/api/v2/hq") +
        "?limit=50&offset=" +
        offset,
    );
    if (g !== generation) return;
    data = result;
    $("notice").textContent = "";
    show();
  } catch (e) {
    if (g !== generation) return;
    data = null;
    $("nav").replaceChildren();
    $("tools").replaceChildren();
    $("view").replaceChildren();
    if (!scoped && e.status === 401) {
      location.replace("/studio?next=hq");
      return;
    }
    if (scoped && [401, 403].includes(e.status)) {
      $("view").append(
        el("h1", L("חיבור סביבת הפרסונה", "Connect this persona workspace")),
        el(
          "p",
          L(
            "ב־HQ פותחים את הגדרות הפרסונה ומפיקים קוד כניסה חד־פעמי.",
            "Open the persona settings in HQ and issue a one-time enrollment code.",
          ),
        ),
        btn(
          L("הזנת קוד", "Enter code"),
          () =>
            modal(
              L("כניסה לפרסונה ", "Enroll persona ") + pid,
              [field("code", L("קוד חד־פעמי", "One-time code"), "password")],
              async (v) => {
                await api(current + "/redeem", "POST", v);
              },
            ),
          "primary",
        ),
      );
    } else $("notice").textContent = e.message;
  }
}
$("refresh").onclick = load;
window.addEventListener("hashchange", () => {
  if (offset) {
    offset = 0;
    load();
  } else if (data) show();
});
load();
