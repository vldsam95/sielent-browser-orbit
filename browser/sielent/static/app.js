"use strict";

const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const attrs = (data) => Object.entries(data).map(([k,v]) => ` data-${k}="${esc(v)}"`).join("");
const glyph = (name) => `<i class="glyph i-${name}" aria-hidden="true"></i>`;
const he = () => view.lang === "he";
const t = (en, iv) => he() ? iv : en;
const val = (values) => Array.isArray(values) ? values : [];
const key = (value) => String(value ?? "");
const color = (v) => /^#[0-9a-f]{6}$/i.test(v) ? v : "#578267";
const palette = ["#399469","#695bb3","#b66047","#367b9b","#a9668a","#a0802d","#477f79"];
const safeGet = (storage,key) => { try { return storage.getItem(key); } catch { return null; } };
const safeSet = (storage,key,value) => { try { storage.setItem(key,value); } catch {} };
const view = {lang:safeGet(localStorage,"sielent-language") || "en",page:"overview",persona:"",section:"tabs",query:"",onlyOpen:false,taskFilter:"active"};
const previous = safeGet(sessionStorage,"sielent-view");
if (previous) { try { const v = JSON.parse(previous); Object.assign(view,{page:v.page||"overview",persona:v.persona||"",section:v.section||"tabs"}); } catch {} }
const fragment = location.hash.slice(1);
const token = (fragment.includes("=") ? new URLSearchParams(fragment).get("token") : fragment) || safeGet(sessionStorage,"sielent-session") || "";
if (token) safeSet(sessionStorage,"sielent-session",token);
if (fragment) history.replaceState(null,"",location.pathname+location.search);

let data = {personas:[],browser:{}};
let lastSignature = "";
let requestNumber = 0;
let loaded = false;
let disconnected = false;
let busy = false;
let editing = null;
let toastTimer;
let taskFocusDirty = false;

const label = (n) => ({
  overview:t("Overview","סקירה"), tasks:t("Tasks","משימות"), activity:t("Activity","פעילות"), tabs:t("Browser tabs","טאבים"), context:t("Memory","זיכרון"),
  assets:t("Assets","נכסים"), content:t("Content","תוכן"), metrics:t("Metrics","מדדים"), todo:t("To do","לביצוע"), doing:t("In progress","בתהליך"),
  blocked:t("Blocked","בחסימה"), done:t("Done","הושלם"),draft:t("Draft","טיוטה"),ready:t("Ready","מוכן"),published:t("Published","פורסם"),archived:t("Archived","בארכיון")
}[n] ?? n);
const byId = (id) => data.personas.find(p => key(p.id) === key(id));
const selected = () => byId(view.persona);
const activeTasks = (items) => items.filter(x => x.status !== "done");
const aggregate = (prop) => data.personas.flatMap(p => val(p[prop]).map(item=>({...item,p})));
const dateText = (stamp,withTime=false) => {
  if (!stamp) return "";
  const d = new Date(stamp);
  return Number.isNaN(d.getTime()) ? String(stamp) : new Intl.DateTimeFormat(he()?"he-IL":"en-GB",{day:"numeric",month:"short",year:"numeric",...(withTime?{hour:"2-digit",minute:"2-digit"}:{})}).format(d);
};
const taskOrder = (a,b) => Number(a.status==="done") - Number(b.status==="done") || (Date.parse(a.due_at)||Infinity) - (Date.parse(b.due_at)||Infinity) || key(a.title).localeCompare(key(b.title));
const newest = (a,b) => (Date.parse(b.created_at)||0) - (Date.parse(a.created_at)||0);
const host = (url) => {try { return new URL(url).hostname || String(url); } catch { return String(url||""); }};
function button(act,text,icon="",params={},type="btn",disabled=false) {
  return `<button type="button" class="${type}" data-act="${act}"${attrs(params)}${disabled?" disabled":""}>${icon?glyph(icon):""}<span>${esc(text)}</span></button>`;
}
function iconButton(act,text,icon,params={},disabled=false) {
  return `<button type="button" class="icon" title="${esc(text)}" aria-label="${esc(text)}" data-act="${act}"${attrs(params)}${disabled?" disabled":""}>${glyph(icon)}</button>`;
}
function status(p) {
  return `<span class="status ${p.running?"open":""}"><i class="live-dot"></i>${p.running?t("Open","פתוח"):t("Closed","סגור")}</span>`;
}
function avatar(p,large=false) {
  const initials = key(p.name).trim().split(/\s+/u).slice(0,2).map(w => Array.from(w)[0]).join("").toLocaleUpperCase();
  return `<span class="avatar${large?" lg":""}" data-color="${color(p.color)}" aria-hidden="true">${esc(initials || "•")}</span>`;
}
function panel(title,body,action="",count=null) {
  return `<section class="panel"><div class="panel-heading"><div class="inline-title"><h2>${esc(title)}</h2>${count===null?"":`<span class="badge">${esc(count)}</span>`}</div>${action}</div>${body}</section>`;
}
const empty = (text,icon="inbox") => `<div class="empty"><span class="icon-tile">${glyph(icon)}</span><span>${esc(text)}</span></div>`;
const heading = (name,description,actions="") => `<div class="heading"><div><h1 dir="auto">${esc(name)}</h1>${description?`<p dir="auto">${esc(description)}</p>`:""}</div><div class="heading-actions">${actions}</div></div>`;
const metricsStrip = (items) => `<div class="metrics">${items.map(([title,num,icon,tone])=>`<div class="metric"><span class="metric-head"><i class="metric-icon ${tone}">${glyph(icon)}</i>${esc(title)}</span><strong>${esc(num)}</strong></div>`).join("")}</div>`;
function decorate(container) {
  for(const el of container.querySelectorAll("[data-color]")) el.style.setProperty("--persona",color(el.dataset.color));
}
function notify(message,error=false) {
  const el = $("toast"); el.textContent = message; el.classList.toggle("error",error); el.hidden=false;
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>{el.hidden=true;},error?7500:2600);
}
function apiError(result,status) {
  if (status===401||status===403) return t("Open the workspace again from the Sielent launcher to renew this session.","יש לפתוח מחדש את סביבת העבודה דרך משגר Sielent כדי לחדש את החיבור.");
  return result?.error || t("Request failed","הפעולה נכשלה")+" ("+status+")";
}
async function api(path,options={}) {
  const resp = await fetch(path,{...options,headers:{"Authorization":"Bearer "+token,...options.headers},cache:"no-store",referrerPolicy:"no-referrer"});
  const result = await resp.json().catch(()=>({}));
  if(!resp.ok || result?.error) throw new Error(apiError(result,resp.status));
  return result;
}
function rememberView() { safeSet(sessionStorage,"sielent-view",JSON.stringify({page:view.page,persona:view.persona,section:view.section})); }
const narrow=matchMedia("(max-width:730px)");
function setMenu(open) {
  const shown=open&&narrow.matches;
  document.body.classList.toggle("menu-open",shown);
  document.querySelector(".rail").inert=narrow.matches&&!shown;
  document.querySelector("main").inert=shown;
  document.querySelector(".mobile-menu").setAttribute("aria-expanded",String(shown));
}
narrow.addEventListener("change",()=>setMenu(false));
function go(page,id="",section="tabs") {
  Object.assign(view,{page,persona:key(id),section}); rememberView(); setMenu(false);
  paint(); window.scrollTo(0,0); $("content").focus({preventScroll:true});
}
function renderSidebar() {
  const links=[["overview","layout-dashboard"],["tasks","list-checks"],["activity","activity"]];
  const pending=activeTasks(aggregate("tasks")).length;
  $("navigation").setAttribute("aria-label",t("Workspace navigation","ניווט בסביבת העבודה"));
  $("navigation").innerHTML=links.map(([page,icon])=>`<button type="button" class="nav-btn" data-act="go" data-page="${page}"${view.page===page?' aria-current="page"':""}>${glyph(icon)}<span>${label(page)}</span>${page==="tasks"&&pending?`<span class="count">${pending}</span>`:""}</button>`).join("");
  $("rail-title").textContent=t("Persona library","ספריית הפרסונות");
  $("query").placeholder=t("Find a persona","חיפוש פרסונה"); $("query").setAttribute("aria-label",$("query").placeholder);
  $("rail-add").title=t("New persona","פרסונה חדשה");$("rail-add").setAttribute("aria-label",$("rail-add").title);
  const targetLanguage=he()?"English":"עברית";$("language").title=targetLanguage;$("language").setAttribute("aria-label",targetLanguage);
  $("refresh").title=t("Refresh workspace","רענון סביבת העבודה");$("refresh").setAttribute("aria-label",$("refresh").title);
  $("engine").innerHTML=`<b dir="auto">${esc(data.browser?.name||t("Browser engine","מנוע הדפדפן"))}</b><small>${esc(data.browser?.version||t("Local browser","דפדפן מקומי"))}</small>`;
  renderPersonaLinks();
}
function renderPersonaLinks() {
  const q=view.query.trim().toLocaleLowerCase();
  const people=data.personas.filter(p=>key(p.name).toLocaleLowerCase().includes(q)||key(p.description).toLocaleLowerCase().includes(q));
  $("personas").innerHTML=people.map(p=>`<button class="persona-link" data-act="go" data-page="persona"${attrs({id:p.id})}${view.page==="persona"&&key(p.id)===view.persona?' aria-current="page"':""}><i class="p-dot" data-color="${color(p.color)}"></i><span dir="auto">${esc(p.name)}</span>${p.running?'<i class="state-dot"></i>':""}</button>`).join("")||`<p class="rail-hint">${q?t("No matches","לא נמצאו תוצאות"):t("Your personas appear here","הפרסונות שלך יופיעו כאן")}</p>`;
  decorate($("personas"));
}
function updateConnection() {
  $("connection").innerHTML=disconnected?glyph("circle-alert")+t("Disconnected","אין חיבור"):(loaded?'<i class="state-dot"></i>'+t("Local workspace","סביבת עבודה מקומית"):t("Connecting…","מתחבר…"));
}
async function refresh(force=false) {
  const ticket=++requestNumber;
  try {
    const response=await api("/api/state");
    if(ticket!==requestNumber)return false;
    const personas=val(response.personas);
    const signature=JSON.stringify([personas,response.browser]);
    if(!force && (busy||editing||document.activeElement?.matches(".task-select"))) {taskFocusDirty=true;return true;}
    const changed=signature!==lastSignature || force || disconnected;
    lastSignature=signature;data={...response,personas};loaded=true;disconnected=false;$("load-error").hidden=true;
    if(view.page==="persona"&&!selected()) {view.page="overview";rememberView();}
    if(changed) paint();else updateConnection();
    return true;
  } catch(e) {
    if(ticket!==requestNumber)return false;
    disconnected=true;updateConnection();$("load-error").hidden=false;
    $("load-error").textContent=e instanceof TypeError?t("Cannot reach the local service. Reopen the launcher or refresh to reconnect.","אין חיבור לשירות המקומי. אפשר להפעיל את המשגר מחדש או לרענן את החיבור."):String(e.message);
    return false;
  }
}
function paint() {
  document.documentElement.dir=he()?"rtl":"ltr";document.documentElement.lang=he()?"he":"en";
  renderSidebar();updateConnection();$("crumb-root").textContent=t("Workspace","סביבת העבודה");const p=selected();
  $("crumb-current").textContent=view.page==="persona"&&p?p.name:label(view.page);
  document.title=$("crumb-current").textContent+" · SIELENT BROWSER";
  $("content").innerHTML=!loaded?`<p class="loading">${t("Loading workspace…","טוען את סביבת העבודה…")}</p>`:view.page==="persona"&&p?personaPage(p):view.page==="tasks"?portfolioTasks():view.page==="activity"?portfolioActivity():overview();
  decorate($("content"));document.querySelectorAll('[data-act="menu"]').forEach(b=>{b.title=t("Navigation menu","תפריט ניווט"); b.setAttribute("aria-label",b.title);});
 }
function filterButton(act,value,current,name) {
  return `<button type="button" class="filter" data-act="${act}" data-value="${value}" aria-pressed="${value===current}">${esc(name)}</button>`;
}
function personaRow(p) {
  const n=val(p.tabs).length, tasks=activeTasks(val(p.tasks)).length;
  const info=[p.running&&(p.control!==false)?t(n+" open tab"+(n===1?"":"s"),n===1?"טאב פתוח אחד":n+" טאבים פתוחים"):null,t(tasks+" open task"+(tasks===1?"":"s"),tasks===1?"משימה פתוחה אחת":tasks+" משימות פתוחות")].filter(Boolean).join(" · ");
  return `<div class="row">${avatar(p)}<div class="grow"><button type="button" class="row-link" data-act="go" data-page="persona"${attrs({id:p.id})}><span class="row-title" dir="auto">${esc(p.name)}</span></button><small>${esc(info)}</small></div>${status(p)}${iconButton("go",t("Open persona","פתיחת הפרסונה")+" · "+p.name,he()?"chevron-left":"chevron-right",{page:"persona",id:p.id})}</div>`;
}
function taskList(items,{compact=false,owners=false}={}) {
  if(!items.length)return empty(t("No tasks to show","אין משימות להצגה"),"list-checks");
  return items.map(item=>{
    const owner=item.p, id=owner.id;
    const due=item.due_at?dateText(item.due_at,true):"", late=item.status!=="done"&&Date.parse(item.due_at)<Date.now();
    const meta=[owners?owner.name:"",due].filter(Boolean).join(" · ");
    const select=`<select class="task-select" aria-label="${esc(t("Status","מצב")+" · "+item.title)}"${attrs({"task-id":item.id,id})}>${["todo","doing","blocked","done"].map(s=>`<option value="${s}"${s===item.status?" selected":""}>${label(s)}</option>`).join("")}</select>`;
    return `<div class="row"><span class="task-ring ${item.status==="done"?"done":""}">${glyph(item.status==="done"?"circle-check":item.status==="blocked"?"circle-alert":item.status==="doing"?"circle-dot":"circle")}</span><div class="grow"><button type="button" class="row-link" data-act="task-detail"${attrs({id,ref:item.id})}><span class="row-title" dir="auto">${esc(item.title)}</span></button>${meta?`<small class="deadline${late?" late":""}">${esc(meta)}</small>`:""}</div>${compact?"":select}</div>`;
  }).join("");
}
function activityList(items,owners=false) {
  if(!items.length)return empty(t("No activity recorded yet","עדיין לא תועדה פעילות"),"activity");
  return items.map(a=>`<div class="timeline-item"><i class="timeline-marker">${glyph("activity")}</i><div class="grow"><p dir="auto">${esc(a.message)}</p><small>${owners?esc(a.p.name)+" · ":""}${esc(dateText(a.created_at,true))}</small></div></div>`).join("");
}
function overview() {
  const ps=data.personas, tasks=activeTasks(aggregate("tasks")).sort(taskOrder), grouped=ps.filter(p=>!view.onlyOpen||p.running);
  const first=`<div class="start"><div class="art" aria-hidden="true"><i class="window"></i><i class="window"></i><i class="window">${glyph("circle-user-round")}<em></em></i></div><h3>${t("Create your first persona","יצירת הפרסונה הראשונה")}</h3><p>${t("Give it a name and a color. Its browser, tabs and history will have their own space.","לכל פרסונה יש שם, צבע ומרחב משלה עם דפדפן, טאבים והיסטוריית פעילות.")}</p>${button("new-persona",t("Create persona","יצירת פרסונה"),"plus",{},"btn")}</div>`;
  const library=grouped.length?grouped.map(personaRow).join(""):ps.length?empty(t("No personas are open","אין פרסונות פתוחות"),"monitor"):first;
  const filters=ps.length?`<div class="filters">${filterButton("open-filter","all",view.onlyOpen?"open":"all",t("All","הכול"))}${filterButton("open-filter","open",view.onlyOpen?"open":"all",t("Open","פתוחות"))}</div>`:"";
  const desc=t("Personas, browser sessions and the work that needs attention.","פרסונות, חלונות דפדפן והמשימות שמחכות לטיפול.");
  const actions=button("sidebar",t("Browser workspace","חלון גלישה"),"panels-left-bottom")+button("new-persona",t("New persona","פרסונה חדשה"),"plus",{},"btn primary");
  const all=button("go",t("View all","הצגת הכול"),"",{page:"tasks"},"mini ghost");
  return heading(t("Workspace overview","סקירת סביבת העבודה"),desc,actions)+metricsStrip([
    [t("Personas","פרסונות"),ps.length,"users",""],[t("Open browsers","דפדפנים פתוחים"),ps.filter(p=>p.running).length,"panels-top-left","t-aqua"],
    [t("Open tasks","משימות פתוחות"),tasks.length,"list-checks","t-amber"],[t("Digital assets","נכסים דיגיטליים"),aggregate("assets").length,"globe","t-violet"]
  ])+`<div class="work-grid">${panel(t("Persona library","ספריית הפרסונות"),library,filters,ps.length)}<div class="stack side-stack">${panel(t("Task queue","תור המשימות"),taskList(tasks.slice(0,5),{compact:true,owners:true}),tasks.length?all:"")}${panel(t("Recent activity","פעילות אחרונה"),activityList(aggregate("activity").sort(newest).slice(0,5),true),button("go",t("History","היסטוריה"),"",{page:"activity"},"mini ghost"))}</div></div>`;
}
function portfolioTasks() {
  const all=aggregate("tasks").sort(taskOrder);
  const items=all.filter(i=>view.taskFilter==="all"||(view.taskFilter==="active"?i.status!=="done":i.status===view.taskFilter));
  const filters=`<div class="filters">${[["active",t("Open","פתוחות")],["blocked",label("blocked")],["done",label("done")],["all",t("All","הכול")]].map(([k,s])=>filterButton("tasks-filter",k,view.taskFilter,s)).join("")}</div>`;
  return heading(t("Portfolio tasks","משימות הפורטפוליו"),t("Work and due dates across all personas.","משימות ומועדי יעד מכל הפרסונות."),button("new-task",t("New task","משימה חדשה"),"plus",{},"btn primary",!data.personas.length))+panel(t("Task queue","תור המשימות"),taskList(items,{owners:true}),filters,items.length);
}
function portfolioActivity() {
  const events=aggregate("activity").sort(newest);
  return heading(t("Activity history","היסטוריית פעילות"),t("Recorded actions across your personas.","פעולות שתועדו בכל הפרסונות."))+panel(t("Recent activity","פעילות אחרונה"),activityList(events,true),"",events.length);
}
function tabRows(p,field) {
  const items=val(p[field]),live=field==="tabs",linkable=p.control!==false||!p.running;
  if(!items.length) return empty(live?t("No live tabs to show","אין טאבים פתוחים להצגה"):t("No saved tabs yet","עדיין אין טאבים שמורים"),live?"panel-top":"bookmark");
  return items.map(item=>{
    const params={id:p.id,ref:item.id}, title=item.title||host(item.url)||item.url;
    const primary=live?button("focus-tab",t("Focus","הצגה"),"external-link",params,"mini",!linkable):button("open-saved",t("Open","פתיחה"),"external-link",{...params,kind:field},"mini");
    const extra=live?iconButton("save-live",t("Save tab","שמירת טאב"),"bookmark",params):"";
    const remove=iconButton(live?"close-tab":"remove-bookmark",live?t("Close tab","סגירת טאב"):t("Remove saved tab","הסרה מהטאבים השמורים"),"x",params,live&&!linkable);
    return `<div class="row"><span class="icon-tile">${glyph(live?"globe":"bookmark")}</span><div class="grow"><b dir="auto" title="${esc(title)}">${esc(title)}</b><small dir="auto" title="${esc(item.url)}">${esc(item.url)}</small></div><div class="row-actions">${primary}${extra}${remove}</div></div>`;
  }).join("");
}
function browserPane(p) {
  const normal=p.running&&p.control===false;
  const live=normal?empty(t("Links open in the standard window. Switch to managed mode to see and control its open tabs.","קישורים ייפתחו בחלון הרגיל. אפשר לעבור לחלון מנוהל כדי להציג את רשימת הטאבים ולשלוט בהם."),"circle-user-round"):tabRows(p,"tabs");
  return `<div class="stack">${panel(t("Open tabs","טאבים פתוחים"),live,button("new-tab",t("Open URL","פתיחת כתובת"),"plus",{id:p.id},"mini"),normal?null:val(p.tabs).length)}${panel(t("Saved tabs","טאבים שמורים"),tabRows(p,"saved_tabs"),button("new-bookmark",t("Save URL","שמירת כתובת"),"bookmark",{id:p.id},"mini"),val(p.saved_tabs).length)}</div>`;
}
const noteLabels=()=>({wiki:t("Persona wiki","ויקי הפרסונה"),strategy:t("Strategy","אסטרטגיה"),handoff:t("Agent handoff","העברת עבודה לאייג׳נט")});
function memoryPane(p) {
  const placeholders={wiki:t("Record background, identity and references for this persona.","כאן נשמרים הרקע, הזהות והמקורות של הפרסונה."),strategy:t("Keep the audience, voice and current objectives here.","כאן נשמרים קהל היעד, סגנון הכתיבה והמטרות הנוכחיות."),handoff:t("Leave the next agent a summary and a concrete next step.","כאן משאירים לאייג׳נט הבא תקציר וצעד הבא לביצוע.")};
  return `<div class="stack">${Object.entries(noteLabels()).map(([k,name])=>panel(name,p[k]?`<div class="panel-body"><p class="note-text" dir="auto">${esc(p[k])}</p></div>`:empty(placeholders[k],k==="wiki"?"book-open":k==="strategy"?"briefcase-business":"send"),button("edit-note",t("Edit","עריכה"),"pencil",{id:p.id,kind:k},"mini"))).join("")}</div>`;
}
function assetPane(p) {
  const items=val(p.assets);
  const body=items.map(a=>`<div class="row"><span class="icon-tile t-aqua">${glyph("link")}</span><div class="grow"><b dir="auto">${esc(a.label)}</b><small dir="auto">${esc(a.url)}</small></div><div class="row-actions">${button("open-saved",t("Open","פתיחה"),"external-link",{id:p.id,ref:a.id,kind:"assets"},"mini")}${iconButton("remove-asset",t("Remove asset","הסרת נכס"),"x",{id:p.id,ref:a.id})}</div></div>`).join("");
  return panel(t("Digital assets","נכסים דיגיטליים"),body||empty(t("Add a website, blog or social profile.","אפשר להוסיף אתר, בלוג או פרופיל ברשת חברתית."),"globe"),button("new-asset",t("Add asset","הוספת נכס"),"plus",{id:p.id},"mini"),items.length);
}
function metricsPane(p) {
  const items=val(p.metrics).slice().sort(newest);
  const body=items.map(m=>`<div class="row"><span class="icon-tile t-aqua">${glyph("activity")}</span><div class="grow"><b dir="auto">${esc(m.label)}</b><small>${esc(dateText(m.created_at,true))}</small></div><strong dir="auto">${esc(m.value)} ${esc(m.unit)}</strong></div>`).join("");
  return panel(t("Recorded metrics","מדדים שנרשמו"),body||empty(t("Record a measurement from one of this persona’s assets.","אפשר לתעד מדידה מאחד הנכסים של הפרסונה."),"activity"),button("new-metric",t("Record metric","רישום מדד"),"plus",{id:p.id},"mini"),items.length);
}
function draftsPane(p) {
  const items=val(p.drafts);
  const body=items.map(d=>`<div class="row"><span class="icon-tile t-amber">${glyph("file-text")}</span><div class="grow"><button type="button" class="row-link" data-act="edit-draft"${attrs({id:p.id,ref:d.id})}><span class="row-title" dir="auto">${esc(d.title)}</span></button><small dir="auto">${esc([d.platform,dateText(d.updated_at||d.created_at)].filter(Boolean).join(" · "))}</small></div><span class="badge">${esc(label(d.status||"draft"))}</span>${iconButton("edit-draft",t("Edit draft","עריכת טיוטה"),"pencil",{id:p.id,ref:d.id})}</div>`).join("");
  return panel(t("Content drafts","טיוטות תוכן"),body||empty(t("Write a draft and keep its publication status here.","כאן אפשר לכתוב טיוטה ולעקוב אחר מצב הפרסום שלה."),"file-text"),button("new-draft",t("New draft","טיוטה חדשה"),"plus",{id:p.id},"mini"),items.length);
}
function personaPage(p) {
  const running=Boolean(p.running),managed=p.control!==false;
  const normal=!running?button("launch-normal",t("Google sign-in window","חלון התחברות ל־Google"),"circle-user-round",{id:p.id},"btn"):
    button(managed?"switch-normal":"switch-managed",managed?t("Google sign-in window","חלון התחברות ל־Google"):t("Switch to managed","מעבר לחלון מנוהל"),managed?"circle-user-round":"terminal",{id:p.id},"btn");
  const focus=button(running&&!managed?"focus-normal":"launch",running?t("Show browser","הצגת הדפדפן"):t("Launch managed browser","פתיחת דפדפן מנוהל"),running?"external-link":"play",{id:p.id},"btn primary");
  const main=(running?button("stop-browser",t("Close browser","סגירת דפדפן"),"square",{id:p.id},"btn"):"")+focus;
  const head=`<div class="heading"><div class="persona-title">${avatar(p,true)}<div><h1 dir="auto">${esc(p.name)}</h1><p>${status(p)}${p.description?" · "+esc(p.description):""}</p></div></div><div class="heading-actions">${iconButton("edit-persona",t("Edit persona","עריכת פרסונה"),"pencil",{id:p.id})}${normal}${main}</div></div>`;
  const sections=[["tabs","panels-top-left"],["tasks","list-checks"],["content","file-text"],["assets","globe"],["context","book-open"],["metrics","activity"],["activity","clock"]];
  const nav=`<nav class="tabs" aria-label="${t("Persona sections","אזורים של הפרסונה")}">${sections.map(([s,i])=>`<button type="button" class="tab" data-act="section" data-value="${s}"${view.section===s?' aria-current="page"':""}>${glyph(i)}${esc(label(s))}</button>`).join("")}</nav>`;
  const tasks=val(p.tasks).map(item=>({...item,p})).sort(taskOrder);
  const sectionsBody={tabs:()=>browserPane(p),context:()=>memoryPane(p),assets:()=>assetPane(p),metrics:()=>metricsPane(p),content:()=>draftsPane(p),activity:()=>panel(label("activity"),activityList(val(p.activity).slice().sort(newest)),"",val(p.activity).length),tasks:()=>panel(t("Persona tasks","משימות הפרסונה"),taskList(tasks),button("new-task",t("New task","משימה חדשה"),"plus",{id:p.id},"mini"),tasks.length)};
  return head+nav+(sectionsBody[view.section]||sectionsBody.tabs)();
}

// Form controls use DOM properties for persona and agent-provided values.
function input(name,title,options={}) {
  const node=document.createElement("label");node.className="field";
  const caption=document.createElement("span");caption.textContent=title;node.append(caption);
  const control=document.createElement(options.choices?"select":options.multiline?"textarea":"input");
  if(!options.choices&&!options.multiline) control.type=options.type||"text";
  if(options.choices) for(const [value,label] of options.choices) control.add(new Option(label,value));
  control.name=name;control.dir=options.type==="url"?"ltr":"auto";control.required=Boolean(options.required);control.value=String(options.value??"");
  if(options.max)control.maxLength=options.max;
  if(options.tall)control.className="tall";
  if(options.step)control.step=options.step;
  if(options.placeholder)control.placeholder=options.placeholder;
  node.append(control);
  if(options.help){const help=document.createElement("small");help.textContent=options.help;node.append(help);}
  return node;
}
function openForm({title,fields,submit,save=t("Save","שמירה"),onSuccess}) {
  if(busy)return;
  editing={submit,onSuccess};$("modal-title").textContent=title;
  $("fields").replaceChildren(...fields);$("save").textContent=save;$("cancel").textContent=t("Cancel","ביטול");
  $("modal").querySelector(".modal-head button").setAttribute("aria-label",t("Close dialog","סגירת החלון"));
  $("form-error").hidden=true;$("save").disabled=false;$("modal").showModal();
  const control=$("fields").querySelector("input,textarea,select");
  (control||$("cancel")).focus();
}
function toLocalTime(iso) {
  const date=new Date(iso);if(!iso||Number.isNaN(date.getTime()))return "";
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
}
function formFor(act,p,element) {
  const ref=element.dataset.ref, kind=element.dataset.kind;
  const pid=p?{persona_id:p.id}:{};
  const item=(list)=>val(p?.[list]).find(i=>key(i.id)===key(ref));
  const form=(title,action,fields,extra={},save,onSuccess)=>openForm({title,fields,save,onSuccess,submit:(fields)=>({action,...pid,...fields,...extra})});
  const urlInput=(url="")=>input("url",t("Web address","כתובת אינטרנט"),{type:"url",required:true,placeholder:"https://",value:url,max:8000});
  const titleLabel=t("Title","כותרת");
  if(act==="new-persona"||act==="edit-persona") {
    const creating=act==="new-persona";
    form(creating?t("New persona","פרסונה חדשה"):t("Edit persona","עריכת פרסונה"),creating?"persona.create":"persona.update",[
      input("name",t("Persona name","שם הפרסונה"),{required:true,max:120,value:p?.name}),
      input("description",t("Description","תיאור"),{multiline:true,max:4000,value:p?.description}),
      input("color",t("Persona color","צבע הפרסונה"),{type:"color",value:p?.color||palette[data.personas.length%palette.length]})
    ],{},creating?t("Create persona","יצירת פרסונה"):undefined,creating?(result)=>go("persona",result.id):undefined);
  } else if(act==="edit-note") {
    const notes=noteLabels();if(!Object.hasOwn(notes,kind))return;
    form(notes[kind],"persona.update",[input(kind,notes[kind],{multiline:true,tall:true,max:kind==="wiki"?200000:80000,value:p[kind]})]);
  } else if(act==="new-tab") {
    form(t("Open tab","פתיחת טאב"),"tab.open",[urlInput()],{},t("Open","פתיחה"));
  } else if(act==="new-bookmark"||act==="new-asset"||act==="save-live") {
    const asset=act==="new-asset",live=act==="save-live"?item("tabs"):null;
    form(asset?t("New asset","נכס חדש"):t("Save tab","שמירת טאב"),asset?"asset.add":"bookmark.add",[
      urlInput(live?.url),input(asset?"label":"title",asset?t("Asset name","שם הנכס"):titleLabel,{value:live?.title,max:400})]);
  } else if(act==="new-task"||act==="task-detail") {
    const updating=act==="task-detail",task=updating?item("tasks"):null;
    if(updating&&!task)return;
    const fields=[];
    if(!p) fields.push(input("persona_id",t("Persona","פרסונה"),{choices:data.personas.map(p=>[p.id,p.name]),required:true,value:data.personas[0]?.id}));
    if(!updating)fields.push(input("title",titleLabel,{required:true,max:400}));
    if(updating)fields.push(input("status",t("Status","מצב"),{choices:["todo","doing","blocked","done"].map(s=>[s,label(s)]),value:task.status}));
    fields.push(input("due_at",t("Due date and time","תאריך ושעת יעד"),{type:"datetime-local",value:toLocalTime(task?.due_at)}));
    fields.push(input("notes",t("Task notes","הערות למשימה"),{multiline:true,tall:updating,value:task?.notes,max:80000}));
    if(task?.owner && Date.parse(task.lease_until)>Date.now()) {
      const owner=document.createElement("p");owner.className="notice";owner.textContent=t("Claimed by ","המשימה בטיפול של ")+task.owner+" · "+dateText(task.lease_until,true);fields.unshift(owner);
    }
    openForm({title:updating?task.title:t("New task","משימה חדשה"),fields,submit:(f)=>({action:updating?"task.update":"task.add",...pid,...(updating?{id:ref}:{}),...f,due_at:f.due_at?new Date(f.due_at).toISOString():""})});
  } else if(act==="new-metric") {
    openForm({title:t("Record metric","רישום מדד"),fields:[
      input("label",t("Metric name","שם המדד"),{required:true,max:160}),input("value",t("Value","ערך"),{required:true,type:"number",step:"any"}),input("unit",t("Unit","יחידה"),{max:50})
    ],submit:(f)=>({action:"metric.add",...pid,...f,value:Number(f.value)})});
  } else if(act==="new-draft"||act==="edit-draft") {
    const d=act==="edit-draft"?item("drafts"):null;
    form(d?t("Edit draft","עריכת טיוטה"):t("New draft","טיוטה חדשה"),d?"draft.update":"draft.add",[
      input("title",titleLabel,{required:true,max:400,value:d?.title}),input("platform",t("Platform","פלטפורמה"),{max:160,value:d?.platform}),
      input("body",t("Draft content","תוכן הטיוטה"),{multiline:true,tall:true,max:200000,value:d?.body}),
      input("status",t("Editorial status","מצב עריכה"),{choices:["draft","ready","published","archived"].map(s=>[s,s==="archived"?t("Archived","בארכיון"):label(s)]),value:d?.status||"draft"})
    ],d?{id:d.id}:{});
  } else return false;
  return true;
}
async function mutate(payload,{dialog=false,onSuccess}={}) {
  if(busy)return;
  busy=true;const submit=$("save");if(dialog)submit.disabled=true;
  try {
    let result;
    for(const operation of (Array.isArray(payload)?payload:[payload])) {
      result=await api("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(operation)});
    }
    if(dialog){editing=null;$("modal").close();}
    const refreshed=await refresh(true);
    if(refreshed&&onSuccess)onSuccess(result.result);
    if(refreshed)notify(t("Done","בוצע"));
  } catch(e) {
    if(dialog){$("form-error").textContent=e.message;$("form-error").hidden=false;}
    else{notify(e.message,true);await refresh(true);}
  } finally {busy=false;submit.disabled=false;}
}
function confirmAction(title,message,payload,save) {
  const text=document.createElement("p");text.className="form-help";text.textContent=message;
  openForm({title,fields:[text],submit:()=>payload,save});
}
function handleAction(buttonEl) {
  const {act,page,id,ref,value,kind}=buttonEl.dataset;
  if(act==="dismiss"){if(!busy)$("modal").close();return;}
  if(act==="menu"){const show=!document.body.classList.contains("menu-open");setMenu(show);document.querySelector(show?".mobile-close":".mobile-menu").focus();return;}
  if(act==="language"){view.lang=he()?"en":"he";safeSet(localStorage,"sielent-language",view.lang);paint();return;}
  if(act==="go"){go(page,id);return;}
  if(act==="section"){go("persona",view.persona,value);return;}
  if(act==="open-filter"){view.onlyOpen=value==="open";paint();return;}
  if(act==="tasks-filter"){view.taskFilter=value;paint();return;}
  if(act==="refresh"){refresh(true);return;}
  if(busy)return;
  const p=act==="new-persona"?undefined:byId(id);
  if(formFor(act,p,buttonEl))return;
  const pid=p?{persona_id:p.id}:{};
  if(act==="sidebar"){mutate({action:"desktop.sidebar"});return;}
  if(!p)return;
  if(act==="switch-normal"||act==="switch-managed"){
    const human=act==="switch-normal";
    confirmAction(t("Switch browser mode?","להחליף את מצב הדפדפן?"),p.name+" · "+t("This closes its current browser window and reopens the same profile in the selected mode. Save any work in progress first.","החלון הנוכחי ייסגר ואותה פרסונה תיפתח במצב שנבחר. כדאי לשמור קודם עבודה שעדיין פתוחה בטאבים."),
      [{action:"browser.close",...pid},{action:"browser.launch",...pid,control:!human,...(human?{url:"https://accounts.google.com/"}:{})}],t("Close and reopen","סגירה ופתיחה מחדש"));return;
  }
  if(["launch","launch-normal","focus-normal"].includes(act)){
    mutate({action:"browser.launch",...pid,control:act==="launch",...(act==="launch-normal"?{url:"https://accounts.google.com/"}:{})});return;
  }
  if(act==="stop-browser"){
    confirmAction(t("Close persona browser?","לסגור את הדפדפן של הפרסונה?"),p.name+" · "+t("Open tabs are restored when this persona reopens.","הטאבים הפתוחים ישוחזרו בפתיחה הבאה של הפרסונה."),{action:"browser.close",...pid},t("Close browser","סגירת הדפדפן"));return;
  }
  if(act==="open-saved"){
    const target=val(p[kind]).find(i=>key(i.id)===key(ref));if(target)mutate({action:"tab.open",...pid,url:target.url});return;
  }
  if(act==="focus-tab"||act==="close-tab"){mutate({action:act==="focus-tab"?"tab.focus":"tab.close",...pid,tab_id:ref});return;}
  if(act==="remove-asset"||act==="remove-bookmark"){
    const asset=act==="remove-asset",target=val(p[asset?"assets":"saved_tabs"]).find(i=>key(i.id)===key(ref));
    if(target)confirmAction(asset?t("Remove asset?","להסיר את הנכס?"):t("Remove saved tab?","להסיר את הטאב השמור?"),target.label||target.title||target.url,{action:asset?"asset.remove":"bookmark.remove",...pid,id:ref},t("Remove","הסרה"));
  }
}
document.addEventListener("click",event=>{
  const btn=event.target.closest("button[data-act]");if(btn&&!btn.disabled)handleAction(btn);
});
document.addEventListener("change",event=>{
  if(event.target.matches(".task-select"))mutate({action:"task.update",persona_id:event.target.dataset.id,id:event.target.dataset.taskId,status:event.target.value});
});
$("editor").addEventListener("submit",event=>{
  event.preventDefault();if(!editing || busy)return;
  try {const fields=Object.fromEntries(new FormData(event.target));mutate(editing.submit(fields),{dialog:true,onSuccess:editing.onSuccess});} catch(e) {$("form-error").textContent=e.message;$("form-error").hidden=false;}
});
$("modal").addEventListener("close",()=>{editing=null;});
$("modal").addEventListener("cancel",event=>{if(busy)event.preventDefault();});
$("query").addEventListener("input",event=>{view.query=event.target.value;renderPersonaLinks();});
document.addEventListener("keydown",event=>{
  if((event.key==="/"||((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==="k"))&&!editing&&!event.target.matches("input,textarea,select,[contenteditable=true]")){
    event.preventDefault();if(narrow.matches)setMenu(true);$("query").focus();
  }
  if(event.key==="Escape"&&document.body.classList.contains("menu-open")){setMenu(false);document.querySelector(".mobile-menu").focus();}
});
document.addEventListener("focusout",event=>{if(taskFocusDirty&&event.target.matches(".task-select")){taskFocusDirty=false;if(!busy)refresh();}});
function poll(){if(!document.hidden&&!busy&&!editing)refresh();}
document.addEventListener("visibilitychange",poll);
setMenu(false);paint();refresh(true);setInterval(poll,10000);
