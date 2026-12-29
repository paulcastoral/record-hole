// Record Hole frontend — no build step, plain JS.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem("recordhole." + k)) ?? d; } catch { return d; } },
                set: (k, v) => { try { localStorage.setItem("recordhole." + k, JSON.stringify(v)); } catch {} } };

const state = {
  users: [], uid: null, view: "home",
  crate: "me", base: "collection", styleSel: {},     // style -> "keep" | "drop"
  dig: null, resStyle: "All",
  libKind: "collection", lib: [], sets: [], setId: null, set: null, selRow: null, sideTab: "next",
  wants: new Set(), digital: {},
};

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

function progressBar(el, p, msg) {
  if (!el) return;
  el.classList.remove("hidden");
  $("div", el).style.width = `${Math.round(p * 100)}%`;
  $("span", el).textContent = msg;
}

async function pollJob(job, bar, stale) {
  while (true) {
    const j = await api(`/api/jobs/${job.id}`);
    if (stale?.()) return null;          // superseded: leave the bar to the newer job
    progressBar(bar, j.progress, j.message);
    if (j.status === "done") { if (bar) setTimeout(() => bar.classList.add("hidden"), 1200); return j.result; }
    if (j.status === "error") { progressBar(bar, 1, "⚠ " + j.error); throw new Error(j.error); }
    await new Promise(r => setTimeout(r, 900));
  }
}
const initials = s => (String(s || "?").replace(/[^A-Za-z0-9 ]/g, " ").trim().split(/\s+/).slice(0, 2).map(w => w[0]).join("") || "?").toUpperCase();
const thumbOr = (src, label, cls = "") => src ? `<img src="${esc(src)}" alt="" class="${cls}">` : `<div class="noimg ini ${cls}">${esc(initials(label))}</div>`;
// BPM/key badge. "~" = analyzed but not confirmed by a person yet. Click to open the BPM & KEY dialog.
const keyed = (t, rid, compact) => {
  const attrs = rid ? ` data-meta-rid="${rid}" data-meta-pos="${esc(t.position)}" title="BPM & key: click to edit or analyze"` : "";
  if (!t.bpm && !t.key) return `<span class="keyed no meta-l"${attrs}>${KEYI}${compact ? "key" : "Not keyed"}</span>`;
  const un = (t.bpm && t.bpm_ok === false) || (t.key && t.key_ok === false);
  return `<span class="keyed meta-l ${un ? "un" : ""}"${attrs}>${un ? "~" : ""}${[t.bpm, fmtKey(t.key)].filter(Boolean).map(esc).join(" · ")}</span>`;
};
// Clickable artist / label names. Without an id we look the name up on Discogs when clicked.
const entLink = (kind, id, name) => `<a class="ent-l" data-ek="${kind}" data-eid="${id || ""}" data-en="${esc(name)}" title="Open ${kind} page">${esc(name)}</a>`;
const artistLinks = r => (r.artists?.length ? r.artists : (r.artist || "").split(", ").filter(Boolean).map(n => ({ name: n })))
  .map(a => entLink("artist", a.id, a.name)).join(", ") || esc(r.artist || "");
const mainLabel = r => r.labels?.[0] || (r.label ? { id: null, name: r.label } : null);
const labelLink = r => { const l = mainLabel(r); return l ? entLink("label", l.id, l.name) : ""; };
const fmtNum = n => n == null ? "—" : n >= 10000 ? (n / 1000).toFixed(1) + "k" : n.toLocaleString();
const ago = t => t ? new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "never";

// ---------------------------------------------------------------- users
async function loadUsers() {
  state.users = await api("/api/users");
  renderUserSel();
  if (!state.users.length) return show("setup");
  state.uid = store.get("uid") || state.users[0].id;
  if (!state.users.find(u => u.id === state.uid)) state.uid = state.users[0].id;
  $("#userSel").value = state.uid;
  await onUser();
}
function renderUserSel() {
  $("#userSel").innerHTML = state.users.map(u => `<option value="${u.id}">${esc(u.name)}</option>`).join("");
}

async function onUser() {
  state.slsk = null;
  store.set("uid", state.uid);
  if (state.lastUid !== state.uid) {       // someone else: don't carry over the last person's set, dig or base
    state.lastUid = state.uid;
    state.setId = null; state.set = null; state.selRow = null; state.dig = null; dcSel = null;
    $("#setDetail").innerHTML = ""; $("#setSide").classList.add("hidden"); $("#results").innerHTML = ""; $("#resStyles").innerHTML = ""; $("#basedOn").textContent = "";
    state.crate = "me"; state.base = "collection"; resetNarrow();
    $$("#baseSeg button").forEach(x => x.classList.toggle("on", x.dataset.base === "collection"));
    $("#oneRow").classList.add("hidden"); $("#kwRow").classList.add("hidden");
  }
  const u = state.users.find(u => u.id === state.uid);
  if (u && !u.last_sync) runSync();
  const wants = await api(`/api/users/${state.uid}/library?kind=want`);
  state.wants = new Set(wants.map(w => w.id)); state.wantCache = wants;
  state.digital = await api(`/api/users/${state.uid}/digital/keys`);
  await buildCrateSel();
  await refreshBase();
  await loadPastDigs();
  show(state.view === "setup" ? "home" : state.view);
}

async function runSync() {
  try {
    const job = await api(`/api/users/${state.uid}/sync`, { method: "POST" });
    await pollJob(job, $("#syncBar"));
    state.users = await api("/api/users");
    renderUserSel(); $("#userSel").value = state.uid;
    await onUser();
  } catch (e) { console.error(e); }
}

$("#userSel").onchange = e => { state.uid = Number(e.target.value); onUser(); };
$("#syncBtn").onclick = runSync;
$("#syncBtn2").onclick = runSync;
$("#addUserBtn").onclick = () => show("setup");
$("#cancelUser").onclick = () => state.users.length ? show("dig") : null;
$("#saveUser").onclick = async () => {
  $("#setupErr").textContent = "";
  try {
    const u = await api("/api/users", { method: "POST", body: { name: $("#newName").value, token: $("#newToken").value } });
    $("#newName").value = $("#newToken").value = "";
    store.set("uid", u.id);
    state.view = "home";
    await loadUsers();
  } catch (e) { $("#setupErr").textContent = e.message; }
};

// ---------------------------------------------------------------- views
// ---------------------------------------------------------------- navigation history
// Browser Back / swipe-back steps through views, searches and artist/label pages, restoring scroll.
const nav = { restoring: false };
function navKey(st) { return JSON.stringify([st.view, st.kind, st.id, st.q, st.t]); }
function navLabel(st) {
  if (!st) return "";
  if (st.view === "entity") return st.name || (st.kind === "label" ? "the label" : "the artist");
  if (st.view === "search") return `search “${st.q}”`;
  return { home: "Home", dig: "Dig", library: "Collections", digital: "Digital Crates", sets: "Sets", settings: "Settings" }[st.view] || st.view;
}
const navMax = { get: () => Number(sessionStorage.getItem("rh.navmax") || 0), set: v => sessionStorage.setItem("rh.navmax", v) };
function updateBackBtn() {
  const cur = history.state || {};
  $("#navBack").disabled = !(cur.idx > 0);
  $("#navBack").title = cur.prev ? `Back to ${navLabel(cur.prev)}` : "Back";
  $("#navFwd").disabled = !((cur.idx || 0) < navMax.get());
  $("#navFwd").title = $("#navFwd").disabled ? "Forward" : "Forward";
}
function navPush(st) {
  if (nav.restoring) return;
  const cur = history.state;
  if (cur && navKey(cur) === navKey(st)) return;
  if (cur) history.replaceState({ ...cur, scroll: window.scrollY }, "");
  const idx = ((cur && cur.idx) || 0) + 1;
  const prev = cur ? { view: cur.view, kind: cur.kind, q: cur.q, name: cur.name } : null;
  history.pushState({ ...st, idx, prev }, "", "#" + [st.view, st.kind, st.id, st.q && encodeURIComponent(st.q)].filter(Boolean).join("/"));
  navMax.set(idx);       // a new step clears any "forward" history, like the browser does
  updateBackBtn();
}
window.addEventListener("popstate", async e => {
  const st = e.state; if (!st || !state.uid) return;
  nav.restoring = true;
  $$(".modal").forEach(m => m.classList.add("hidden")); undockPlayer();
  try {
    if (st.view === "entity") await openEntity(st.kind, st.id);
    else if (st.view === "search" && st.q) { $("#sQ").value = st.q; srch.t = st.t || "release"; $$("#sTabs button").forEach(x => x.classList.toggle("on", x.dataset.t === srch.t)); show("search"); await runSearch(); }
    else show(st.view);
  } finally { nav.restoring = false; }
  requestAnimationFrame(() => window.scrollTo(0, st.scroll || 0));
  updateBackBtn();
});
$("#navBack").onclick = () => history.back();
$("#navFwd").onclick = () => history.forward();
$("#brandHome").onclick = e => { e.preventDefault(); if (state.uid) show("home"); };

function show(view) {
  state.view = view;
  document.body.dataset.view = view;
  if ($("#libSide").contains($("#pMain")) && view !== "library") undockPlayer();
  if (view !== "search" && view !== "setup") navPush({ view });
  $$(".view").forEach(v => v.classList.toggle("hidden", v.id !== `view-${view}`));
  $$("nav button").forEach(b => b.classList.toggle("on", b.dataset.view === view));
  if (view === "library") { loadLibrary(); const u = state.uid; api(`/api/users/${u}/attention`).then(d => u === state.uid && attnBadge(d)).catch(() => {}); }
  if (view === "sets") loadSets();
  if (view === "digital") loadDigital();
  if (view === "settings") renderSettings();
  if (view === "attention") loadAttention();
  if (view === "decks") openDecks(); else closeDecks();
  if (view === "home") renderHome();
  if (view === "dig" && state.dig) renderResults();   // pick up notation/theme changes
  if (view === "search") $("#sQ").focus();
}
$$("nav button").forEach(b => b.onclick = () => state.uid && show(b.dataset.view));

// ---------------------------------------------------------------- dig sidebar
async function buildCrateSel() {
  const me = state.users.find(u => u.id === state.uid);
  const others = state.users.filter(u => u.id !== state.uid);
  const loaded = store.get("crates", []);
  $("#crateSel").innerHTML = `<option value="me">Yours (${esc(me?.username || "")})</option>` +
    others.map(f => `<option value="u:${f.id}">${esc(f.name)}'s crate</option>`).join("") +
    loaded.map(n => `<option value="d:${esc(n)}">${esc(n)} (Discogs)</option>`).join("") +
    `<option value="other">Another Discogs collector…</option>`;
  $("#crateSel").value = state.crate;
  const folders = await api(`/api/users/${state.uid}/folders`);
  const fo = folders.map(f => `<option value="${f.folder_id}">${esc(f.name)} (${f.count})</option>`).join("");
  $("#folderOnly").innerHTML = `<option value="">All folders</option>` + fo;
  $("#folderEx").innerHTML = `<option value="">None</option>` + fo;
  // one-record picker
  const coll = await api(`/api/users/${state.uid}/library?kind=collection`);
  state.collCache = coll;
  $("#oneList").innerHTML = coll.map(r => `<option value="${esc(r.artist)} — ${esc(r.title)} [${r.id}]">`).join("");
}

$("#crateSel").onchange = async e => {
  const v = e.target.value;
  $("#otherRow").classList.toggle("hidden", v !== "other");
  if (v === "other") return $("#otherUser").focus();
  state.crate = v; state.styleSel = {};
  await refreshBase();
};
$("#loadCrate").onclick = async () => {
  const name = $("#otherUser").value.trim(); if (!name) return;
  try {
    const job = await api(`/api/users/${state.uid}/crates`, { method: "POST", body: { username: name } });
    await pollJob(job, $("#digBar"));
    store.set("crates", [...new Set([...store.get("crates", []), name])]);
    state.crate = "d:" + name;
    $("#otherRow").classList.add("hidden");
    await buildCrateSel(); await refreshBase();
  } catch (e) { /* message shown in bar */ }
};

$$("#baseSeg button").forEach(b => b.onclick = async () => {
  $$("#baseSeg button").forEach(x => x.classList.toggle("on", x === b));
  $("#oneRow").classList.toggle("hidden", b.dataset.base !== "one");
  $("#kwRow").classList.toggle("hidden", b.dataset.base !== "kw");
  if (b.dataset.base === "one") return $("#oneRec").focus();
  if (b.dataset.base === "kw") return $("#kwInput").value ? kwFind() : $("#kwInput").focus();
  state.base = b.dataset.base; state.styleSel = {};
  await refreshBase();
});
function kwLabel(base) {
  const [m, kw] = base.slice(8).includes("|") ? base.slice(8).split("|") : ["popular", base.slice(8)];
  return `“${kw}”${m === "deep" ? " deep cuts" : m === "mix" ? " (mixed)" : ""}`;
}
async function kwFind() {
  const kw = $("#kwInput").value.trim(); if (!kw) return;
  state.base = `keyword:${state.kwMode || "popular"}|${kw}`; state.styleSel = {};
  $("#baseCount").textContent = "searching…";
  await refreshBase();
}
$("#kwGo").onclick = kwFind;
$("#kwMode").onclick = e => {
  const b = e.target.closest("[data-m]"); if (!b) return;
  state.kwMode = b.dataset.m;
  $$("#kwMode button").forEach(x => x.classList.toggle("on", x === b));
  if ($("#kwInput").value.trim()) kwFind();
};
$("#kwInput").onkeydown = e => { if (e.key === "Enter") kwFind(); };
$("#oneRec").onchange = async () => {
  const m = $("#oneRec").value.match(/\[(\d+)\]$/);
  if (m) { state.base = `release:${m[1]}`; await refreshBase(); }
};
// ---- narrowing: everything counts live against the base records ("37 of 517")
state.lo = { records: new Map(), artists: new Map(), labels: new Map() };
function resetNarrow() {
  state.styleSel = {}; state.lo = { records: new Map(), artists: new Map(), labels: new Map() };
  ["#baseText", "#yFrom", "#yTo", "#addedSince"].forEach(x => $(x).value = "");
  $("#fmtSel").value = "Any"; $("#folderOnly").value = ""; $("#folderEx").value = "";
}
function narrowParams() {
  const keep = Object.keys(state.styleSel).filter(k => state.styleSel[k] === "keep");
  const drop = Object.keys(state.styleSel).filter(k => state.styleSel[k] === "drop");
  const own = state.crate === "me";
  return { keep, drop, text: $("#baseText").value.trim(), year_from: Number($("#yFrom").value) || null, year_to: Number($("#yTo").value) || null,
    format: $("#fmtSel").value, folder_only: own ? Number($("#folderOnly").value) || null : null,
    folder_exclude: own ? Number($("#folderEx").value) || null : null, added_since: own ? $("#addedSince").value || null : null,
    leave_out_records: [...state.lo.records.keys()], leave_out_artists: [...state.lo.artists.keys()], leave_out_labels: [...state.lo.labels.keys()] };
}
function narrowedRecords() {
  const p = narrowParams(), recs = state.baseInfo?.records || [];
  const keep = new Set(p.keep), drop = new Set(p.drop), t = p.text.toLowerCase();
  return recs.filter(r => {
    const st = new Set(r.styles);
    if (keep.size && ![...keep].some(x => st.has(x))) return false;
    if (drop.size && [...drop].some(x => st.has(x))) return false;
    if (t && ![r.title, ...r.artists.map(a => a.name), ...r.labels.map(l => l.name)].join(" ").toLowerCase().includes(t)) return false;
    if (p.year_from && (!r.year || r.year < p.year_from)) return false;
    if (p.year_to && (!r.year || r.year > p.year_to)) return false;
    if (p.format && p.format !== "Any" && !r.formats.includes(p.format)) return false;
    if (p.folder_only && r.folder !== p.folder_only) return false;
    if (p.folder_exclude && r.folder === p.folder_exclude) return false;
    if (p.added_since && (r.added || "") < p.added_since) return false;
    if (state.lo.records.has(r.id) || r.artists.some(a => state.lo.artists.has(a.id)) || r.labels.some(l => state.lo.labels.has(l.id))) return false;
    return true;
  });
}
function updateCount() {
  const total = state.baseInfo?.records?.length || 0, n = narrowedRecords().length;
  const narrowed = n !== total;
  $("#baseCount").textContent = narrowed ? `${n} of ${total}` : `all ${total}`;
  $("#baseCount").classList.toggle("err", narrowed && n === 0);
  $("#clearBase").classList.toggle("hidden", !narrowed);
  const lo = [...[...state.lo.records].map(([id, n]) => ["records", id, n]), ...[...state.lo.artists].map(([id, n]) => ["artists", id, n]), ...[...state.lo.labels].map(([id, n]) => ["labels", id, n])];
  $("#loChips").innerHTML = lo.map(([k, id, n]) => `<span class="tag" data-k="${k}" data-id="${id}" title="Put back">✕ ${esc(n)}</span>`).join("");
}
["#baseText", "#yFrom", "#yTo", "#addedSince"].forEach(x => $(x).addEventListener("input", updateCount));
["#fmtSel", "#folderOnly", "#folderEx"].forEach(x => $(x).addEventListener("change", updateCount));
$("#clearBase").onclick = () => { resetNarrow(); renderStyleChips(); };
$("#loChips").onclick = e => { const t = e.target.closest(".tag"); if (t) { state.lo[t.dataset.k].delete(Number(t.dataset.id)); updateCount(); } };

// ---- browse the crate (leave things out)
let brTab = "records";
$("#browseBtn").onclick = () => { $("#browseModal").classList.remove("hidden"); $("#brQ").value = ""; renderBrowse(); $("#brQ").focus(); };
$("#brClose").onclick = () => $("#browseModal").classList.add("hidden");
$("#browseModal").onclick = e => { if (e.target.id === "browseModal") $("#browseModal").classList.add("hidden"); };
$$("#brTabs button").forEach(b => b.onclick = () => { brTab = b.dataset.t; $$("#brTabs button").forEach(x => x.classList.toggle("on", x === b)); renderBrowse(); });
$("#brQ").oninput = () => renderBrowse();
function renderBrowse() {
  const recs = state.baseInfo?.records || [], q = $("#brQ").value.toLowerCase();
  let rows;
  if (brTab === "records") {
    rows = recs.filter(r => !q || [r.title, ...r.artists.map(a => a.name), ...r.labels.map(l => l.name)].join(" ").toLowerCase().includes(q)).slice(0, 400)
      .map(r => ({ id: r.id, name: `${r.artists.map(a => a.name).join(", ")} — ${r.title}`, sub: [r.labels[0]?.name, r.year].filter(Boolean).join(" · "), thumb: r.thumb, label: r.labels[0]?.name }));
  } else {
    const agg = new Map();
    recs.forEach(r => (brTab === "artists" ? r.artists : r.labels).forEach(x => { if (!x.id) return; const a = agg.get(x.id) || { id: x.id, name: x.name, n: 0 }; a.n++; agg.set(x.id, a); }));
    rows = [...agg.values()].filter(x => !q || x.name.toLowerCase().includes(q)).sort((a, b) => b.n - a.n).slice(0, 400)
      .map(x => ({ id: x.id, name: x.name, sub: `${x.n} record${x.n === 1 ? "" : "s"}` }));
  }
  const set = state.lo[brTab];
  $("#brList").innerHTML = rows.map(r => `<div class="brrow ${set.has(r.id) ? "out" : ""}" data-id="${r.id}" data-n="${esc(r.name)}">
      ${brTab === "records" ? thumbOr(r.thumb, r.label, "tthumb") : ""}<span class="tt">${esc(r.name)} <i>${esc(r.sub)}</i></span>
      <span class="pill">${set.has(r.id) ? "left out" : "leave out"}</span></div>`).join("") || `<p class="empty">Nothing matches.</p>`;
}
$("#brList").onclick = e => {
  const r = e.target.closest(".brrow"); if (!r) return;
  const set = state.lo[brTab], id = Number(r.dataset.id);
  set.has(id) ? set.delete(id) : set.set(id, r.dataset.n);
  renderBrowse(); updateCount();
};

// ---- discovery + options
const discHints = { 15: "Stays close: labels and artists you already return to, well-loved records.",
  45: "Mixes connections from your credits with deep cuts in your styles.",
  80: "Follows remixers, aliases and players further out; favors obscure records and new names." };
function setDisc(v) {
  $("#adv").value = v; store.set("adv", v);
  const near = [15, 45, 80].reduce((a, b) => Math.abs(b - v) < Math.abs(a - v) ? b : a);
  $$("#discSeg button").forEach(b => b.classList.toggle("on", Number(b.dataset.adv) === near));
  $("#discHint").textContent = discHints[near];
}
$$("#discSeg button").forEach(b => b.onclick = () => setDisc(Number(b.dataset.adv)));
$("#adv").oninput = () => setDisc(Number($("#adv").value));
$("#depthSel").value = store.get("depth", 2); $("#depthSel").onchange = e => store.set("depth", e.target.value);
for (const [id, key] of [["#optOwned", "optOwned"], ["#optSeen", "optSeen"], ["#optNew", "optNew"], ["#optVinyl", "optVinyl"]]) {
  $(id).checked = store.get(key, id === "#optOwned");
  $(id).onchange = e => store.set(key, e.target.checked);
}
$("#resetSeen").onclick = async e => { e.preventDefault(); await api(`/api/users/${state.uid}/shown`, { method: "DELETE" }); $("#digDone").textContent = "Shown history cleared."; };

function effectiveBase() { return state.crate.startsWith("d:") ? "collection" : state.base; }

async function refreshBase() {
  let info;
  try { info = await api(`/api/users/${state.uid}/base?crate=${encodeURIComponent(state.crate)}&base=${encodeURIComponent(effectiveBase())}`); }
  catch (e) { $("#baseCount").textContent = ""; $("#styleChips").innerHTML = `<span class="hint">${esc(e.message)}</span>`; return; }
  if (state.baseInfo && (state.baseKey !== state.crate + "|" + effectiveBase())) state.lo = { records: new Map(), artists: new Map(), labels: new Map() };
  state.baseKey = state.crate + "|" + effectiveBase();
  state.baseInfo = info;
  $("#ownOnly").classList.toggle("hidden", state.crate !== "me" || !["collection", "both"].includes(effectiveBase()));
  $("#ownStat").textContent = `${info.owned} owned · ${info.wanted} wanted`;
  $("#syncStat").textContent = `Loaded ${ago(info.last_sync)}`;
  const v = info.value;
  $("#valueStat").textContent = v ? `Collection value ${v.minimum} – ${v.maximum} · median ${v.median}` : "";
  $("#fmtSel").innerHTML = `<option>Any</option>` + info.formats.map(f => `<option>${esc(f.name)}</option>`).join("");
  renderStyleChips();
}

function renderStyleChips() {
  const info = state.baseInfo; if (!info) return;
  $("#styleChips").innerHTML = info.styles.map(s => {
    const st = state.styleSel[s.name] || "";
    return `<button class="${st}" data-s="${esc(s.name)}">${esc(s.name)}<small>${s.count}</small></button>`;
  }).join("") || `<span class="hint">No style data yet.</span>`;
  updateCount();
}
$("#styleChips").onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  const s = b.dataset.s, cur = state.styleSel[s];
  if (!cur) state.styleSel[s] = "keep"; else if (cur === "keep") state.styleSel[s] = "drop"; else delete state.styleSel[s];
  renderStyleChips();
};

const advWord = v => v < 30 ? "Familiar" : v < 65 ? "Balanced discovery" : "Down the hole";

async function loadPastDigs() {
  const digs = await api(`/api/users/${state.uid}/digs`);
  state.digList = digs;
  $("#pastSel").innerHTML = `<option value="">—</option>` + digs.map(d =>
    `<option value="${d.id}">${d.name ? "★ " + esc(d.name) : esc(digAutoTitle(d.params))} · ${d.count} · ${fmtWhen(d.created_at)}</option>`).join("");
}
$("#pastSel").onchange = async e => { if (e.target.value) { const d = await api(`/api/digs/${e.target.value}`); state.resStyle = "All"; renderDig(d); } };

async function runDig() {
  $("#digBtn").disabled = true;
  $("#digEmpty").classList.add("hidden");
  const eb = effectiveBase();
  const base_label = eb.startsWith("release:") ? ($("#oneRec").value || "").replace(/ \[\d+\]$/, "") :
    eb.startsWith("folder:") ? $("#folderOnly").selectedOptions[0]?.textContent : eb.startsWith("keyword:") ? kwLabel(eb) : (eb.startsWith("artist:") || eb.startsWith("label:")) ? state.baseName : null;
  const params = { crate: state.crate, base: eb, base_label, ...narrowParams(),
    skip_owned: $("#optOwned").checked, skip_seen: $("#optSeen").checked, new_only: $("#optNew").checked, vinyl_only: $("#optVinyl").checked,
    adventure: $("#adv").value / 100, depth: Number($("#depthSel").value) };
  $("#digDone").textContent = "";
  try {
    const job = await api(`/api/users/${state.uid}/dig`, { method: "POST", body: params });
    const out = await pollJob(job, $("#digBar"));
    out.params = params;
    state.resStyle = "All";
    const st = out.stats;
    if (st) $("#digDone").textContent = `Done. ${st.results} records pulled from ${st.threads} threads: ${st.new_artists} by artists new to you, ${st.new_labels} on labels you don't have.\n${st.calls} Discogs calls, ${st.cached} answered from the cache.`;
    renderDig(out);
    loadPastDigs();
    if ($("#loadDetails").checked) loadDetails();
  } catch (e) {
    progressBar($("#digBar"), 1, "⚠ " + e.message);
  } finally { $("#digBtn").disabled = false; }
}
$("#digBtn").onclick = runDig;

// ---------------------------------------------------------------- dig results
// Names for digs: your own name if you gave one, otherwise a description built from how it was dug.
function digAutoTitle(p) {
  p = p || {};
  const who = !p.crate || p.crate === "me" ? "" : p.crate.startsWith("d:") ? `${p.crate.slice(2)}'s ` :
    `${state.users.find(u => "u:" + u.id === p.crate)?.name || "A friend"}'s `;
  const b = p.base || p.seed || "collection";
  let what = { collection: "Collection", want: "Wantlist", both: "Collection + wantlist", found: "Finds" }[b];
  if (!what) {
    const [k] = b.split(":");
    what = p.base_label ? (k === "release" ? `“${p.base_label}”` : p.base_label) : { release: "One record", folder: "A folder", artist: "An artist", label: "A label" }[k] || b;
    if (k === "artist" || k === "label") what = `${what} (${k})`;
  }
  return `${who}${who ? what.toLowerCase() : what} · ${advWord((p.adventure ?? 0.45) * 100)}`;
}
function digNarrowing(p) {
  p = p || {}; const bits = [];
  if ((p.keep || []).length) bits.push(`only ${p.keep.join(", ")}`);
  if ((p.drop || []).length) bits.push(`minus ${p.drop.join(", ")}`);
  if (p.text) bits.push(`“${p.text}”`);
  if (p.year_from || p.year_to) bits.push(`${p.year_from || "…"}–${p.year_to || "…"}`);
  if (p.format && p.format !== "Any") bits.push(p.format);
  if (p.added_since) bits.push(`added since ${p.added_since}`);
  const lo = (p.leave_out_records || []).length + (p.leave_out_artists || []).length + (p.leave_out_labels || []).length;
  if (lo) bits.push(`${lo} left out`);
  if (p.new_only) bits.push("new artists only");
  if (p.vinyl_only) bits.push("vinyl");
  return bits.join(" · ");
}
const depthWord = d => ({ 1: "Quick", 2: "Normal", 3: "Deep" }[d] || "");
const fmtWhen = t => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

function baseLabel(p) {
  const crate = !p.crate || p.crate === "me" ? "your" : p.crate.startsWith("d:") ? `${p.crate.slice(2)}'s` :
    `${state.users.find(u => "u:" + u.id === p.crate)?.name || "a friend"}'s`;
  const b = p.base || p.seed || "collection";
  if (b.startsWith("keyword:")) return `Discogs vinyl matching ${kwLabel(b)}`;
  if (b.startsWith("artist:") || b.startsWith("label:")) return `${state.baseName || "this " + b.split(":")[0]} (${b.split(":")[0]})`;
  const what = b === "want" ? "wantlist" : b === "both" ? "collection + wantlist" : b.startsWith("release:") ? "one record" :
    b.startsWith("folder:") ? "folder" : b === "found" ? "finds" : "collection";
  return `${crate} ${what}`;
}


function renderDigName() {
  const d = state.dig, el = $("#digName");
  if (!d || !(d.results || []).length) return el.classList.add("hidden");
  el.classList.remove("hidden");
  const p = d.params || {};
  const sub = [digNarrowing(p), depthWord(p.depth), d.created_at ? fmtWhen(d.created_at) : "just now"].filter(Boolean).join(" · ");
  el.innerHTML = `<b>${esc(d.name || digAutoTitle(p))}</b>
    <button class="more" id="digRename">${d.name ? "✎ Rename" : "✎ Name this dig"}</button>
    <span class="hint" style="margin:0;flex-basis:100%">${esc(sub)}</span>`;
  $("#digRename").onclick = () => {
    el.querySelector("b").outerHTML = `<input id="digNameIn" value="${esc(d.name || "")}" placeholder="${esc(digAutoTitle(p))}">`;
    const inp = $("#digNameIn"); inp.focus(); inp.select();
    const save = async () => {
      if (!d.dig_id) return renderDigName();
      const r = await api(`/api/digs/${d.dig_id}`, { method: "PATCH", body: { name: inp.value } });
      d.name = r.name; renderDigName(); loadPastDigs();
    };
    inp.onkeydown = e => { if (e.key === "Enter") save(); if (e.key === "Escape") renderDigName(); };
    inp.onblur = save;
  };
}

function renderDig(out) {
  state.dig = out;
  renderDigName();
  const p = out.profile || {}, params = out.params || {};
  const filtered = (params.leave_out_records || []).length || (params.leave_out_artists || []).length || (params.leave_out_labels || []).length || params.folder_only || params.folder_exclude || params.added_since || (params.keep || []).length || (params.drop || []).length || params.text || params.year_from || params.year_to || (params.format && params.format !== "Any");
  $("#basedOn").textContent = out.results?.length
    ? `Based on ${filtered ? "" : "all "}${out.base_count ?? p.records} records ${(params.base || "").startsWith("keyword:") ? "from" : "in"} ${baseLabel(params)}${filtered ? " (narrowed)" : ""} · ${advWord((params.adventure ?? 0.4) * 100)}`
    : "";
  $("#taste").classList.toggle("hidden", !out.results?.length);
  $("#tasteLine").textContent = `${p.records} records · ${(p.styles || []).slice(0, 3).map(s => s.name).join(", ")}`;
  const list = (title, xs) => `<div><h5>${title}</h5><ol>${(xs || []).map(x => `<li>${esc(x.name)} <span>${x.weight}</span></li>`).join("")}</ol></div>`;
  $("#tasteBody").innerHTML = list("Labels you return to", p.labels) + list("People in your credits", p.credits) +
    list("Artists", p.artists) + list("Styles you play", p.styles) +
    `<div style="grid-column:1/-1"><h5>Threads pulled this dig</h5><span class="muted">${(out.threads || []).map(esc).join(" · ")}</span></div>`;
  renderResults();
}

function visibleResults() {
  let rs = (state.dig?.results || []).slice();
  if (state.resStyle !== "All") rs = rs.filter(r => (r.styles || []).includes(state.resStyle) || (r.genres || []).includes(state.resStyle));
  const sort = $("#sortSel").value;
  const ratio = r => r.have ? r.want / r.have : -1;
  // Records without the number (lean results) sort to the end; "Load ratings & prices" fills them in.
  const by = { score: r => -r.score, newart: r => (r.new_artist ? 0 : 1e6) - r.score, want: r => -(r.want ?? -1),
               demand: r => -((r.want ?? 0) + (r.have ?? 0)) || 1, ratio: r => -ratio(r),
               rated: r => r.rating ? -(r.rating * 100 + Math.min(r.votes || 0, 99)) : 1e9,
               cheap: r => r.lowest_price ?? 1e9, fewsale: r => r.num_for_sale ?? 1e9, rare: r => r.have ?? 1e9,
               new: r => -(r.year || 0), old: r => r.year || 9999 }[sort];
  if (sort === "artist") rs.sort((a, b) => (a.artist || "").localeCompare(b.artist || "") || (a.title || "").localeCompare(b.title || ""));
  else rs.sort((a, b) => by(a) - by(b));
  const needs = ["want", "demand", "ratio", "rated", "cheap", "fewsale", "rare"].includes(sort);
  $("#sortHint").textContent = needs && rs.some(r => r.lean) ? "Tick Load ratings & prices to rank every result" : "";
  return rs;
}

function renderResults() {
  const all = state.dig?.results || [];
  const counts = {};
  all.forEach(r => (r.styles || []).forEach(s => counts[s] = (counts[s] || 0) + 1));
  const top = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 10).map(x => x[0]);
  $("#resStyles").innerHTML = all.length ? ["All", ...top].map(s => `<button class="${s === state.resStyle ? "on" : ""}" data-s="${esc(s)}">${esc(s)}</button>`).join("") : "";
  const rs = visibleResults();
  $("#toolbar").classList.toggle("hidden", !all.length);
  $("#resCount").textContent = all.length ? `${rs.length} suggestions` : "";
  $("#results").innerHTML = rs.map(rcardHTML).join("");
  $("#digEmpty").classList.toggle("hidden", all.length > 0);
  if (state.dig && !all.length) $("#digEmpty").textContent = "Nothing turned up. Try more adventurous, deeper, or a wider base.";
}
$("#resStyles").onclick = e => { const b = e.target.closest("button"); if (b) { state.resStyle = b.dataset.s; renderResults(); } };
$("#sortSel").onchange = renderResults;
$("#loadDetails").checked = store.get("loadDetails", false);
$("#loadDetails").onchange = e => { store.set("loadDetails", e.target.checked); if (e.target.checked) loadDetails(); };

async function loadDetails() {
  const lean = (state.dig?.results || []).filter(r => r.lean).map(r => r.id);
  if (!lean.length) return;
  try {
    const job = await api(`/api/users/${state.uid}/enrich`, { method: "POST", body: { ids: lean, dig_id: state.dig.dig_id } });
    const got = await pollJob(job, $("#digBar"));
    state.dig.results.forEach(r => { const g = got[r.id]; if (g) { Object.entries(g).forEach(([k, v]) => { if (v != null && !(Array.isArray(v) && !v.length && r[k]?.length)) r[k] = v; }); r.lean = false; } });
    renderResults();
  } catch (e) { console.error(e); }
}

function tracksHTML(r) {
  if (r.lean || !r.tracklist) return `<div class="tracks"><button class="more" data-act="loadtracks">Show tracks ⌄</button></div>`;
  if (!r.tracklist.length) return "";
  const max = r._allTracks ? 99 : 6;
  const rows = r.tracklist.slice(0, max).map(t => {
    const saved = state.digital[`${r.id}:${t.position}`];
    const now = player.rec?.id === r.id && player.track === t.position;
    return `<div class="trk ${now ? "playing" : ""}" data-act="track" data-pos="${esc(t.position)}" title="${srcTip(t)}">
      ${srcIcon(t)}<span class="pos">${esc(t.position)}</span>
      <span class="tt">${t.artist ? `<i>${esc(t.artist)} – </i>` : ""}${esc(t.title)}</span>${keyed(t, r.id, true)}<span class="dur">${esc(t.duration || "")}</span>
      <button class="dg" data-act="tnext" data-pos="${esc(t.position)}" title="Play next, without stopping what's playing">${QNEXT}</button>
      <button class="dg" data-act="tset" data-pos="${esc(t.position)}" title="Add this track to a set">＋</button>
      <button class="dg ${saved ? "on" : ""}" data-act="dtrack" data-pos="${esc(t.position)}" title="${saved ? "In your digital crate" : "Save this track to your digital crate"}">${USB}</button></div>`;
  }).join("");
  const more = r.tracklist.length > max ? `<button class="more" data-act="moretracks">+${r.tracklist.length - max} more</button>` : "";
  return `<div class="tracks">${rows}${more}</div>`;
}

function rerenderCard(r) {
  const el = $(`#results .rcard[data-id="${r.id}"]`);
  if (el) el.outerHTML = rcardHTML(r);
}

async function fillRecord(r) {
  const full = await api(`/api/users/${state.uid}/release/${r.id}`);
  Object.entries(full).forEach(([k, v]) => { if (v != null && !(Array.isArray(v) && !v.length && r[k]?.length)) r[k] = v; });
  r.lean = false;
}

async function toggleDigital(r, pos = "", title = "", artist = "") {
  const key = `${r.id}:${pos}`;
  if (state.digital[key]) state.digital = (await api(`/api/users/${state.uid}/digital/${state.digital[key]}${pos ? "" : "?record=1"}`, { method: "DELETE" })).keys;
  else state.digital = (await api(`/api/users/${state.uid}/digital`, { method: "POST",
    body: { release_id: r.id, track_position: pos, track_title: title, track_artist: artist } })).keys;
}

// 🇺🇸 links to Discogs' marketplace filtered to US sellers. Cards cover every pressing of the record (its master);
// the pressing picker links each exact pressing. (The API can't tell us seller locations, so it's a link, not a status.)
const US = "ships_from=United+States";
const vinylOnly = () => store.get("vinylOnly", true);
function usFlag(r, exact) {
  const all = !exact && r.master_id;
  const vf = vinylOnly() ? "&format=Vinyl" : "";
  const href = all ? `https://www.discogs.com/sell/list?master_id=${r.master_id}&${US}${vf}` : `https://www.discogs.com/sell/release/${r.id}?${US}`;
  const tip = all ? `US sellers, all ${vinylOnly() ? "vinyl " : ""}pressings of this record (opens Discogs)` : "US sellers, this exact pressing (opens Discogs)";
  return `<a class="usflag" href="${href}" target="_blank" rel="noopener" title="${tip}">🇺🇸${all ? "<sup>all</sup>" : ""}</a>`;
}

function rcardHTML(r, o = {}) {
  const loved = state.wants.has(r.id) || r._lovedPressing;
  const ratio = r.have ? r.want / r.have : null;
  const chipTags = (r.chips || []).map(c => {
    if (typeof c === "string") c = { t: c, c: c.startsWith("On ") ? "on" : "via" };   // digs saved before v6
    if (c.k === "kw") return `<span class="tag kw" title="Matches your keyword">${esc(c.t)}</span>`;
    return c.k ? `<a class="tag ${c.c || "via"} ent-l" data-ek="${c.k}" data-eid="${c.id || ""}" data-en="${esc(c.name || "")}" title="Open ${esc(c.name || "")}">${esc(c.t)}</a>`
               : `<span class="tag ${c.c || "via"}">${esc(c.t)}</span>`;
  }).join("");
  const styleTags = (r.styles || []).slice(0, 3).map(s => `<a class="tag style-l" data-style="${esc(s)}" title="Show only ${esc(s)} in these results">${esc(s)}</a>`).join("");
  return `<div class="rcard ${o.sheet ? "sheetcard" : ""}" data-id="${r.id}">${o.sheet ? `<button id="recClose" class="ghost sm closex">✕</button>` : ""}
    <div class="rtop">
      <div class="rthumb ${r.cover || r.thumb ? "" : "ini"}" data-art="${r.id}" title="${r.cover || r.thumb ? "Close up · all photos" : ""}" style="background-image:url('${esc(r.cover || r.thumb || "")}')">${r.cover || r.thumb ? "" : esc(initials(r.label || r.artist))}${r.score != null ? `<span class="badge">${r.score}</span>` : ""}</div>
      <div class="rinfo">
        <div class="artist">${artistLinks(r)}</div>
        <h4${o.sheet ? "" : ` class="rtitle" data-act="open" title="Open this record"`}>${esc(r.title)}</h4>
        <div class="meta">${[esc(r.year || ""), labelLink(r), esc(r.catno || "")].filter(Boolean).join(" · ")}</div>
        <div class="tags">${r.new_artist ? `<span class="tag new">NEW ARTIST</span>` : ""}${chipTags}${styleTags}</div>
        <div class="hw">
          <div><small>HAVE</small>${fmtNum(r.have)}</div>
          <div><small>WANT</small><span>${fmtNum(r.want)}${ratio != null ? ` · <span class="${ratio > 1 ? "hot" : ""}">${ratio.toFixed(1)}×</span>` : ""}</span></div>
          ${r.lowest_price ? `<div><small>FROM</small><span>$${Number(r.lowest_price).toFixed(2)}${r.num_for_sale ? ` · ${r.num_for_sale} for sale` : ""}
            ${usFlag(r)}</span></div>` : ""}
          ${r.rating ? `<div><small>RATED</small>★ ${Number(r.rating).toFixed(1)}</div>` : ""}
        </div>
        <div class="credits"><a class="credit" href="${esc(r.uri)}" target="_blank" title="${esc((r.reasons || []).join("\n"))}">Data provided by Discogs.</a>
          <a class="credit dlink" href="${esc(r.uri)}" target="_blank">Open on Discogs ↗</a></div>
      </div>
    </div>
    ${o.sheet && r.tracklist === undefined ? `<div class="tracks"><p class="muted">Loading tracks…</p></div>` : tracksHTML(o.sheet ? { ...r, _allTracks: true, lean: false } : r)}
    <div class="ractions">
      <button class="digfrom" data-act="digfrom">⛏ Dig from</button>
      ${o.sheet ? "" : `<button class="icon" data-act="play" title="Play all tracks">▶</button>`}
      ${o.owned ? `<span class="ownpill" title="In your collection">✓ In your collection</span>` : `<button class="icon ${loved ? "loved" : ""}" data-act="love" title="Discogs wantlist: ${o.kind === "want" ? "remove or re-add" : "pick a pressing"}">${loved ? "♥" : "♡"}</button>`}
      <button class="icon dcrate ${state.digital[r.id + ":"] ? "on" : ""}" data-act="drec" title="Save to your Digital Crates (local, not Discogs)">${USB}</button>
      <button class="icon" data-act="set" title="Add to a set">＋</button>
      ${o.sheet ? `<button class="icon" data-act="label" title="Print a label with BPM and key" aria-label="Print a label">${LABELI}</button>` : ""}
      ${o.kind === "found" ? `<button class="icon" data-act="bought" title="${r.status === "bought" ? "Mark as not bought" : "I bought it"}">${r.status === "bought" ? "↺" : "✓"}</button>` : ""}
      ${o.sheet ? "" : `<button class="icon" data-act="dismiss" title="Not for me — never show again">✕</button>`}
    </div>
  </div>`;
}

// shared card actions (dig results, library, found)
function wireCards(container, list) {
  container.onclick = async e => {
    const btn = e.target.closest("[data-act]");
    const cardEl = e.target.closest(".card, .rcard");
    if (!btn || !cardEl) return;
    const id = Number(cardEl.dataset.id);
    const r = list().find(x => x.id === id);
    const act = btn.dataset.act;
    const isR = cardEl.classList.contains("rcard");
    if (act === "open") return openRecord(r, state.collCache?.some(x => x.id === r.id) ? "collection" : state.wants.has(r.id) ? "want" : "search");
    try {
      if (act === "tnext") { e.stopPropagation(); return queueNext(r, btn.dataset.pos); }
      if (act === "dtrack") {
        e.stopPropagation();
        const t = r.tracklist.find(t => t.position === btn.dataset.pos);
        await toggleDigital(r, t.position, t.title, t.artist || "");
        return isR ? rerenderCard(r) : null;
      }
      if (act === "tset") { e.stopPropagation(); return openSetModal(r, btn.dataset.pos); }
      if (act === "track") return playTrack(r, r.tracklist.find(t => t.position === btn.dataset.pos));
      if (act === "drec") { await toggleDigital(r); return isR ? rerenderCard(r) : (container === $("#library") ? renderLibrary() : null); }
      if (act === "loadtracks") { btn.textContent = "Loading…"; await fillRecord(r); return rerenderCard(r); }
      if (act === "moretracks") { r._allTracks = true; return rerenderCard(r); }
      if (act === "love" && isR) return openPressings(r);
      if (act === "play") play(r);
      if (act === "love") {
        if (state.wants.has(id)) { await api(`/api/users/${state.uid}/want/${id}`, { method: "DELETE" }); state.wants.delete(id); }
        else { await api(`/api/users/${state.uid}/want/${id}`, { method: "POST" }); state.wants.add(id); }
        const on = state.wants.has(id);
        btn.classList.toggle("loved", on);
        if (btn.classList.contains("icon")) btn.textContent = on ? "♥" : "♡";
      }
      if (act === "dismiss") { await api(`/api/users/${state.uid}/dismiss/${id}`, { method: "POST" }); cardEl.classList.add("gone"); }
      if (act === "set") openSetModal(r);
      if (act === "digfrom") await digFrom(r);
      if (act === "bought") {
        r.status = r.status === "bought" ? "wanted" : "bought";
        await api(`/api/users/${state.uid}/found/${id}`, { method: "POST", body: { status: r.status } });
        loadLibrary();
      }
    } catch (err) { alert(err.message); }
  };
}
wireCards($("#results"), () => state.dig?.results || []);

async function digFrom(r) {
  show("dig");
  state.crate = "me"; $("#crateSel").value = "me";
  state.base = `release:${r.id}`; state.styleSel = {};
  $$("#baseSeg button").forEach(x => x.classList.toggle("on", x.dataset.base === "one"));
  $("#oneRow").classList.remove("hidden");
  $("#oneRec").value = `${r.artist} — ${r.title} [${r.id}]`;
  await refreshBase().catch(() => {});
  window.scrollTo({ top: 0, behavior: "smooth" });
  await runDig();
}

$("#playAll").onclick = () => playAll(visibleResults());
$("#shuffleAll").onclick = () => playAll(visibleResults(), true);

// ---------------------------------------------------------------- library + found (simple cards)
function cardHTML(r, opts = {}) {
  const loved = state.wants.has(r.id);
  const chips = (r.styles || []).slice(0, 4).map(s => `<span class="chip">${esc(s)}</span>`).join("");
  const meta = [r.label, r.catno, r.year || "", r.format].filter(Boolean).map(esc).join(" · ");
  const stat = r.have != null ? `${fmtNum(r.have)} have · ${fmtNum(r.want)} want${r.lowest_price ? ` · from $${Number(r.lowest_price).toFixed(2)}` : ""}` : "";
  return `<div class="card" data-id="${r.id}">
    <div class="cover" style="background-image:url('${esc(r.cover || r.thumb || "")}')">
      <button class="play" data-act="play" title="Play">▶</button>
    </div>
    <div class="body">
      <div class="artist">${esc(r.artist)}</div>
      <h4>${esc(r.title)}</h4>
      <div class="meta">${meta}</div>
      ${stat ? `<div class="meta">${stat}</div>` : ""}
      <div class="chips">${chips}</div>
      ${opts.status ? `<div class="meta ${r.status === "bought" ? "status-bought" : ""}">${r.status === "bought" ? "✓ bought" : r.status === "heard" ? "♪ heard" : "♥ on wantlist"}</div>` : ""}
    </div>
    <div class="foot">
      ${opts.noLove ? "" : `<button data-act="love" class="${loved ? "loved" : ""}" title="Discogs wantlist">♥</button>`}
      <button data-act="drec" class="${state.digital[r.id + ":"] ? "on" : ""}" title="Save to your Digital Crates (local, not Discogs)">${USB}</button>
      <button data-act="set" title="Add to a set">＋</button>
      ${opts.digFrom ? `<button data-act="digfrom" title="Dig from this record">⛏</button>` : ""}
      ${opts.status ? `<button data-act="bought" title="Mark bought">${r.status === "bought" ? "↺" : "✓"}</button>` : ""}
      <a href="${esc(r.uri)}" target="_blank" title="Open on Discogs"><button>↗</button></a>
    </div>
  </div>`;
}

// ---------------------------------------------------------------- collections (collection / wantlist / found)
const lib = { shown: [], kind: "collection", all: { collection: [], want: [], found: [] }, styles: new Set(), seed: Math.random() };

async function loadLibrary() {
  const [c, w, f] = await Promise.all([
    api(`/api/users/${state.uid}/library?kind=collection`), api(`/api/users/${state.uid}/library?kind=want`),
    api(`/api/users/${state.uid}/found`)]);
  lib.all = { collection: c, want: w, found: f };
  state.lib = [...c, ...w, ...f];
  if (player.rec) { const x = state.lib.find(r => r.id === player.rec.id); if (x) { player.rec.tracklist = x.tracklist || player.rec.tracklist; } }      // BPMs found since
  $$("#libTabs [data-kind]").forEach(b => {
    const n = lib.all[b.dataset.kind].length;
    b.textContent = `${{ collection: "Collection", want: "Wantlist", found: "Found" }[b.dataset.kind]} · ${n}`;
    b.classList.toggle("on", b.dataset.kind === lib.kind);
  });
  renderSide(); renderLibrary();
}

function topN(list, fn, n = 3) {
  const c = {};
  list.forEach(r => [].concat(fn(r) || []).forEach(k => { if (k) c[k] = (c[k] || 0) + 1; }));
  return Object.entries(c).sort((a, b) => b[1] - a[1]).slice(0, n);
}

function renderLibrary() {
  const all = lib.all[lib.kind];
  const styles = topN(all, r => r.styles, 14);
  const labels = topN(all, r => r.label);
  const decade = topN(all, r => r.year ? `${Math.floor(r.year / 10) * 10}s` : null, 1)[0];
  const v = lib.kind === "collection" && state.baseInfo?.value;
  $("#libSummary").innerHTML = !all.length ? "" : v ? `Worth about <b>${esc(v.median)}</b>, somewhere between ${esc(v.minimum)} and ${esc(v.maximum)}`
    : esc([styles.length ? `Mostly ${styles.slice(0, 3).map(x => x[0]).join(", ")}` : "", labels.length ? `top labels ${labels.map(x => x[0]).join(", ")}` : "", decade ? `most from the ${decade[0]}` : ""].filter(Boolean).join(" · "));
  const canGo = parseFloat(nowTrack()?.bpm); if (!canGo) shelf.goes = false;
  $("#libStyles").innerHTML = (canGo ? `<button data-goes="1" class="${shelf.goes ? "on" : ""}" title="Close in tempo, and a key that fits">Goes with this</button>` : "") + styles.map(([n, c]) => `<button class="${lib.styles.has(n) ? "on" : ""}" data-s="${esc(n)}">${esc(n)} · ${c}</button>`).join("");
  const f = $("#libFilter").value.toLowerCase();
  let list = all.filter(r => (!f || [r.artist, r.title, r.label, r.catno].join(" ").toLowerCase().includes(f)) &&
    (!lib.styles.size || (r.styles || []).some(x => lib.styles.has(x))) && (!shelf.goes || goesWith(r)));
  const sort = $("#libSort").value;
  const str = k => (a, b) => String(a[k] || "").localeCompare(String(b[k] || ""));
  const hash = id => Math.sin(id * 9301 + lib.seed * 49297) % 1;
  const sorts = { added: (a, b) => String(b.added || b.found_at || "").localeCompare(String(a.added || a.found_at || "")),
    artist: str("artist"), title: str("title"), label: str("label"), new: (a, b) => (b.year || 0) - (a.year || 0),
    old: (a, b) => (a.year || 9999) - (b.year || 9999), shuffle: (a, b) => hash(a.id) - hash(b.id),
    bpm: (a, b) => (loBpm(a) || 999) - (loBpm(b) || 999), price: (a, b) => (b.lowest_price || 0) - (a.lowest_price || 0) };
  list = list.slice().sort(sorts[sort]);
  $("#libCount").textContent = `${list.length} shown`;
  lib.shown = list;
  const rows = shelf.view === "list";
  $("#library").className = rows ? "lrows" : "tiles"; $(".libsize").classList.toggle("hidden", rows);
  $$("#libViewSeg button").forEach(b => b.classList.toggle("on", b.dataset.v === shelf.view));
  $("#library").innerHTML = !list.length ? `<p class="empty">${lib.kind === "found" && !all.length ? "Nothing found yet. ♡ a pressing while digging and it lands here." : shelf.goes ? "Nothing here goes with it yet. Records need a BPM to show up." : all.length ? "Nothing matches that." : "Nothing here."}</p>`
    : rows ? listHead + list.map(rowHTML).join("") : list.map(r => `<div class="tile" data-id="${r.id}">
      <div class="cv ${r.cover || r.thumb ? "" : "ini"}" style="background-image:url('${esc(r.cover || r.thumb || "")}')">${r.cover || r.thumb ? "" : esc(initials(r.label || r.artist))}
        ${lib.kind === "found" ? `<span class="st ${r.status}">${r.status === "bought" ? "✓ BOUGHT" : r.status === "heard" ? "♪ HEARD" : "♥ WANTED"}</span>` : ""}</div>
      <b>${esc(r.title)}</b><span>${esc(r.artist)}</span><small>${[r.year, r.label].filter(Boolean).map(esc).join(" · ")}</small></div>`).join("");
  markRow();
}
$("#libFilter").oninput = renderLibrary;
$("#libSort").onchange = renderLibrary;
{ // cover size, remembered on this device
  const size = $("#libSize"), set = v => $("#library").style.setProperty("--tile", v + "px");
  size.value = store.get("libTile", innerWidth <= 720 ? 110 : 150); set(size.value);
  size.oninput = () => { set(size.value); store.set("libTile", Number(size.value)); };
}
$("#libShuffle").onclick = () => { lib.seed = Math.random(); $("#libSort").value = "shuffle"; renderLibrary(); };
$("#libStyles").onclick = e => { const b = e.target.closest("button"); if (!b) return; if (b.dataset.goes) { shelf.goes = !shelf.goes; return renderLibrary(); } const n = b.dataset.s; lib.styles.has(n) ? lib.styles.delete(n) : lib.styles.add(n); renderLibrary(); };
$$("#libTabs [data-kind]").forEach(b => b.onclick = () => { lib.kind = b.dataset.kind; lib.styles.clear(); $$("#libTabs [data-kind]").forEach(x => x.classList.toggle("on", x === b)); renderLibrary(); });

// ---------------------------------------------------------------- record sheet (any record, from anywhere)
let rec = null;
async function openRecord(r, kind) {
  rec = { r, kind };
  $("#recModal").classList.remove("hidden");
  renderRecord();
  if (!r.tracklist || r.lean) { try { await fillRecord(r); renderRecord(); } catch {} }
}
// While a record pop-up is open, the player's controls live inside it (the video frame stays put:
// moving an iframe restarts it, so the video shrinks to a corner picture-in-picture instead).
function undockPlayer() {
  const m = $("#pMain");
  if (m && m.parentElement !== $("#player")) $("#player").prepend(m);
  document.body.classList.remove("docked");
}
function dockPlayer() {
  const slot = !$("#recModal").classList.contains("hidden") ? $("#recBody .pslot") : sideOn() ? $("#libSide .pslot") : null;      // in the pop-up, else beside the collection
  if (!slot || $("#player").classList.contains("hidden")) return undockPlayer();
  slot.appendChild($("#pMain"));
  document.body.classList.add("docked");
  // On narrower screens (iPad) the video would sit on top of the pop-up's controls, so tuck it away.
  if (innerWidth < 1200 && player.mode === "yt" && !player.forceVideo && player.queue[player.i]?.id) $("#pHideVid").click();
}
function renderRecord() {
  undockPlayer();
  const { r, kind } = rec;
  if (r.new_artist === undefined && state.collCache) {
    const own = new Set(state.collCache.flatMap(x => (x.artist || "").split(", ").map(a => a.toLowerCase())));
    if (kind !== "collection") r.new_artist = !(r.artist || "").split(", ").some(a => own.has(a.toLowerCase()));
  }
  $("#recBody").innerHTML = rcardHTML(r, { sheet: true, kind, owned: kind === "collection" });
  $(".sheetcard").insertAdjacentHTML("beforeend", `<div class="pslot"></div>`);
  $("#recClose").onclick = closeRecord;
  dockPlayer();
}
function closeRecord() { undockPlayer(); $("#recModal").classList.add("hidden"); dockPlayer(); }
$("#recModal").onclick = async e => {
  if (e.target.id === "recModal") return closeRecord();
  const b = e.target.closest("[data-act]"); if (!b || !rec) return;
  const { r, kind } = rec;
  const t = b.dataset.pos ? (r.tracklist || []).find(x => x.position === b.dataset.pos) : null;
  try {
    switch (b.dataset.act) {
      case "track": return playTrack(r, t);
      case "moretracks": case "loadtracks": return renderRecord();
      case "tset": e.stopPropagation(); return openSetModal(r, t.position);
      case "tnext": e.stopPropagation(); return queueNext(r, t.position);
      case "dtrack": e.stopPropagation(); await toggleDigital(r, t.position, t.title, t.artist || ""); return renderRecord();
      case "drec": await toggleDigital(r); return renderRecord();
      case "play": return play(r);
      case "set": return openSetModal(r);
      case "label": return openLabel(r);
      case "love":
        if (kind === "want") {   // already a specific pressing: toggle it directly
          if (state.wants.has(r.id)) { await api(`/api/users/${state.uid}/want/${r.id}`, { method: "DELETE" }); state.wants.delete(r.id); }
          else { await api(`/api/users/${state.uid}/want/${r.id}`, { method: "POST" }); state.wants.add(r.id); }
          return renderRecord();
        }
        return openPressings(r);
      case "digfrom": closeRecord(); return digFrom(r);
      case "bought":
        r.status = r.status === "bought" ? "wanted" : "bought";
        await api(`/api/users/${state.uid}/found/${r.id}`, { method: "POST", body: { status: r.status } });
        renderRecord(); return renderLibrary();
    }
  } catch (err) { alert(err.message); }
};

// ---------------------------------------------------------------- sets
async function loadSets() {
  state.sets = await api(`/api/users/${state.uid}/sets`);
  const u = state.users.find(u => u.id === state.uid);
  $("#collN").textContent = u?.collection ?? "";
  $("#setList").innerHTML = state.sets.map(s => `<li data-id="${s.id}" class="${s.id === state.setId ? "on" : ""}">${esc(s.name)}<span class="muted">${s.n}</span></li>`).join("");
  if (!state.setId && state.sets.length) state.setId = state.sets[0].id;
  if (state.setId) { await openSet(state.setId); $$("#setList li").forEach(li => li.classList.toggle("on", Number(li.dataset.id) === state.setId)); }
}
$("#goColl").onclick = () => show("library");
$("#setList").onclick = e => { const li = e.target.closest("li"); if (li) { state.setId = Number(li.dataset.id); state.selRow = null; loadSets(); } };
$("#newSetToggle").onclick = () => { $("#newSetRow").classList.toggle("hidden"); $("#newSetName").focus(); };
$("#newSetBtn").onclick = async () => {
  const name = $("#newSetName").value.trim(); if (!name) return;
  const s = await api(`/api/users/${state.uid}/sets`, { method: "POST", body: { name } });
  $("#newSetName").value = ""; $("#newSetRow").classList.add("hidden"); state.setId = s.id; loadSets();
};

const toSec = d => { const m = String(d || "").match(/^(\d+):(\d{2})$/); return m ? +m[1] * 60 + +m[2] : null; };
const fmtDur = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

async function openSet(sid) {
  state.set = await api(`/api/sets/${sid}`);
  if (state.deckSet !== sid) { state.deck = 0; state.deckSet = sid; }
  renderSet();
  $("#setSide").classList.remove("hidden");
  renderSide();
}

// ---- tempo + key helpers (Camelot wheel)
const CAM = { abm: "1A", "g#m": "1A", b: "1B", cb: "1B", ebm: "2A", "d#m": "2A", "f#": "2B", gb: "2B", bbm: "3A", "a#m": "3A",
  db: "3B", "c#": "3B", fm: "4A", ab: "4B", "g#": "4B", cm: "5A", eb: "5B", "d#": "5B", gm: "6A", bb: "6B", "a#": "6B",
  dm: "7A", f: "7B", am: "8A", c: "8B", em: "9A", g: "9B", bm: "10A", d: "10B", "f#m": "11A", gbm: "11A", a: "11B",
  dbm: "12A", "c#m": "12A", e: "12B" };
function camelot(k) {
  if (!k) return null;
  let s = String(k).trim().toLowerCase().replace(/♯/g, "#").replace(/♭/g, "b").replace(/\s+/g, "");
  const m = s.match(/^(\d{1,2})([ab])$/); if (m && +m[1] >= 1 && +m[1] <= 12) return { n: +m[1], l: m[2].toUpperCase() };
  s = s.replace(/minor|min/, "m").replace(/major|maj/, "");
  const c = CAM[s]; return c ? { n: parseInt(c), l: c.slice(-1) } : null;
}
function keyMatch(a, b) {
  const x = camelot(a), y = camelot(b);
  if (!x || !y) return null;
  if (x.n === y.n && x.l === y.l) return { ok: true, txt: "same key" };
  if (x.n === y.n) return { ok: true, txt: "relative major/minor" };
  const d = ((y.n - x.n) % 12 + 12) % 12;
  if (x.l === y.l && (d === 1 || d === 11)) return { ok: true, txt: d === 1 ? "+1 energy up" : "−1 energy down" };
  return { ok: false, txt: "keys clash" };
}
const camStr = k => { const c = camelot(k); return c ? `${c.n}${c.l}` : (k || ""); };
// Keys are stored as Camelot; Settings picks how they're shown: Camelot (8A), Musical (Am) or Open Key (1m).
const MUSICAL = { "1A": "A♭m", "2A": "E♭m", "3A": "B♭m", "4A": "Fm", "5A": "Cm", "6A": "Gm", "7A": "Dm", "8A": "Am", "9A": "Em", "10A": "Bm",
  "11A": "F♯m", "12A": "D♭m", "1B": "B", "2B": "F♯", "3B": "D♭", "4B": "A♭", "5B": "E♭", "6B": "B♭", "7B": "F", "8B": "C", "9B": "G",
  "10B": "D", "11B": "A", "12B": "E" };
const toOpenKey = c => { const m = String(c).match(/^(\d+)([AB])$/); return m ? `${((+m[1] - 8 + 12) % 12) + 1}${m[2] === "A" ? "m" : "d"}` : c; };
function fmtKey(k, how) {
  if (!k) return "";
  const c = camStr(k); if (!camelot(c)) return k;
  how = how || store.get("keyNote", "camelot");
  return how === "musical" ? MUSICAL[c] : how === "openkey" ? toOpenKey(c) : c;
}
const num = v => { const n = parseFloat(v); return isFinite(n) && n > 0 ? n : null; };
function masterOf(s) { return num(s.master_bpm) || num(s.items[0]?.bpm); }
function pitchPct(s, i) {
  const m = masterOf(s), b = num(s.items[i]?.bpm);
  if (!m || !b) return null;
  if (i === 0 && !num(s.master_bpm)) return 0;
  return (m / b - 1) * 100;
}
const fmtPct = p => p == null ? "—" : Math.abs(p) < 0.05 ? "±0%" : `${p > 0 ? "+" : "−"}${Math.abs(p).toFixed(1)}%`;
function transition(s, i) {
  const a = s.items[i], b = s.items[i + 1];
  if (!a || !b) return { head: "End of the set", sub: "" };
  const ba = num(a.bpm), bb = num(b.bpm);
  const need = [!ba || !bb ? "tempo" : "", !a.key || !b.key ? "key" : ""].filter(Boolean);
  const parts = [];
  if (ba && bb) {
    const m = num(s.master_bpm) || ba;
    parts.push(`${ba} → ${bb} BPM · pitch ${fmtPct((m / bb - 1) * 100)}`);
  }
  const km = keyMatch(a.key, b.key);
  if (km) parts.push(`${fmtKey(a.key)} → ${fmtKey(b.key)} · ${km.ok ? "✓" : "⚠"} ${km.txt}`);
  return { head: parts.length ? parts[0] : `Needs ${need.join(" and ")}`, sub: parts[1] || (need.length && parts.length ? `Needs ${need.join(" and ")}` : ""), warn: km && !km.ok };
}

function deckCard(it, label, right = false) {
  if (!it) return `<div class="deck ${right ? "right" : ""}"><div><h5>${label}</h5><div class="muted">—</div></div></div>`;
  const track = it.track_position ? `${esc(it.track_position)} ${esc(it.track_title || "")}` : "no track chosen";
  const img = thumbOr(it.thumb, it.label, "dthumb");
  return `<div class="deck ${right ? "right" : ""}">${right ? "" : img}<div style="min-width:0">
      <h5>${label}</h5><b>${esc(it.track_title || it.title)}</b>
      <span>${[it.artist, it.track_title ? it.title : "", it.catno].filter(Boolean).map(esc).join(" · ")} · ${track}</span>
      <span class="mono">${[it.bpm ? it.bpm + " BPM" : "", fmtKey(it.key)].filter(Boolean).join(" · ")}</span></div>${right ? img : ""}</div>`;
}

function renderSet() {
  const s = state.set;
  const n = s.items.length;
  if (state.deck >= n) state.deck = Math.max(0, n - 1);
  const styles = {}; s.items.forEach(i => (i.styles || []).forEach(x => styles[x] = (styles[x] || 0) + 1));
  const topStyles = Object.entries(styles).sort((a, b) => b[1] - a[1]).slice(0, 3).map(x => x[0]);
  const secs = s.items.reduce((t, i) => t + (toSec(i.duration) || 360), 0);
  const noTrack = s.items.filter(i => !i.track_position).length;
  const q = ($("#setSearch")?.value || "").toLowerCase();
  const d = state.deck, tr = transition(s, d);
  const playingHere = player.setMode && player.setMode.sid === s.id;
  const rows = s.items.map((it, i) => {
    if (q && ![it.artist, it.title, it.track_title, it.label, it.catno, ...(it.tags || [])].join(" ").toLowerCase().includes(q)) return "";
    const tracks = it.tracklist || [];
    const opts = `<option value="">Choose a track</option>` + tracks.map(t =>
      `<option value="${esc(t.position)}" ${t.position === it.track_position ? "selected" : ""}>${esc(t.position)} ${esc(t.title)}</option>`).join("") +
      (it.track_position && !tracks.find(t => t.position === it.track_position) ? `<option selected value="${esc(it.track_position)}">${esc(it.track_position)} ${esc(it.track_title)}</option>` : "");
    const p = pitchPct(s, i);
    const km = i > 0 ? keyMatch(s.items[i - 1].key, it.key) : null;
    const mix = i === 0 && !num(s.master_bpm) ? "start" : fmtPct(p);
    return `<tr data-id="${it.id}" draggable="true" class="${i === d ? "sel" : ""}">
      <td class="handle">⠿</td><td class="mono ${i === d ? "accent" : ""}">${i + 1}</td>
      <td>${thumbOr(it.thumb, it.label)}</td>
      <td><select data-f="track" class="${it.track_position ? "picked" : ""}">${opts}</select></td>
      <td class="ell">${esc(it.artist)}</td><td class="ell">${esc(it.title)}</td>
      <td class="tagcell" data-a="tags" title="Edit tags">${(it.tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join("") || `<span class="muted">🏷</span>`}</td>
      <td class="mono">${esc(it.catno || "")}</td><td class="mono">${esc(it.year || "")}</td>
      ${(() => { const m = it.meta || {}; const can = it.track_position ? ` data-meta-rid="${it.id}" data-meta-pos="${esc(it.track_position)}"` : "";
        const tip = it.track_position ? "Click to set or analyze BPM & key" : "Choose a track first";
        return `<td><button class="mcell meta-l ${m.bpm && m.bpm_ok === false ? "un" : ""}"${can} title="${tip}">${it.bpm ? (m.bpm_ok === false ? "~" : "") + esc(it.bpm) : "—"}</button></td>
          <td><button class="mcell meta-l ${km ? (km.ok ? "kok" : "kbad") : ""} ${m.key && m.key_ok === false ? "un" : ""}"${can} title="${km ? esc(km.txt) + " from the previous track" : tip}">${it.key ? (m.key_ok === false ? "~" : "") + esc(fmtKey(it.key)) : "—"}</button></td>`; })()}
      <td class="mono mix ${p != null && Math.abs(p) > 8 ? "warn" : ""}" title="${p != null && Math.abs(p) > 8 ? "More than ±8%: past most turntable pitch ranges" : "Pitch needed to sit at the master tempo"}">${mix}</td>
      <td class="mono">${it.duration ? esc(it.duration) : "~6:00"}</td>
      <td style="white-space:nowrap">${it.in_collection ? "" : `<span class="tobuy">to buy</span>`}
        <button data-a="deck" title="Put on the deck">${i === d ? "◉" : "○"}</button>
        <button data-a="play" title="Play the set from here">▶</button><button data-a="rm" title="Remove">✕</button></td></tr>`;
  }).join("");
  const segs = s.items.map((it, i) => `<div class="seg-t ${i === d ? "on" : ""}" data-i="${i}" style="flex:${toSec(it.duration) || 360}" title="${esc(it.artist)} — ${esc(it.track_title || it.title)}">
      <span>${i + 1}</span><small>${esc(it.track_title || it.title)}</small>${i === d && playingHere ? `<i class="fill" id="segFill"></i>` : ""}</div>`).join("");
  $("#setDetail").innerHTML = `
    <div class="sethead">
      <h2>${esc(s.name)}</h2>
      <div class="sub">${n} records${topStyles.length ? " · " + topStyles.map(esc).join(", ") : ""}</div>
      <div class="mono">about ${fmtDur(secs)}${noTrack ? ` · ${noTrack} without a track` : ""}${masterOf(s) ? ` · master ${masterOf(s)} BPM` : ""} · <a href="https://www.discogs.com" target="_blank" class="muted">Data provided by Discogs.</a></div>
    </div>
    <div class="setbar">
      <input id="setSearch" placeholder="🔍  Search this set" value="${esc(q)}">
      <button id="setAdd">＋ Add records</button>
      <button id="setAddTracks" class="ghost">≡ Add tracks</button>
      <button id="setPlay" class="ghost">▶ Play set</button>
      <button id="setAnalyze" class="ghost" title="Find BPM & key for every chosen track that's missing one">⚡ Analyze set</button>
      <a href="/api/sets/${s.id}/export.csv"><button class="ghost">Export CSV</button></a>
      <button id="delSet" class="ghost">Delete</button>
    </div>
    <div id="setBar" class="progress hidden"><div></div><span></span></div>
    ${n ? `<div class="deckstrip">
      ${deckCard(s.items[d], "On the deck")}
      <div class="into ${tr.warn ? "warn" : ""}"><h5>Into the next track</h5><b>${esc(tr.head)}</b><span>${esc(tr.sub || "")}</span>
        <div class="row" style="justify-content:center"><button class="ghost sm" id="dPrev">${ICO.prev}</button><button class="pp" id="dPlay">${playingHere ? ICO.pause : ICO.play}</button><button class="ghost sm" id="dNext">${ICO.next}</button></div></div>
      ${deckCard(s.items[d + 1], "Next", true)}
    </div>
    <div class="timeline">${segs}</div>` : ""}
    ${n ? `<table class="settable"><thead><tr><th></th><th>#</th><th></th><th>Track</th><th>Artist</th><th>Record</th><th>Tags</th><th>Cat no</th><th>Year</th><th>BPM</th><th>Key</th><th>Mix</th><th>Time</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="empty">Empty. Add records with ＋ from Dig or Collections, or exact tracks with ≡ Add tracks.</p>`}
    <div class="setfoot">
      <button class="more" id="footTracks">＋ Add tracks</button><button class="more" id="footRecs">⧉ Add records</button>
      <label class="mono" title="Where the set starts: track 1 is played up or down from its own tempo to this, and every track after is pitched to it.">◔ Master tempo
        <input id="masterBpm" class="mini" value="${esc(s.master_bpm || "")}" placeholder="${esc(s.items[0]?.bpm || "BPM")}"></label>
      <span class="hint">Track 1 is played up or down from its own tempo to this; every track after is pitched to it. Keys assume master tempo / key lock is on.</span>
    </div>`;
  $("#setSearch").oninput = () => { const pos = $("#setSearch").selectionStart; renderSet(); $("#setSearch").focus(); $("#setSearch").setSelectionRange(pos, pos); };
  $("#setAdd").onclick = $("#footRecs").onclick = () => show("dig");
  $("#setAddTracks").onclick = $("#footTracks").onclick = () => openTracks();
  $("#setPlay").onclick = () => playSet(0);
  $("#setAnalyze").onclick = async () => {
    try {
      const job = await api(`/api/sets/${s.id}/analyze`, { method: "POST", body: { allow_youtube: store.get("allowYT", true) } });
      const bar = $("#setBar");
      const out = await pollJob(job, bar);
      await openSet(s.id);
      const msg = `Analyzed ${out.analyzed} track${out.analyzed === 1 ? "" : "s"}` + (out.failed.length ? ` · ${out.failed.length} couldn't be found (${out.failed.map(f => f.label).join("; ")})` : "") +
        (out.skipped_no_track ? ` · ${out.skipped_no_track} without a chosen track` : "") + ". Values marked ~ are unconfirmed: click one to check it.";
      progressBar($("#setBar"), 1, msg); $("#setBar").classList.remove("hidden");
    } catch (e) { /* shown in bar */ }
  };
  $("#delSet").onclick = async () => { if (confirm(`Delete "${s.name}"?`)) { await api(`/api/sets/${s.id}`, { method: "DELETE" }); state.setId = null; $("#setDetail").innerHTML = ""; $("#setSide").classList.add("hidden"); loadSets(); } };
  $("#masterBpm").onchange = async e => { state.set = await api(`/api/sets/${s.id}`, { method: "PATCH", body: { master_bpm: e.target.value } }); renderSet(); };
  if (n) {
    $("#dPrev").onclick = () => moveDeck(-1);
    $("#dNext").onclick = () => moveDeck(1);
    $("#dPlay").onclick = () => playingHere ? $("#pPlay").click() : playSet(state.deck);
    $(".timeline").onclick = e => { const g = e.target.closest(".seg-t"); if (g) { state.deck = +g.dataset.i; playingHere ? playSet(state.deck) : renderSet(); } };
  }
  wireSetTable();
}
function moveDeck(d) {
  const s = state.set; const nd = Math.min(Math.max(state.deck + d, 0), s.items.length - 1);
  state.deck = nd;
  if (player.setMode?.sid === s.id) playSet(nd); else renderSet();
}

function wireSetTable() {
  const tb = $("#setDetail tbody"); if (!tb) return;
  const s = state.set;
  tb.onclick = async e => {
    const tr = e.target.closest("tr"); if (!tr) return;
    const id = Number(tr.dataset.id);
    const idx = s.items.findIndex(x => x.id === id);
    const b = e.target.closest("[data-a]");
    if (b?.dataset.a === "rm") { state.set = await api(`/api/sets/${s.id}/items/${id}`, { method: "DELETE" }); renderSet(); renderSide(); return loadSetsList(); }
    if (b?.dataset.a === "play") return playSet(idx);
    if (b?.dataset.a === "deck") { state.deck = idx; return renderSet(); }
    if (b?.dataset.a === "tags") {
      const it = s.items[idx];
      const v = prompt("Tags (comma separated): e.g. opener, peak, vocal", (it.tags || []).join(", "));
      if (v == null) return;
      state.set = await api(`/api/sets/${s.id}/items/${id}`, { method: "PATCH", body: { tags: v.split(",") } });
      return renderSet();
    }
    if (e.target.closest("select, input")) return;
    state.selRow = id; $$("tr", tb).forEach(r => r.classList.toggle("sel", Number(r.dataset.id) === id));
    state.sideTab = "tracks"; renderSide();
  };
  tb.addEventListener("focusin", async e => {   // lazily fetch tracklists
    const sel = e.target.closest("select[data-f=track]"); if (!sel || sel.options.length > 1) return;
    const id = Number(sel.closest("tr").dataset.id);
    const it = s.items.find(x => x.id === id); if (it._asked) return; it._asked = true;
    try { const full = await api(`/api/users/${state.uid}/release/${id}`); it.tracklist = full.tracklist; if (it.tracklist?.length) { renderSet(); $(`#setDetail tr[data-id="${id}"] select`)?.focus(); } } catch {}
  });
  tb.onchange = async e => {
    const f = e.target.dataset.f; if (!f) return;
    const id = Number(e.target.closest("tr").dataset.id);
    const it = s.items.find(x => x.id === id);
    let body;
    if (f === "track") { const t = (it.tracklist || []).find(t => t.position === e.target.value); body = { track_position: e.target.value, track_title: t?.title || "" }; }
    else body = { [f]: e.target.value };
    state.set = await api(`/api/sets/${s.id}/items/${id}`, { method: "PATCH", body });
    renderSet(); if (state.sideTab === "tracks") renderSide();
  };
  // drag to reorder
  let dragId = null;
  tb.ondragstart = e => { const tr = e.target.closest("tr"); dragId = Number(tr.dataset.id); tr.classList.add("dragging"); };
  tb.ondragend = e => e.target.closest("tr")?.classList.remove("dragging");
  tb.ondragover = e => e.preventDefault();
  tb.ondrop = async e => {
    e.preventDefault();
    const over = e.target.closest("tr"); if (!over || dragId == null || Number(over.dataset.id) === dragId) return;
    const ids = s.items.map(i => i.id).filter(i => i !== dragId);
    ids.splice(ids.indexOf(Number(over.dataset.id)) + (e.offsetY > over.offsetHeight / 2 ? 1 : 0), 0, dragId);
    state.set = await api(`/api/sets/${s.id}/order`, { method: "POST", body: { release_ids: ids } });
    renderSet(); renderSide();
  };
}

// ---- add tracks / Tracks library
const trk = { src: "collection", list: [] };
async function openTracks() {
  $("#trkModal").classList.remove("hidden");
  $("#trkFor").textContent = state.set ? `Adding to “${state.set.name}”` : "Open a set to add tracks to it";
  $("#trkQ").focus();
  await loadTracks();
}
let trkTimer;
async function loadTracks() {
  const r = await api(`/api/users/${state.uid}/tracks?src=${trk.src}&q=${encodeURIComponent($("#trkQ").value)}`);
  trk.list = r.tracks;
  const inSet = new Set((state.set?.items || []).map(i => `${i.id}:${i.track_position}`));
  $("#trkCount").textContent = `${r.total} tracks${r.total > r.tracks.length ? ` · showing ${r.tracks.length}, search to narrow` : ""}`;
  $("#trkList").innerHTML = trk.list.map((t, i) => `<div class="trk ptrk" data-i="${i}" data-act="track">
      ${srcIcon(t)}
      ${thumbOr(t.thumb, t.label, "tthumb")}
      <span class="pos">${esc(t.position)}</span>
      <span class="tt"><b>${esc(t.title)}</b> <i>${esc(t.artist)} · ${esc(t.record)}</i></span>
      ${keyed(t, t.release_id)}<span class="dur">${esc(t.duration || "")}</span>
      ${state.set ? (inSet.has(`${t.release_id}:${t.position}`) ? `<span class="keyed">✓ in set</span>` : `<button class="addt" data-act="add">+ add</button>`) : ""}</div>`).join("")
    || `<p class="empty">No tracks. Track lists come from synced record details.</p>`;
}
$("#trkQ").oninput = () => { clearTimeout(trkTimer); trkTimer = setTimeout(loadTracks, 200); };
$$("#trkSrc button").forEach(b => b.onclick = () => { trk.src = b.dataset.src; $$("#trkSrc button").forEach(x => x.classList.toggle("on", x === b)); loadTracks(); });
$("#trkClose").onclick = () => $("#trkModal").classList.add("hidden");
$("#trkModal").onclick = e => { if (e.target.id === "trkModal") $("#trkModal").classList.add("hidden"); };
$("#trkList").onclick = async e => {
  const row = e.target.closest("[data-i]"); if (!row) return;
  const t = trk.list[+row.dataset.i];
  if (e.target.closest("[data-act=add]")) {
    e.stopPropagation();
    state.set = await api(`/api/sets/${state.set.id}/items`, { method: "POST", body: { release_id: t.release_id, track_position: t.position, track_title: t.title } });
    renderSet(); renderSide(); loadSetsList(); return loadTracks();
  }
  const rec = { id: t.release_id, artist: t.artist, title: t.record, thumb: t.thumb, label: t.label, year: t.year };
  try { await fillRecord(rec); } catch {}
  playTrack(rec, (rec.tracklist || []).find(x => x.position === t.position));
};
$("#goTracks").onclick = () => openTracks();

// ---- play the set: each record's chosen track, in order
function playSet(i) {
  const s = state.set; if (!s?.items.length) return;
  player.resume = null;
  player.setMode = { sid: s.id };
  player.records = s.items; player.ri = i;
  playEntry(s.items[i]);
}
async function playEntry(it) {
  state.deck = player.ri;
  if (state.set && player.setMode?.sid === state.set.id && state.view === "sets") renderSet();
  if (it.track_position) {
    if (!it.tracklist?.length) { try { await fillRecord(it); } catch {} }
    const t = (it.tracklist || []).find(x => x.position === it.track_position);
    if (t) return playTrack(it, t, true);
  }
  play(it, null, true);
}

async function loadSetsList() {
  state.sets = await api(`/api/users/${state.uid}/sets`);
  $("#setList").innerHTML = state.sets.map(s => `<li data-id="${s.id}" class="${s.id === state.setId ? "on" : ""}">${esc(s.name)}<span class="muted">${s.n}</span></li>`).join("");
}

$$("#sideTabs button").forEach(b => b.onclick = () => { state.sideTab = b.dataset.tab; renderSide(); });
let nextList = [];
async function renderSide() {
  $$("#sideTabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === state.sideTab));
  const body = $("#sideBody"), s = state.set;
  const item = (r, extra = "") => `<div class="nextitem" data-id="${r.id}">
      ${thumbOr(r.thumb, r.label)}
      <div class="t"><b>${esc(r.title)}</b><span>${esc(r.artist)} · ${esc(r.catno || r.label || "")}</span>${extra}</div>
      <button data-a="play">▶</button>${state.sideTab === "next" ? `<button data-a="add" title="Add to set">＋</button>` : ""}</div>`;
  if (state.sideTab === "next") {
    body.innerHTML = `<h5>Next from your collection</h5><p class="hint" style="margin-bottom:8px">Records you own that follow on from the end of the set: same labels, people and styles, weighted to the last record. Add one and the rest adjust.</p><div id="nextL" class="muted">…</div>`;
    nextList = s.items.length ? await api(`/api/sets/${s.id}/next`) : [];
    $("#nextL").innerHTML = nextList.length ? nextList.map(r => item(r, (r.chips || []).length ? `<span>${esc(r.chips.join(" · "))}</span>` : "")).join("")
      : `<p class="hint">Add a record to the set first.</p>`;
  } else if (state.sideTab === "tracks") {
    const it = s.items.find(x => x.id === state.selRow) || s.items[s.items.length - 1];
    if (!it) { body.innerHTML = `<p class="hint">Click a row to see its tracklist.</p>`; return; }
    if (!it.tracklist?.length) { try { Object.assign(it, await api(`/api/users/${state.uid}/release/${it.id}`)); } catch {} }
    body.innerHTML = `<h5>${esc(it.artist)} — ${esc(it.title)}</h5>` + (it.tracklist || []).map(t =>
      `<div class="nextitem" data-pos="${esc(t.position)}"><div class="t"><b>${esc(t.position)} ${esc(t.title)}</b><span>${esc(t.duration || "")}</span></div>
        ${keyed(t, it.id)}<button data-a="tplay">▶</button><button data-a="use" class="radio ${t.position === it.track_position ? "on" : ""}" title="Play this track in the set">${t.position === it.track_position ? "◉" : "○"}</button></div>`).join("");
    body.onclick = async e => {
      const b = e.target.closest("[data-a]"); if (!b) return;
      const pos = b.closest("[data-pos]").dataset.pos, t = it.tracklist.find(x => x.position === pos);
      if (b.dataset.a === "tplay") return playTrack(it, t);
      state.set = await api(`/api/sets/${s.id}/items/${it.id}`, { method: "PATCH", body: { track_position: pos, track_title: t.title } });
      state.selRow = it.id; renderSet(); renderSide();
    };
    return;
  } else {
    const buy = s.items.filter(i => !i.in_collection);
    body.innerHTML = `<h5>To buy · ${buy.length}</h5>` + (buy.length ? buy.map(r => item(r,
      `<span>${r.lowest_price ? `from $${Number(r.lowest_price).toFixed(2)} · ` : ""}<a href="${esc(r.uri)}" target="_blank">Discogs ↗</a>${r.wanted ? " · ♥ wanted" : ""}</span>`)).join("")
      : `<p class="hint">You own everything in this set.</p>`);
  }
  body.onclick = async e => {
    const b = e.target.closest("[data-a]"); if (!b) return;
    const id = Number(b.closest("[data-id]").dataset.id);
    const pool = state.sideTab === "next" ? nextList : s.items;
    const r = pool.find(x => x.id === id);
    if (b.dataset.a === "play") return play(r);
    if (b.dataset.a === "add") {
      state.set = await api(`/api/sets/${s.id}/items`, { method: "POST", body: { release_id: id } });
      renderSet(); renderSide(); loadSetsList();
    }
  };
}

// add-to-set modal
let modalRec = null;
async function openSetModal(r, pos) {
  modalRec = r;
  state.sets = await api(`/api/users/${state.uid}/sets`);
  $("#mTitle").textContent = `${r.artist} — ${r.title}`;
  $("#mSet").innerHTML = state.sets.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join("") + `<option value="new">＋ New set…</option>`;
  if (state.setId) $("#mSet").value = state.setId;
  let tracks = r.tracklist;
  if (!tracks || !tracks.length) { try { tracks = (await api(`/api/users/${state.uid}/release/${r.id}`)).tracklist; } catch { tracks = []; } }
  $("#mTrack").innerHTML = `<option value="|">Decide later</option>` + (tracks || []).map(t =>
    `<option value="${esc(t.position)}|${esc(t.title)}">${esc(t.position)} ${esc(t.title)} ${t.duration ? "(" + esc(t.duration) + ")" : ""}</option>`).join("");
  if (pos) { const o = [...$("#mTrack").options].find(o => o.value.startsWith(pos + "|")); if (o) $("#mTrack").value = o.value; }
  $("#modal").classList.remove("hidden");
}
$("#mCancel").onclick = () => $("#modal").classList.add("hidden");
$("#mAdd").onclick = async () => {
  let sid = $("#mSet").value;
  if (sid === "new") {
    const name = prompt("Name the set"); if (!name) return;
    sid = (await api(`/api/users/${state.uid}/sets`, { method: "POST", body: { name } })).id;
  }
  const [pos, title] = $("#mTrack").value.split("|");
  await api(`/api/sets/${sid}/items`, { method: "POST", body: { release_id: modalRec.id, track_position: pos, track_title: title } });
  state.setId = Number(sid);
  $("#modal").classList.add("hidden");
};

// ---------------------------------------------------------------- player
const player = { queue: [], i: 0, rec: null, records: [], ri: 0 };
function ytId(uri) { const m = String(uri).match(/(?:v=|youtu\.be\/|embed\/)([\w-]{11})/); return m && m[1]; }

const srcIcon = t => t.video ? `<span class="src">▶</span>` : listenSrc() !== "apple" ? `<span class="src yt">▷</span>` : `<span class="src pv">♪</span>`;
const srcTip = t => t.video ? "Play (video linked on Discogs)" : listenSrc() !== "apple" ? "Play (full track found on YouTube)" : "Play a 30s Apple preview";
// Listening source: "youtube" (full tracks: Discogs videos, else a YouTube search) or "apple" (30s previews).
if (!store.get("vidDefault2")) { if (store.get("listen", "ytaudio") === "youtube") store.set("listen", "ytaudio"); store.set("vidDefault2", 1); }
const listenSrc = () => store.get("listen", "ytaudio");

function trackQueue(r) {
  const tl = r.tracklist || [];
  if (tl.length) return tl.filter(t => !r.onlyPos || r.onlyPos.includes(t.position)).map(t => {
    let artist = t.artist || r.artist, track = t.title;
    const genericTitle = /^(untitled|unknown|no title|track ?\d*|side ?[a-d]|[a-d]\d?|-)?( \d+)?$/i.test((t.title || "").trim());
    const genericArtist = /^(unknown artist|various|no artist|anonymous|unknown)$/i.test((artist || "").trim());
    // White labels and edits: search by what's actually on the label instead of "Unknown Artist – Untitled".
    if (genericTitle || genericArtist) {
      track = [r.title, genericTitle ? `${t.title || ""} ${t.position}` : t.title].join(" ").replace(/\s+/g, " ").trim();
      artist = genericArtist ? (r.label || "") : artist;
    }
    return { pos: t.position, title: `${t.position} ${t.title}`, track, artist, dur: t.duration, id: t.video ? ytId(t.video) : null };
  });
  return (r.videos || []).map(v => ({ title: v.title, id: ytId(v.uri) })).filter(q => q.id);
}

async function resolveEntry(q) {
  if (q.id || q.url || q.failed) return q;
  if (listenSrc() !== "apple") {
    try {
      const y = await api(`/api/yt?artist=${encodeURIComponent(q.artist || "")}&title=${encodeURIComponent(q.track || q.title)}&duration=${encodeURIComponent(q.dur || "")}`);
      q.id = y.id; q.via = "YouTube search"; return q;
    } catch {}
  }
  const pv = await api(`/api/preview?artist=${encodeURIComponent(q.artist || "")}&title=${encodeURIComponent(q.track || q.title)}`).catch(() => []);
  if (pv[0]) { q.url = pv[0].url; q.via = "Apple preview (30s)"; } else q.failed = true;
  return q;
}

async function playTrack(r, t, keep) {
  if (!t) return play(r, null, keep);
  if (!keep) { player.records = []; player.setMode = null; player.resume = null; }
  player.rec = r; player.track = t.position;
  player.queue = trackQueue(r);
  player.i = Math.max(0, player.queue.findIndex(q => q.pos === t.position));
  renderPlayer();
}

async function play(r, preferTitle, keepRecords) {
  if (!keepRecords) { player.records = []; player.setMode = null; player.resume = null; }
  player.rec = r; player.track = null;
  if (!r.tracklist?.length && !r.videos?.length) { try { const full = await api(`/api/users/${state.uid}/release/${r.id}`); Object.assign(r, full); } catch {} }
  player.queue = trackQueue(r);
  player.i = 0;
  if (preferTitle) { const k = player.queue.findIndex(q => (q.track || q.title || "").toLowerCase().includes(preferTitle.toLowerCase())); if (k >= 0) player.i = k; }
  renderPlayer();
}
function playAll(records, shuffle = false) {
  if (!records.length) return;
  if (shuffle) {
    records = [...records];
    for (let i = records.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [records[i], records[j]] = [records[j], records[i]]; }
  }
  player.records = records; player.ri = 0; player.setMode = null; player.resume = null;
  play(records[0], records[0].track_title, true);
}
function nextRecord(d) {
  if (!player.records.length) return false;
  player.ri = (player.ri + d + player.records.length) % player.records.length;
  const r = player.records[player.ri];
  if (player.setMode) playEntry(r); else play(r, r.track_title, true);
  return true;
}

// YouTube IFrame API gives us progress, seeking and "ended" for auto-advance.
let yt = null, ytReady = null;
function loadYT() {
  if (ytReady) return ytReady;
  ytReady = new Promise(res => {
    window.onYouTubeIframeAPIReady = () => res(true);
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.onerror = () => res(false);
    document.head.appendChild(tag);
    setTimeout(() => res(false), 8000);
  });
  return ytReady;
}
const fmtT = t => !isFinite(t) || t < 0 ? "0:00" : `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const audio = () => $("#pAudio");

async function renderPlayer() {
  const r = player.rec; let q = player.queue[player.i];
  $("#player").classList.remove("hidden"); if (!document.body.classList.contains("docked")) dockPlayer();
  if (q?.pos) player.track = q.pos;
  document.dispatchEvent(new Event("rh:player"));
  if (q && !q.id && !q.url && !q.failed) {
    $("#player").classList.remove("hidden");
    $("#pTitle").textContent = `${q.artist || r.artist} — ${q.track || q.title}`; $("#pTrack").textContent = "Finding the full track…";
    const token = (player.token = (player.token || 0) + 1);
    await resolveEntry(q);
    if (token !== player.token) return;          // user skipped meanwhile
    if (q.failed) { const allFailed = player.queue.every(x => x.failed); if (!allFailed) return step(1); }
  }
  $("#player").classList.remove("hidden");
  $("#pThumb").src = r.thumb || r.cover || "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
  const t = q?.pos ? (r.tracklist || []).find(x => x.position === q.pos) : null;
  $("#pTitle").textContent = t ? `${t.artist || r.artist} — ${t.title}` : q ? q.title : `${r.artist} — ${r.title}`;
  $("#pSub").textContent = `${r.title} · ${r.artist}`;
  const where = player.records.length ? ` · record ${player.ri + 1} of ${player.records.length}` : "";
  $$(".trk.playing").forEach(x => x.classList.remove("playing"));
  audio().pause();
  if (!q || q.failed) {
    $("#pTrack").textContent = "No audio found for this one" + where;
    if (yt?.stopVideo) yt.stopVideo();
    return;
  }
  updatePitchUI();
  $("#pTrack").textContent = [player.smart && player.smartWhy ? `✦ ${player.smartWhy}` : "", `Track ${player.i + 1} of ${player.queue.length}${t?.duration ? ` (${t.duration})` : ""}`, r.year, r.label, q.via].filter(Boolean).join(" · ") + where;
  if (q.pos) { player.track = q.pos; $$(`.rcard[data-id="${r.id}"] .trk[data-pos="${CSS.escape(q.pos)}"], #recBody .trk[data-pos="${CSS.escape(q.pos)}"]`).forEach(x => x.classList.add("playing")); }
  $("#pPlay").innerHTML = ICO.pause;
  const tuck = document.body.classList.contains("docked") && innerWidth < 1200 && !player.forceVideo;   // iPad: keep the video off the pop-up
  if (q.url || ((player.deck || ((listenSrc() === "ytaudio" || tuck) && !player.forceVideo)) && q.id && !q.noStream)) {
    const src = q.url || `/api/stream/${q.id}`;
    if (yt?.stopVideo) yt.stopVideo();
    player.mode = "audio";
    $("#ytHost").classList.add("off"); $("#player").classList.add("audioonly");
    const loaded = audio().src.endsWith(src) && audio().readyState >= 1, t0 = player.resumeAt || 0; player.resumeAt = 0;
    audio().onloadedmetadata = t0 && !loaded ? () => { audio().currentTime = t0; audio().onloadedmetadata = null; } : null;
    if (!audio().src.endsWith(src)) audio().src = src; else if (loaded && (t0 || player.srcFor !== `${r.id}:${q.pos}`)) audio().currentTime = t0;   // another track on the same video starts over
    player.srcFor = `${r.id}:${q.pos}`;
    if (yt?.pauseVideo) try { yt.pauseVideo(); } catch {}
    pitchForEntry(); applyPitch();
    audio().play().catch(() => {});
    prefetchNext();
    vidTab(!q.url && !!q.id);
    return;
  }
  player.mode = "yt"; vidTab(!!q.id);
  $("#ytHost").classList.remove("off"); $("#player").classList.remove("audioonly");
  const startAt = Math.floor(player.resumeAt || 0); player.resumeAt = 0;
  if (await loadYT()) {
    if (!yt) {
      yt = new YT.Player("ytHost", { host: "https://www.youtube-nocookie.com", videoId: q.id,
        playerVars: { autoplay: 1, playsinline: 1, rel: 0, start: startAt },
        events: { onReady: e => { yt = e.target; applyVol(); if (player.mode !== "yt") e.target.stopVideo(); },
                  onStateChange: e => {
          if (player.mode !== "yt") { if (e.data === YT.PlayerState.PLAYING || e.data === YT.PlayerState.BUFFERING) e.target.stopVideo(); return; }
          if (e.data === YT.PlayerState.ENDED) step(1);
          if (e.data === YT.PlayerState.PLAYING) $("#pPlay").innerHTML = ICO.pause;
          if (e.data === YT.PlayerState.PAUSED) $("#pPlay").innerHTML = ICO.play;
        },
                  onError: () => { const x = player.queue[player.i]; if (player.mode === "yt" && x?.id) playInstead(x, true); } } });     // deleted, private, or not allowed outside YouTube
    } else yt.loadVideoById({ videoId: q.id, startSeconds: startAt });
  } else {   // API blocked: plain embed (no progress bar)
    player.mode = "iframe";
    $("#ytHost").outerHTML = `<iframe id="ytHost" src="https://www.youtube-nocookie.com/embed/${q.id}?autoplay=1" allow="autoplay; encrypted-media"></iframe>`;
  }
}
// ---- Smart shuffle: after each track, jump to the most similar record in what you're digging through
const tmeta = r => (r.tracklist || []).find(t => t.bpm || t.key) || {};
function similarity(a, b) {
  let s = 0; const why = [];
  const sa = new Set(a.styles || []), sb = b.styles || [];
  const shared = sb.filter(x => sa.has(x));
  if (shared.length) { s += 3 * shared.length / Math.max(sa.size, sb.length, 1); why.push(shared[0]); }
  if (a.label && a.label === b.label) { s += 2; why.push("same label"); }
  const aa = new Set((a.artist || "").split(", ").map(x => x.toLowerCase()));
  if ((b.artist || "").split(", ").some(x => aa.has(x.toLowerCase()))) { s += 2.5; why.push("same artist"); }
  const via = new Set((a.chips || []).map(c => c.name || c.t).filter(Boolean));
  const viaHit = (b.chips || []).filter(c => via.has(c.name || c.t)).length;
  if (viaHit) { s += Math.min(viaHit, 3) * 0.8; why.push("shared credits"); }
  if (a.year && b.year) s -= Math.min(Math.abs(a.year - b.year), 20) / 6;
  const ta = tmeta(a), tb = tmeta(b);
  if (ta.bpm && tb.bpm) { const r = Math.abs(ta.bpm / tb.bpm - 1); if (r < 0.06) { s += 1.2; why.push("close tempo"); } }
  if (ta.key && tb.key && keyMatch(ta.key, tb.key)?.ok) { s += 1; why.push("key fits"); }
  return { s, why };
}
function audioPos() { return player.mode === "audio" ? audio().currentTime : (yt?.getCurrentTime ? yt.getCurrentTime() : 0); }
function smartPool() {
  // what you're playing through, else your current dig, else your collection + wantlist (so ✦ works from any page)
  if (player.records.length) return player.records;
  if (state.dig?.results?.length) return typeof visibleResults === "function" && state.view === "dig" ? visibleResults() : state.dig.results;
  return [...(state.collCache || []), ...(state.wantCache || [])];
}
function smartNext() {
  const cur = player.rec; const pool = smartPool().filter(r => r.id !== cur?.id);
  if (!cur || !pool.length) return false;
  player.played = player.played || new Set();
  let fresh = pool.filter(r => !player.played.has(r.id));
  if (!fresh.length) { player.played.clear(); fresh = pool; }
  const ranked = fresh.map(r => ({ r, ...similarity(cur, r) })).sort((x, y) => y.s - x.s);
  const top = ranked.slice(0, 4), pick = top[Math.floor(Math.random() * top.length)];
  player.played.add(cur.id); player.hist = [...(player.hist || []), cur].slice(-50);
  player.smartWhy = pick.why.slice(0, 2).join(" · ");
  play(pick.r, null, true);
  return true;
}
$("#pSmart").onclick = () => {
  player.smart = !player.smart; store.set("smart", player.smart);
  $("#pSmart").classList.toggle("on", player.smart);
  $("#pSmart").title = player.smart ? "Smart shuffle on: next plays something similar" : "Smart shuffle: next plays something similar";
};
player.smart = store.get("smart", false); $("#pSmart").classList.toggle("on", player.smart);

// ---- Play next: queue tracks without interrupting; afterwards pick up where you were
player.upnext = [];
async function queueNext(r, pos) {
  if ($("#player").classList.contains("hidden") || !player.rec) {
    if (!r.tracklist?.length) { try { Object.assign(r, await api(`/api/users/${state.uid}/release/${r.id}`)); } catch {} }
    const t = (r.tracklist || []).find(x => x.position === pos);
    return t ? playTrack(r, t) : play(r);
  }
  player.upnext.push({ r, pos });
  const t = (r.tracklist || []).find(x => x.position === pos);
  toast(`Up next: ${t?.title || r.title}${player.upnext.length > 1 ? ` (${player.upnext.length} queued)` : ""}`);
  renderNowLine();
}
function toast(msg) {
  let el = $("#toast"); if (!el) { el = document.createElement("div"); el.id = "toast"; el.className = "toast"; document.body.appendChild(el); }
  el.textContent = msg; el.classList.add("on"); clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("on"), 2200);
}
function renderNowLine() { const n = player.upnext[0]; $("#pUpNext").textContent = n ? `Up next: ${((n.r.tracklist || []).find(x => x.position === n.pos)?.title) || n.r.title}${player.upnext.length > 1 ? ` +${player.upnext.length - 1}` : ""}` : ""; }
function playQueued() {
  const n = player.upnext.shift(); renderNowLine();
  if (!player.resume) player.resume = { rec: player.rec, i: player.i, queue: player.queue, records: player.records, ri: player.ri, track: player.track, setMode: player.setMode };
  player.records = []; player.setMode = null;      // so a queued track isn't treated (or pitched) as the set's next one
  const r = n.r; player.rec = r; player.track = n.pos;
  const go = () => { player.queue = trackQueue({ ...r, onlyPos: [n.pos] }); player.i = 0; renderPlayer(); };
  if (!r.tracklist?.length) api(`/api/users/${state.uid}/release/${r.id}`).then(f => { Object.assign(r, f); go(); }).catch(go); else go();
}

function step(d) {
  if (d > 0 && player.upnext?.length) return playQueued();
  if (d < 0 && player.resume) { Object.assign(player, player.resume); player.resume = null; return renderPlayer(); }   // back to what the queue interrupted
  if (d > 0 && player.resume) { Object.assign(player, player.resume); player.resume = null; }
  if (player.smart && !player.setMode) {
    if (d > 0 && smartNext()) return;
    if (d < 0 && player.hist?.length && audioPos() < 4) { const back = player.hist.pop(); player.smartWhy = ""; play(back, null, true); return; }
  }
  // Next/prev moves through this record's tracks, then on to the next record in "play all".
  const last = player.i + d >= player.queue.length || player.i + d < 0;
  // In a set, each record plays just its chosen track, then the next record.
  if (player.setMode && player.records.length) { if (player.ri + d >= 0 && player.ri + d < player.records.length) nextRecord(d); return; }
  if (player.records.length && (last || !player.queue.length) && nextRecord(d)) return;
  if (!player.queue.length) return;
  player.i = (player.i + d + player.queue.length) % player.queue.length; renderPlayer();
}
audio().onended = () => step(1);
$("#pNext").onclick = () => step(1);
$("#pPrev").onclick = () => step(-1);
$("#pPlay").onclick = () => {
  if (player.mode === "audio") { audio().paused ? audio().play() : audio().pause(); $("#pPlay").innerHTML = audio().paused ? ICO.play : ICO.pause; }
  else if (yt?.getPlayerState) { yt.getPlayerState() === YT.PlayerState.PLAYING ? yt.pauseVideo() : yt.playVideo(); }
};
let seeking = false;
$("#pSeek").oninput = () => { seeking = true; };
$("#pSeek").onchange = () => {
  const f = $("#pSeek").value / 1000;
  if (player.mode === "audio" && audio().duration) audio().currentTime = f * audio().duration;
  else if (yt?.getDuration) yt.seekTo(f * yt.getDuration(), true);
  seeking = false;
};
setInterval(() => {
  let cur = 0, dur = 0;
  if (player.mode === "audio") { cur = audio().currentTime; dur = audio().duration; }
  else if (yt?.getCurrentTime) { cur = yt.getCurrentTime() || 0; dur = yt.getDuration() || 0; }
  $("#pCur").textContent = fmtT(cur); $("#pDur").textContent = fmtT(dur);
  if (!seeking && dur) $("#pSeek").value = Math.round(1000 * cur / dur);
  const fill = $("#segFill"); if (fill && dur) fill.style.width = `${(100 * cur / dur).toFixed(1)}%`;
}, 500);
// ---------------------------------------------------------------- pitch (Technics-style)
Object.assign(player, { pitch: 0, range: [8, 16, 50].includes(store.get("pRange", 8)) ? store.get("pRange", 8) : 8, mt: store.get("pMT", false), deck: false });
const rate = () => 1 + player.pitch / 100;
function applyPitch() {
  const a = audio();
  a.playbackRate = rate();
  a.preservesPitch = a.webkitPreservesPitch = a.mozPreservesPitch = player.mt;
  updatePitchUI();
}
function curTrack() {
  const q = player.queue[player.i], r = player.rec;
  return q?.pos ? (r?.tracklist || []).find(t => t.position === q.pos) : null;
}
function shiftKey(k, semis) {
  const c = camelot(k); if (!c || !semis) return k;
  return `${(((c.n - 1 + 7 * semis) % 12) + 12) % 12 + 1}${c.l}`;
}
function updatePitchUI() {
  $("#pFader").min = -player.range * 100; $("#pFader").max = player.range * 100;
  $("#pFader").value = Math.round(player.pitch * 100);
  $("#pPct").textContent = `${player.pitch >= 0 ? "+" : "−"}${Math.abs(player.pitch).toFixed(1)}%`;
  $$("#pRange button").forEach(b => b.classList.toggle("on", +b.dataset.r === player.range));
  $("#pMT").classList.toggle("on", player.mt);
  $$(".ppre").forEach(b => b.classList.toggle("on", Math.abs(player.pitch - +b.dataset.p) < 0.05));
  const t = curTrack(), bpm = num(t?.bpm || (player.setMode && player.records[player.ri]?.bpm));
  $("#pBpm").textContent = bpm ? (bpm * rate()).toFixed(1) : "--";
  const key = t?.key || (player.setMode && player.records[player.ri]?.key);
  const semis = player.mt ? 0 : Math.round(12 * Math.log2(rate()));
  $("#pBpmFrom").textContent = [bpm && player.pitch ? `from ${bpm}` : "", key ? `key ${fmtKey(key)}${semis ? ` → ${fmtKey(shiftKey(key, semis))} (${semis > 0 ? "+" : ""}${semis} st)` : ""}` : ""].filter(Boolean).join(" · ");
  $("#pBpmBox").classList.toggle("unknown", !bpm);
  $("#pBpmBox").disabled = !t;
  $("#pBpmEdit").classList.toggle("hidden", !t);
  $("#pAutoWrap").classList.toggle("hidden", !player.setMode);
  $("#pAuto").checked = store.get("pAuto", true);
}
function setPitch(p) {
  player.pitch = Math.max(-player.range, Math.min(player.range, Math.round(p * 10) / 10));
  if (player.mode === "yt" && !player.deck && player.pitch !== 0) return enterDeck();
  applyPitch();
}
// The embedded YouTube player can't do fine or vinyl-style pitch, so hand the track to an <audio> stream from della.
function enterDeck(note) {
  const q = player.queue[player.i];
  if (!q?.id) return applyPitch();
  if (q.noStream) { player.pitch = 0; $("#pNote").textContent = "This track won't stream through the server, so it can't be pitched."; return applyPitch(); }
  if (player.deck) return applyPitch();          // already switching/streaming
  player.resumeAt = yt?.getCurrentTime ? yt.getCurrentTime() : 0;
  if (yt?.stopVideo) yt.stopVideo();
  player.deck = true;
  $("#pNote").textContent = note || "Deck mode: streaming this track through your Record Hole server so it can be pitched.";
  renderPlayer();
}
$("#pHideVid").onclick = () => { player.forceVideo = false; enterDeck("Video tucked away: the music keeps going through your Record Hole server. Tap ▶ Video to bring it back."); };
// Bring the YouTube video back from audio-only, picking up where the audio is.
function vidTab(can) {
  $("#pVidTab").classList.toggle("hidden", !can || $("#player").classList.contains("hidden"));
  $("#pVidTab").textContent = player.mode === "yt" ? "▾ Hide video" : "▶ Video";
}
$("#pVidTab").onclick = () => {
  const q = player.queue[player.i]; if (!q?.id) return;
  if (player.mode === "yt") return $("#pHideVid").click();
  player.resumeAt = audio().currentTime || 0;
  audio().pause();
  if (player.pitch) { player.pitch = 0; $("#pNote").textContent = "The video can't be pitched, so pitch is back to 0."; }
  player.deck = false; player.forceVideo = true;
  renderPlayer();
};
function pitchForEntry() {
  if (!player.setMode || !store.get("pAuto", true)) return;
  const it = player.records[player.ri], s = state.set;
  const m = s && masterOf(s), b = num(it?.bpm);
  if (m && b) {
    const p = (m / b - 1) * 100;
    if (Math.abs(p) > player.range) player.range = [8, 16, 50].find(r => r >= Math.abs(p)) || 50;
    player.pitch = Math.round(p * 10) / 10;
    $("#pNote").textContent = `Matched to the set's master tempo (${m} BPM).`;
  }
}
// Show when the server is still fetching the track (first play of a track takes a few seconds; then it's cached).
const loadingNote = on => {
  const el = $("#pTrack"); if (!el) return;
  const base = el.textContent.replace(/ · loading…$/, "");
  el.textContent = on ? `${base} · loading…` : base;
  $("#pPlay").classList.toggle("busy", on);
};
["waiting", "loadstart"].forEach(ev => audio().addEventListener(ev, () => { if (player.mode === "audio") loadingNote(true); }));
["playing", "canplay", "pause"].forEach(ev => audio().addEventListener(ev, () => loadingNote(false)));
async function prefetchNext() {
  if (!(player.deck || listenSrc() === "ytaudio")) return;
  let nxt = player.queue[player.i + 1];
  if (!nxt && player.records.length && player.ri + 1 < player.records.length) {
    const r2 = player.records[player.ri + 1];
    if (!r2.tracklist) { try { Object.assign(r2, await api(`/api/users/${state.uid}/release/${r2.id}`)); } catch { return; } }
    const qq = trackQueue(r2); nxt = (r2.track_position && qq.find(x => x.pos === r2.track_position)) || qq[0];
  }
  if (!nxt) return;
  if (!nxt.id && !nxt.url && !nxt.failed && listenSrc() !== "apple") await resolveEntry(nxt).catch(() => {});
  if (nxt.id) api(`/api/prefetch/${nxt.id}`, { method: "POST" }).catch(() => {});
}
audio().addEventListener("error", () => {
  const q = player.queue[player.i];
  if (player.mode !== "audio" || !q?.id || !audio().src.endsWith(`/api/stream/${q.id}`)) return;
  playInstead(q, false);
});
// A track won't play. Try another upload of it, then Apple's 30-second preview. If the video still exists and only the server
// can't stream it, the YouTube player gets a go first.
async function playInstead(q, watched) {
  const r = player.rec, here = () => player.rec === r && player.queue[player.i] === q;
  if (q.finding) return; q.finding = true;
  loadingNote(false); $("#pNote").textContent = "That one won't play. Looking for another copy…";
  (q.bad ||= []).push(q.id);
  let out = null;
  try { out = await api(`/api/yt/instead?bad=${q.bad.join(",")}&artist=${encodeURIComponent(q.artist || "")}&title=${encodeURIComponent(q.track || "")}&duration=${encodeURIComponent(q.dur || "")}`); } catch {}
  let note = "";
  if (!watched && !(out?.gone)) { q.noStream = true; q.bad.pop(); note = "Couldn't stream that track through the server, so it's on the YouTube player (no pitch)."; }
  else if (out?.hit && q.bad.length < 4) { Object.assign(q, { id: out.hit.id, via: "another upload on YouTube", noStream: false }); note = "The linked video wouldn't play, so this is another upload of the track."; }
  else {
    const pv = q.track ? await api(`/api/preview?artist=${encodeURIComponent(q.artist || "")}&title=${encodeURIComponent(q.track)}`).catch(() => []) : [];
    q.id = null; q.noStream = false;
    if (pv[0]) { q.url = pv[0].url; q.via = "Apple preview (30s)"; note = "Not on YouTube any more, so this is Apple's 30-second preview."; } else { q.failed = true; }
  }
  q.finding = false;
  if (!here()) return;           // you've moved on; it's fixed for next time
  if (q.failed && player.queue.some(x => !x.failed)) { $("#pNote").textContent = `Skipped ${q.pos || "a track"}: it's not on YouTube any more, and Apple doesn't have it.`; return step(1); }
  player.deck = player.deck && !q.noStream; if (q.noStream) player.pitch = 0;
  if (q.url) player.forceVideo = false;
  await renderPlayer();
  if (here()) $("#pNote").textContent = q.failed ? "It's not on YouTube any more, and Apple doesn't have it." : note;
}
$("#pPitchBtn").onclick = () => {
  const open = $("#pitchPanel").classList.toggle("hidden") === false;
  $("#pPitchBtn").classList.toggle("on", open); document.body.classList.toggle("pitch-open", open);
  if (open && player.setMode && store.get("pAuto", true) && player.mode === "yt") enterDeck();
  updatePitchUI();
};
$("#pFader").oninput = e => setPitch(e.target.value / 100);
$("#pDown").onclick = () => setPitch(player.pitch - 0.1);
$("#pUp").onclick = () => setPitch(player.pitch + 0.1);
$("#pFader").ondblclick = () => setPitch(0);
$$("#pRange button").forEach(b => b.onclick = () => { player.range = +b.dataset.r; store.set("pRange", player.range); setPitch(player.pitch); });
$("#pMT").onclick = () => { player.mt = !player.mt; store.set("pMT", player.mt); if (player.mode === "yt" && !player.deck) enterDeck(); else applyPitch(); };
$$(".ppre").forEach(b => b.onclick = () => {
  const p = +b.dataset.p;
  if (Math.abs(p) > player.range) { player.range = Math.abs(p) <= 16 ? 16 : 50; store.set("pRange", player.range); }
  setPitch(p);
});
$("#pReset").onclick = () => { player.pitch = 0; $("#pNote").textContent = ""; applyPitch(); };
$("#pAuto").onchange = e => { store.set("pAuto", e.target.checked); if (e.target.checked) { pitchForEntry(); if (player.mode === "yt") enterDeck(); else applyPitch(); } };
// ---- volume (both players, YouTube and the audio stream)
player.vol = store.get("vol", 100);
// iPhones and iPads don't let a web page set the volume (only mute it), so the slider would do nothing there.
const volFixed = (() => { const a = document.createElement("audio"); a.volume = 0.5; return a.volume !== 0.5; })() || (/Mac/.test(navigator.platform) && navigator.maxTouchPoints > 1);
if (volFixed) { $("#pVol").classList.add("hidden"); if (player.vol) player.vol = 100; $("#pVolIco").title = "Mute / unmute (use the volume buttons for level)"; }
function applyVol() {
  const v = player.vol;
  try { audio().volume = v / 100; audio().muted = v === 0; } catch {}
  try { yt?.setVolume?.(v); v === 0 ? yt?.mute?.() : yt?.unMute?.(); } catch {}
  $("#pVol").value = v; $("#pVol").style.setProperty("--vp", v + "%");
  $("#pVolIco").textContent = v === 0 ? "🔇" : v < 40 ? "🔈" : v < 75 ? "🔉" : "🔊";
}
$("#pVol").oninput = e => { player.vol = +e.target.value; store.set("vol", player.vol); applyVol(); };
$("#pVolIco").onclick = () => { player.vol = player.vol ? 0 : volFixed ? 100 : (store.get("volPrev", 80) || 80); if (player.vol) store.set("vol", player.vol); applyVol(); };
$("#pVol").addEventListener("change", () => player.vol && store.set("volPrev", player.vol));
applyVol();

const srcSays = s => ({ recco: "ReccoBeats has", notes: "Discogs says" })[s] || "Heard";
// One tap on the BPM readout: analyze this track's audio and fill in BPM + key. "edit" opens the full BPM & KEY dialog.
$("#pBpmBox").onclick = async e => {
  if (e.target.closest("#pBpmEdit")) { e.stopPropagation(); return $("#pBpmEdit").onclick(); }
  const q = player.queue[player.i], r = player.rec; if (!r || !q?.pos || $("#pBpmBox").classList.contains("busy")) return;
  const t = curTrack();
  if (t?.bpm && !confirm("This track already has a BPM. Analyze the audio again?")) return;
  $("#pBpmBox").classList.add("busy"); $("#pBpm").textContent = "…"; $("#pNote").textContent = "Listening for the tempo and key…";
  try {
    const job = await api(`/api/users/${state.uid}/meta/${r.id}/analyze?pos=${encodeURIComponent(q.pos)}`, { method: "POST", body: { allow_youtube: store.get("allowYT", true), overwrite: !!t?.bpm } });
    const out = await pollJob(job);
    const d = await api(`/api/meta/${r.id}?pos=${encodeURIComponent(q.pos)}`);
    const tt = (r.tracklist || []).find(x => x.position === q.pos);
    if (tt) { tt.bpm = d.bpm; tt.key = d.key; }
    $("#pNote").textContent = `${srcSays(out.analysis.source)} ${out.analysis.bpm} BPM · ${fmtKey(out.analysis.key) || "?"}. Not right? Tap edit.`;
    mdlg.rid = r.id; metaChanged();
  } catch (err) { $("#pNote").textContent = "Couldn't analyze this one: " + err.message; }
  $("#pBpmBox").classList.remove("busy"); updatePitchUI();
};
$("#pBpmEdit").onclick = () => { const q = player.queue[player.i]; if (player.rec && q?.pos) openMeta(player.rec.id, q.pos); };

function openPlayingRecord() {
  const r = player.rec; if (!r) return;
  if (rec && rec.r.id === r.id && !$("#recModal").classList.contains("hidden")) return;
  const kind = state.collCache?.some(x => x.id === r.id) ? "collection" : state.wants.has(r.id) ? "want" : "search";
  openRecord(r, kind);
}
$("#pThumb").onclick = openPlayingRecord;
$("#pTitle").onclick = openPlayingRecord;

$("#pClose").onclick = () => { $("#pVidTab").classList.add("hidden");
  undockPlayer();
  $("#player").classList.add("hidden"); player.records = []; player.setMode = null; player.resume = null; player.upnext = []; renderNowLine(); if (state.view === "library") { renderSide(); renderLibrary(); }
  if (state.view === "sets" && state.set) renderSet();
  audio().pause(); if (yt?.stopVideo) yt.stopVideo();
};

// ---------------------------------------------------------------- pressing picker
let press = null;
async function openPressings(r) {
  $("#pressModal").classList.remove("hidden");
  $("#prTitle").textContent = r.title; $("#prArtist").textContent = r.artist;
  $("#prList").innerHTML = `<p class="muted" style="padding:16px 20px">Loading pressings…</p>`;
  try { press = { rec: r, ...(await api(`/api/users/${state.uid}/release/${r.id}/pressings`)), open: {} }; }
  catch (e) { $("#prList").innerHTML = `<p class="err" style="padding:16px 20px">${esc(e.message)}</p>`; return; }
  renderPressings();
}
function pressTracks(rec) {
  if (!rec.tracklist?.length) return `<p class="muted">No tracklist on Discogs for this pressing.</p>`;
  return rec.tracklist.map(t => `<div class="trk ptrk" data-act="track" data-pos="${esc(t.position)}" title="${srcTip(t)}">
      <span class="pos">${esc(t.position)}</span><span class="tt">${t.artist ? `<i>${esc(t.artist)} – </i>` : ""}${esc(t.title)}</span>
      ${srcIcon(t)}${keyed(t, rec.id)}
      <button class="addt" data-act="tset" data-pos="${esc(t.position)}">+ add</button></div>`).join("");
}

// Discogs' main format (Vinyl, CD, Cassette…) decides; the free-text description is only a fallback.
const isVinylPressing = p => (p.major || []).length ? p.major.some(m => /vinyl|acetate|lathe|flexi/i.test(m || ""))
  : /vinyl|\blp\b|12"|7"|10"|12″|7″/i.test(p.format || "");
function renderPressings() {
  const vin = press.pressings.filter(isVinylPressing);
  const others = press.pressings.filter(p => !isVinylPressing(p) && !p.this && !p.wanted && !p.owned).length;
  const filtering = vinylOnly() && !press.showAll && vin.length > 0;
  // keep the pressing you're looking at, own or want visible even if it isn't vinyl
  const rows = filtering ? press.pressings.filter(p => isVinylPressing(p) || p.this || p.wanted || p.owned) : press.pressings;
  const otherFormats = [...new Set(press.pressings.filter(p => !isVinylPressing(p)).flatMap(p => p.major?.length ? p.major : [(p.format || "").split(",")[0]]).filter(Boolean))].slice(0, 3).join(", ");
  const foot = !vinylOnly() || !others ? "" : !vin.length ? `<p class="hint prfoot">No vinyl pressings listed on Discogs, so all formats are shown.</p>` :
    `<button class="more prfoot" id="prShowAll">${press.showAll ? "Vinyl only" : `Show ${others} other format${others === 1 ? "" : "s"}${otherFormats ? ` (${esc(otherFormats)})` : ""}`}</button>`;
  $("#prList").innerHTML = rows.map(p => {
    const flag = [p.suggested ? `SUGGESTED · ${press.suggest_reason.toUpperCase()}` : "", p.this ? "THIS ONE" : "", p.owned ? "IN YOUR COLLECTION" : ""].filter(Boolean).join(" · ");
    const op = press.open[p.id];
    return `<div class="pr ${p.suggested ? "sug" : ""} ${op ? "open" : ""}" data-id="${p.id}">
      <div class="prrow" data-a="toggle">
        ${thumbOr(p.thumb, p.label)}
        <div class="pi">${flag ? `<div class="flag">${flag}</div>` : ""}
          <div class="l1">${[p.year, p.country, p.label, p.catno].filter(Boolean).map(esc).join(" · ")}</div>
          <div class="l2">${esc(p.format || "")}</div>
          <div class="l3">Have ${fmtNum(p.have)} · Want ${fmtNum(p.want)} ${usFlag({ id: p.id }, true)}</div></div>
        <button class="chev" data-a="toggle">⌄</button>
        <button class="heart ${p.wanted ? "on" : ""}" data-a="heart" title="${p.wanted ? "On your wantlist" : "Add this pressing to your Discogs wantlist"}">${p.wanted ? "♥" : "♡"}</button>
      </div>
      ${op ? `<div class="prtracks">${op === "loading" ? `<p class="muted">Loading tracks…</p>` : pressTracks(op)}</div>` : ""}
    </div>`;
  }).join("") + foot;
}
$("#prList").onclick = async e => {
  if (e.target.closest(".usflag")) return;     // let the 🇺🇸 link open Discogs without toggling the row
  if (e.target.id === "prShowAll") { press.showAll = !press.showAll; return renderPressings(); }
  const b = e.target.closest("[data-a], [data-act]"); if (!b) return;
  const id = Number(e.target.closest(".pr").dataset.id);
  const p = press.pressings.find(x => x.id === id);
  if (b.dataset.act === "tset") { e.stopPropagation(); const rec = press.open[id]; return openSetModal({ ...rec, id }, b.dataset.pos); }
  if (b.dataset.act === "track") { const rec = press.open[id]; return playTrack(rec, rec.tracklist.find(t => t.position === b.dataset.pos)); }
  if (b.dataset.act === "moretracks") { press.open[id]._allTracks = true; return renderPressings(); }
  if (b.dataset.a === "heart") {
    e.stopPropagation();
    if (p.wanted) { await api(`/api/users/${state.uid}/want/${id}`, { method: "DELETE" }); state.wants.delete(id); }
    else { await api(`/api/users/${state.uid}/want/${id}`, { method: "POST" }); state.wants.add(id); }
    p.wanted = !p.wanted;
    press.rec._lovedPressing = press.pressings.some(x => x.wanted);
    renderPressings(); rerenderCard(press.rec); if (rec && !$("#recModal").classList.contains("hidden")) renderRecord();
    return;
  }
  if (b.dataset.a === "toggle") {
    if (press.open[id]) { delete press.open[id]; return renderPressings(); }
    press.open[id] = "loading"; renderPressings();
    try { press.open[id] = await api(`/api/users/${state.uid}/release/${id}`); press.open[id].id = id; }
    catch { delete press.open[id]; }
    renderPressings();
  }
};
$("#prClose").onclick = () => $("#pressModal").classList.add("hidden");
$("#pressModal").onclick = e => { if (e.target.id === "pressModal") $("#pressModal").classList.add("hidden"); };

// ---------------------------------------------------------------- digital crate
let digitalItems = [], digSt = "want";
const stores = q => [
  ["Bandcamp", `https://bandcamp.com/search?q=${q}`], ["Juno", `https://www.junodownload.com/search/?q%5Ball%5D%5B%5D=${q}`],
  ["YouTube", `https://www.youtube.com/results?search_query=${q}`]];
async function loadDigital(refresh = true) {
  if (!state.slsk) state.slsk = await api(`/api/users/${state.uid}/slskd`).catch(() => null);
  $("#digSlskAll").classList.toggle("hidden", !state.slsk?.configured);
  $("#digSlskSetup").textContent = state.slsk?.configured ? "⚙ Soulseek" : "⇣ Set up Soulseek";
  [digitalItems] = await Promise.all([api(`/api/users/${state.uid}/digital`), loadCrates()]);
  renderDigital();
  if (refresh && state.slsk?.configured && digitalItems.some(d => d.slsk && d.slsk.state !== "done")) {
    await api(`/api/users/${state.uid}/digital/slsk/refresh`, { method: "POST" }).catch(() => {});
    digitalItems = await api(`/api/users/${state.uid}/digital`);
    renderDigital();
  }
  clearTimeout(skTimer);
  if (digitalItems.some(d => d.slsk && ["queued", "downloading"].includes(d.slsk.state)))
    skTimer = setTimeout(() => !$("#view-digital").classList.contains("hidden") && loadDigital(), 6000);
}
let skTimer = null;
const skLabel = s => ({ queued: "queued", downloading: `${Math.round(s.pct)}%`, done: "downloaded", failed: "failed, try another", gone: "no longer listed in slskd" }[s.state] || s.state);
// ---- crates inside the Digital Crates (playlists)
let dcrates = [], dcSel = null;
async function loadCrates() { dcrates = await api(`/api/users/${state.uid}/dcrates`).catch(() => []); if (dcSel && !dcrates.some(c => c.id === dcSel)) dcSel = null; }
const inCrate = d => !dcSel || d.crates?.includes(dcSel);
function renderCrateBar() {
  const sel = dcrates.find(c => c.id === dcSel);
  $("#digCsv").textContent = sel ? `Export “${sel.name}” CSV` : "Export CSV";
  $("#digSlskAll").textContent = sel ? `⇣ Send “${sel.name}” to Soulseek` : "⇣ Send all to Soulseek";
  $("#dcBar").innerHTML = `<div class="dcchips"><button data-dc="" class="${dcSel ? "" : "on"}">Everything <small>${digitalItems.length}</small></button>
    ${dcrates.map(c => `<button data-dc="${c.id}" class="${c.id === dcSel ? "on" : ""}">${esc(c.name)} <small>${c.n}</small></button>`).join("")}
    <button data-dcnew class="ghost dcnew">＋ New crate</button></div>
    ${sel ? `<div class="dctools"><button data-dcplay>▶ Play crate</button><button data-dcren class="ghost">Rename</button><button data-dcdel class="ghost">Delete crate</button></div>` : ""}`;
}
async function newCrate(addItem) {
  const name = prompt("Name the crate (e.g. Xmas party, Warm-up, Sunday digs):"); if (!name?.trim()) return null;
  const c = await api(`/api/users/${state.uid}/dcrates`, { method: "POST", body: { name } });
  if (addItem) await api(`/api/users/${state.uid}/dcrates/${c.id}/items`, { method: "POST", body: { item_ids: [addItem] } });
  return c;
}
$("#dcWhole").onclick = async e => {
  if (!e.target.closest("#dcSplitAll")) return;
  e.target.textContent = "Breaking out…";
  state.digital = (await api(`/api/users/${state.uid}/digital/split-all`, { method: "POST" })).keys;
  loadDigital(false);
};
$("#dcBar").onclick = async e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.hasAttribute("data-dc")) { dcSel = Number(b.dataset.dc) || null; return renderDigital(); }
  if (b.hasAttribute("data-dcnew")) { const c = await newCrate(); if (c) { dcSel = c.id; await loadCrates(); renderDigital(); } return; }
  const sel = dcrates.find(c => c.id === dcSel); if (!sel) return;
  if (b.hasAttribute("data-dcren")) { const name = prompt("Rename crate:", sel.name); if (name?.trim()) { await api(`/api/users/${state.uid}/dcrates/${sel.id}`, { method: "PATCH", body: { name } }); await loadCrates(); renderDigital(); } return; }
  if (b.hasAttribute("data-dcdel")) { if (confirm(`Delete the crate “${sel.name}”? The tracks stay in your Digital Crates.`)) { await api(`/api/users/${state.uid}/dcrates/${sel.id}`, { method: "DELETE" }); dcSel = null; await loadCrates(); renderDigital(); } return; }
  if (b.hasAttribute("data-dcplay")) {
    const items = scopeItems();
    playAll(items.map(d => ({ ...d, onlyPos: d.track_position ? [d.track_position] : null })));
  }
};
// the per-row crate menu
function crateMenu(anchor, d) {
  $("#dcMenu")?.remove();
  const m = document.createElement("div"); m.id = "dcMenu"; m.className = "dcmenu";
  m.innerHTML = `<div class="dch">Crates for this track</div>` + (dcrates.length ? dcrates.map(c => `<label><input type="checkbox" data-c="${c.id}" ${d.crates?.includes(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("") : `<p class="muted">No crates yet.</p>`) +
    `<button class="ghost sm" data-mnew>＋ New crate with this</button>`;
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  m.style.top = `${r.bottom + scrollY + 6}px`; m.style.left = `${Math.min(r.left + scrollX, innerWidth - 260)}px`;
  m.onchange = async e => { const cb = e.target.closest("[data-c]"); if (!cb) return;
    await api(`/api/users/${state.uid}/dcrates/${cb.dataset.c}/items`, { method: "POST", body: { item_ids: [d.item_id], on: cb.checked } });
    d.crates = cb.checked ? [...(d.crates || []), +cb.dataset.c] : (d.crates || []).filter(x => x !== +cb.dataset.c);
    await loadCrates(); renderDigital(); };
  m.onclick = async e => { if (e.target.closest("[data-mnew]")) { m.remove(); const c = await newCrate(d.item_id); if (c) { await loadCrates(); await loadDigital(false); } } };
  setTimeout(() => document.addEventListener("click", function off(ev) { if (!m.contains(ev.target)) { m.remove(); document.removeEventListener("click", off); } }), 0);
}
// items in the current scope (a crate in its playlist order, or everything in your order)
function scopeItems() {
  if (!dcSel) return digitalItems;
  const k = String(dcSel);
  return digitalItems.filter(d => d.crates?.includes(dcSel)).sort((a, b) => (a.crate_pos?.[k] ?? 0) - (b.crate_pos?.[k] ?? 0));
}
async function saveOrder(visibleIds) {
  // keep hidden (filtered-out) items where they are; the visible ones take their slots in the new order
  const scope = scopeItems().map(d => d.item_id), vis = new Set(visibleIds);
  let k = 0; const order = scope.map(id => vis.has(id) ? visibleIds[k++] : id);
  if (dcSel) order.forEach((id, i) => { const d = digitalItems.find(x => x.item_id === id); if (d) d.crate_pos = { ...d.crate_pos, [dcSel]: i }; });
  else digitalItems.sort((a, b) => order.indexOf(a.item_id) - order.indexOf(b.item_id));
  await api(`/api/users/${state.uid}/digital/order`, { method: "POST", body: { item_ids: order, crate_id: dcSel || null } });
}
// touch or mouse: grab ⋮⋮ and slide the row up or down
$("#digitalList").addEventListener("pointerdown", e => {
  const h = e.target.closest(".dhandle"); if (!h) return;
  e.preventDefault();
  const row = h.closest(".drow"), box = $("#digitalList"), rows = [...box.querySelectorAll(".drow")];
  const y0 = e.clientY + scrollY, h0 = row.getBoundingClientRect().height;
  let idx = rows.indexOf(row), start = idx;
  row.classList.add("dragging"); h.setPointerCapture(e.pointerId);
  const move = ev => {
    const dy = ev.clientY + scrollY - y0;
    row.style.transform = `translateY(${dy}px)`;
    const target = Math.max(0, Math.min(rows.length - 1, start + Math.round(dy / h0)));
    if (target !== idx) {
      idx = target;
      rows.forEach((r, i) => { if (r === row) return; const shift = (i > start && i <= idx) ? -h0 : (i < start && i >= idx) ? h0 : 0; r.style.transform = shift ? `translateY(${shift}px)` : ""; });
    }
    const R = box.getBoundingClientRect();   // nudge the page when dragging near the edges
    if (ev.clientY > innerHeight - 60) scrollBy(0, 12); else if (ev.clientY < 90) scrollBy(0, -12);
  };
  const up = async () => {
    h.removeEventListener("pointermove", move); h.removeEventListener("pointerup", up); h.removeEventListener("pointercancel", up);
    rows.forEach(r => r.style.transform = ""); row.classList.remove("dragging");
    if (idx === start) return;
    const ids = rows.map(r => +r.dataset.item); const [m] = ids.splice(start, 1); ids.splice(idx, 0, m);
    await saveOrder(ids); renderDigital();
  };
  h.addEventListener("pointermove", move); h.addEventListener("pointerup", up); h.addEventListener("pointercancel", up);
});
function renderDigital() {
  renderCrateBar();
  const wholes = digitalItems.filter(d => !d.track_position).length;
  $("#dcWhole").innerHTML = wholes ? `${wholes} whole record${wholes > 1 ? "s" : ""} from before. <button class="ghost sm" id="dcSplitAll">Break ${wholes > 1 ? "them all" : "it"} out into tracks</button>` : "";
  $("#dcWhole").classList.toggle("hidden", !wholes);
  const f = $("#digFilter").value.toLowerCase();
  const list = scopeItems().filter(d => (digSt === "all" || d.status === digSt) &&
    (!f || [d.artist, d.title, d.track_title, d.track_artist, d.label].join(" ").toLowerCase().includes(f)));
  $("#digitalList").innerHTML = list.length ? list.map(d => {
    const who = d.track_artist || d.artist || "";
    const what = d.track_title || d.title || "";
    const q = encodeURIComponent(`${who} ${what}`.replace(/\(\d+\)/g, "").trim());
    const cn = (d.crates || []).map(id => dcrates.find(c => c.id === id)?.name).filter(Boolean);
    return `<div class="drow ${d.status === "bought" ? "bought" : ""}" data-item="${d.item_id}">
      <span class="dhandle" title="Drag to reorder">⋮⋮</span>
      <button data-a="crate" class="dcadd ${cn.length ? "on" : ""}" title="${cn.length ? "In crates: " + esc(cn.join(", ")) + " · tap to change" : "Add to a crate"}">+C</button>
      ${thumbOr(d.thumb, d.label)}
      <div class="main"><b>${d.track_position ? `${esc(d.track_position)} · ${esc(d.track_title)}` : `${esc(d.title)} <span>(whole record)</span>`}</b>
        <span>${esc(who)}${d.track_position ? ` — from ${esc(d.title)}` : ""}</span>
        <div class="mono muted">${[d.label, d.catno, d.year].filter(Boolean).map(esc).join(" · ")}</div>
        ${d.slsk ? `<div class="sk-pill ${d.slsk.state}" title="${esc(d.slsk.name)} from ${esc(d.slsk.user)}">⇣ ${skLabel(d.slsk)} · ${esc(d.slsk.user)} · ${esc(d.slsk.name)}</div>` : ""}</div>
      <div class="stores">${state.slsk?.configured ? `<button class="slsk" data-a="slsk" title="Search Soulseek and send to slskd">⇣ Soulseek</button>` : ""}${d.track_title ? `<a class="pullfile" href="/api/users/${state.uid}/digital/${d.item_id}/audio" download title="Low bit rate: the YouTube audio the player scrubs and pitches. Fine for previewing, not for playing out. The first time takes a few seconds.">⇣ LBR File</a>` : ""}${stores(q).map(([n, u]) => `<a href="${u}" target="_blank">${n}</a>`).join("")}</div>
      <div class="acts">${d.track_position ? "" : `<button data-a="split" class="ghost" title="Make one row per track">Break out</button>`}<button data-a="play" title="Play">▶</button>
        <button data-a="got" title="${d.status === "bought" ? "Move back to To get" : "Got it"}">${d.status === "bought" ? "↺" : "✓"}</button>
        <button data-a="rm" title="Remove">✕</button></div></div>`;
  }).join("") : `<p class="empty">${digSt === "bought" ? "Nothing marked as got yet." : "Empty. Tap the USB button on a record or a single track to save it here."}</p>`;
}
$("#digFilter").oninput = renderDigital;
$$("#digTabs button").forEach(b => b.onclick = () => { digSt = b.dataset.st; $$("#digTabs button").forEach(x => x.classList.toggle("on", x === b)); renderDigital(); });
$("#digitalList").onclick = async e => {
  const b = e.target.closest("[data-a]"); if (!b) return;
  const d = digitalItems.find(x => x.item_id === Number(b.closest(".drow").dataset.item));
  if (b.dataset.a === "rm") { state.digital = (await api(`/api/users/${state.uid}/digital/${d.item_id}`, { method: "DELETE" })).keys; return loadDigital(); }
  if (b.dataset.a === "slsk") return openSlsk(d);
  if (b.dataset.a === "split") { b.textContent = "…"; try { state.digital = (await api(`/api/users/${state.uid}/digital/${d.item_id}/split`, { method: "POST" })).keys; } catch (err) { alert(err.message); } return loadDigital(false); }
  if (b.dataset.a === "crate") { e.stopPropagation(); return crateMenu(b, d); }
  if (b.dataset.a === "got") { await api(`/api/users/${state.uid}/digital/${d.item_id}/status`, { method: "POST", body: { status: d.status === "bought" ? "want" : "bought" } }); return loadDigital(); }
  if (b.dataset.a === "play") {
    const rec = { ...d };
    try { await fillRecord(rec); } catch {}
    const t = (rec.tracklist || []).find(t => t.position === d.track_position);
    return t ? playTrack(rec, t) : play(rec);
  }
};
// ---- Soulseek (slskd on your other machine)
const SK_FORMATS = ["flac", "wav", "aiff", "mp3"];
let sk = { d: null, fmts: [], results: [] };
function openSlsk(d) {
  const who = d.track_artist || d.artist || "", what = d.track_title || d.title || "";
  sk = { d, fmts: [...(state.slsk.formats || SK_FORMATS)], results: [] };
  $("#skFor").textContent = `${who} — ${what}${d.track_position ? "" : " (whole record)"}`;
  $("#skQ").value = `${/^(unknown artist|various)/i.test(who) ? (d.label || "") : who} ${what}`.replace(/\(\d+\)/g, "").replace(/\s+/g, " ").trim();
  $("#skBr").value = String(state.slsk.min_bitrate ?? 320);
  $("#skFree").checked = !!state.slsk.free_only;
  renderSkFmt();
  $("#skList").innerHTML = "";
  $("#slskModal").classList.remove("hidden");
  runSlsk();
}
function renderSkFmt() {
  $("#skFmt").innerHTML = SK_FORMATS.map(f => `<button data-f="${f}" class="${sk.fmts.includes(f) ? "on" : ""}">${f.toUpperCase()}</button>`).join("");
}
$("#skFmt").onclick = e => {
  const b = e.target.closest("[data-f]"); if (!b) return;
  const f = b.dataset.f;
  sk.fmts = sk.fmts.includes(f) ? sk.fmts.filter(x => x !== f) : SK_FORMATS.filter(x => sk.fmts.includes(x) || x === f);
  if (!sk.fmts.length) sk.fmts = [f];
  renderSkFmt();
  if (sk.results.length) runSlsk();
};
const fmtSize = b => b ? (b >= 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.round(b / 1e3) + " KB") : "";
const fmtLen = s => s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "";
const fmtSpeed = b => b ? (b >= 1e6 ? (b / 1e6).toFixed(1) + " MB/s" : Math.round(b / 1e3) + " KB/s") : "";
async function runSlsk() {
  const mine = sk, run = sk.run = (sk.run || 0) + 1, stale = () => sk !== mine || mine.run !== run;   // you may open another track meanwhile
  $("#skList").innerHTML = "";
  try {
    const job = await api(`/api/users/${state.uid}/digital/${sk.d.item_id}/slsk/search`, { method: "POST",
      body: { query: $("#skQ").value, formats: sk.fmts, min_bitrate: Number($("#skBr").value), free_only: $("#skFree").checked } });
    const r = await pollJob(job, $("#skBar"), stale); if (stale()) return;
    sk.results = r.results;
    renderSlsk();
  } catch (err) { if (!stale()) $("#skList").innerHTML = `<p class="muted">⚠ ${esc(err.message)}</p>`; }
}
function renderSlsk() {
  if (!sk.results.length) { $("#skList").innerHTML = `<p class="empty">Nothing on Soulseek matched. Try a shorter search (just the title, or the label + cat#), or allow more formats.</p>`; return; }
  // group by user + folder so you can grab one file or the whole folder
  const groups = [];
  sk.results.forEach((f, i) => {
    const key = f.username + "|" + f.folder;
    let g = groups.find(x => x.key === key);
    if (!g) groups.push(g = { key, f, files: [] });
    g.files.push({ ...f, i });
  });
  $("#skList").innerHTML = groups.map((g, gi) => `<div class="skgroup">
    <div class="skh"><b>${esc(g.f.username)}</b><span class="slot ${g.f.free_slot ? "free" : "busy"}">${g.f.free_slot ? "● free slot" : `○ queue ${g.f.queue ?? "?"}`}</span>
      <span>${fmtSpeed(g.f.speed)}</span><span class="sp" title="${esc(g.f.folder)}">📁 ${esc(g.f.folder)}</span>
      ${g.files.length > 1 ? `<button class="ghost sm" data-folder="${gi}">⇣ all ${g.files.length}</button>` : ""}</div>
    ${g.files.map(f => `<div class="skf ${f.i === 0 ? "best" : ""}">
      <span class="nm ${f.match < 0.5 ? "low" : ""}" title="${esc(f.filename)}">${f.i === 0 ? "★ " : ""}${esc(f.name)}</span>
      <span class="fmt ${["flac", "wav", "aiff", "aif", "alac"].includes(f.ext) ? "ll" : ""}">${esc(f.ext)}${f.bitrate && !["flac", "wav", "aiff", "aif"].includes(f.ext) ? ` ${f.bitrate}` : f.bit_depth ? ` ${f.bit_depth}/${Math.round((f.sample_rate || 0) / 1000)}` : ""}</span>
      <span class="mono hide-s">${fmtLen(f.length)}</span><span class="mono hide-s">${fmtSize(f.size)}</span>
      <button data-get="${f.i}">⇣ Get</button></div>`).join("")}</div>`).join("");
  sk.groups = groups;
}
$("#skList").onclick = async e => {
  const one = e.target.closest("[data-get]"), all = e.target.closest("[data-folder]");
  if (!one && !all) return;
  const files = one ? [sk.results[Number(one.dataset.get)]] : sk.groups[Number(all.dataset.folder)].files;
  const btn = one || all; btn.disabled = true; btn.textContent = "Sending…";
  try {
    await api(`/api/users/${state.uid}/digital/${sk.d.item_id}/slsk/download`, { method: "POST", body: { username: files[0].username, files } });
    btn.textContent = "✓ Sent to slskd";
    setTimeout(() => { $("#slskModal").classList.add("hidden"); loadDigital(); }, 700);
  } catch (err) { btn.textContent = "⚠ " + err.message; }
};
$("#skGo").onclick = runSlsk;
$("#skQ").onkeydown = e => { if (e.key === "Enter") runSlsk(); };
$("#skBr").onchange = $("#skFree").onchange = () => sk.results.length && runSlsk();
$("#skClose").onclick = () => $("#slskModal").classList.add("hidden");
$("#slskModal").onclick = e => { if (e.target.id === "slskModal") $("#slskModal").classList.add("hidden"); };
$("#digSlskAll").onclick = async () => {
  const todo = digitalItems.filter(d => d.status === "want" && (!d.slsk || d.slsk.state === "failed") && inCrate(d)), n = todo.length;
  if (!n) { $("#slskReport").classList.remove("hidden"); $("#slskReport").innerHTML = `Everything in To get${dcSel ? " in this crate" : ""} has already been sent to Soulseek.`; return; }
  if (!confirm(`Search Soulseek for ${n} item${n > 1 ? "s" : ""} and send the confident matches (best by your format settings) to slskd? Anything unclear is skipped for you to pick by hand.`)) return;
  try {
    const r = await pollJob(await api(`/api/users/${state.uid}/digital/slsk/auto`, { method: "POST", body: { item_ids: todo.map(d => d.item_id) } }), $("#slskBar"));
    $("#slskReport").classList.remove("hidden");
    $("#slskReport").innerHTML = `<b>Sent ${r.sent.length}</b>${r.skipped.length ? ` · skipped ${r.skipped.length} (pick these with ⇣ Soulseek)` : ""}
      ${r.skipped.length ? `<ul>${r.skipped.map(s => `<li>${esc(s.label)} — ${esc(s.why)}</li>`).join("")}</ul>` : ""}`;
    loadDigital();
  } catch (err) { $("#slskReport").classList.remove("hidden"); $("#slskReport").textContent = "⚠ " + err.message; }
};

$("#digCsv").onclick = () => {
  const rows = [["Artist", "Track", "Position", "Record", "Label", "Cat#", "Year", "Status", "Discogs"]].concat(digitalItems.filter(inCrate).map(d =>
    [d.track_artist || d.artist, d.track_title || "(whole record)", d.track_position, d.title, d.label, d.catno, d.year, d.status, d.uri]));
  const csv = rows.map(r => r.map(v => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = `${(dcrates.find(c => c.id === dcSel)?.name || "digital-crates").replace(/[^\w -]+/g, "").trim() || "crate"}.csv`; a.click();
};

// ---------------------------------------------------------------- search
const srch = { q: "", t: "release", page: 1, items: [], ent: null };
$("#gSearch").onkeydown = e => { if (e.key === "Enter" && e.target.value.trim()) { $("#sQ").value = e.target.value; navPush({ view: "search", q: e.target.value.trim(), t: srch.t }); show("search"); runSearch(); } };
document.addEventListener("keydown", e => {
  if (e.key === "/" && !e.target.closest("input, textarea, select")) { e.preventDefault(); $("#gSearch").focus(); }
});
$("#sGo").onclick = () => runSearch();
$("#sQ").onkeydown = e => { if (e.key === "Enter") runSearch(); };
$$("#sTabs button").forEach(b => b.onclick = () => { srch.t = b.dataset.t; $$("#sTabs button").forEach(x => x.classList.toggle("on", x === b)); runSearch(); });
$("#sMore").onclick = () => srch.ent ? openEntity(srch.ent.kind, srch.ent.id, srch.page + 1) : runSearch(srch.page + 1);

function recTile(r) {
  const badge = r.mine === "collection" ? `<span class="st own">✓ OWNED</span>` : r.mine === "want" ? `<span class="st want">♥ WANTED</span>` : "";
  return `<div class="tile" data-id="${r.id}">
    <div class="cv ${r.cover || r.thumb ? "" : "ini"}" style="background-image:url('${esc(r.cover || r.thumb || "")}')">${r.cover || r.thumb ? "" : esc(initials(r.label || r.artist))}${badge}</div>
    <b>${esc(r.title)}</b><span>${esc(r.artist)}${r.role && r.role !== "Main" ? ` · <i>${esc(r.role)}</i>` : ""}</span>
    <small>${[r.year, r.label, r.catno].filter(Boolean).map(esc).join(" · ")}</small>
    ${r.have != null ? `<div class="hv">have ${fmtNum(r.have)} · want ${fmtNum(r.want)}</div>` : ""}</div>`;
}
const entTile = r => `<div class="ent ${r.kind}" data-kind="${r.kind}" data-id="${r.id}">
  <div class="cv ${r.thumb ? "" : "ini"}" style="background-image:url('${esc(r.thumb || "")}')">${r.thumb ? "" : esc(initials(r.name))}</div><b>${esc(r.name)}</b></div>`;

async function runSearch(page = 1) {
  const q = $("#sQ").value.trim(); if (!q) return;
  const run = srch.run = (srch.run || 0) + 1, tab = srch.t;       // a slower, older search must not replace a newer one
  srch.q = q; srch.page = page; srch.ent = null;
  if (page === 1) navPush({ view: "search", q, t: srch.t });
  $("#gSearch").value = q;
  $("#sHead").innerHTML = page === 1 ? `<p class="muted">Searching…</p>` : $("#sHead").innerHTML;
  try {
    if (tab === "local") { const L = await api(`/api/users/${state.uid}/search/local?q=${encodeURIComponent(q)}`); return run === srch.run ? renderLocal(L) : undefined; }
    const r = await api(`/api/users/${state.uid}/search?q=${encodeURIComponent(q)}&type=${tab}&page=${page}`);
    if (run !== srch.run) return;
    srch.items = page === 1 ? r.results : srch.items.concat(r.results);
    $("#sHead").innerHTML = `<p class="mono muted" style="font-size:12px">${fmtNum(r.total)} on Discogs${srch.t === "release" ? " · one card per record, ♡ shows every pressing" : ""}</p>`;
    $("#sBody").innerHTML = `<div class="tiles">${srch.items.map(x => x.kind === "release" ? recTile(x) : entTile(x)).join("")}</div>`
      + (srch.items.length ? "" : `<p class="empty">Nothing on Discogs for “${esc(q)}”.</p>`);
    $("#sMore").classList.toggle("hidden", r.page >= r.pages);
  } catch (e) { $("#sHead").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

function renderLocal(L) {
  $("#sMore").classList.add("hidden");
  srch.items = [...(L.collection || []).map(r => ({ ...r, mine: "collection", _k: "collection" })), ...(L.want || []).map(r => ({ ...r, mine: "want", _k: "want" })),
    ...(L.found || []).map(r => ({ ...r, _k: "found" })), ...(L.digital || []).map(r => ({ ...r, _k: "digital" }))];
  srch.tracks = L.tracks || [];
  const sec = (title, list) => list.length ? `<h5 class="lsec">${title} · ${list.length}</h5><div class="tiles">${list.map(recTile).join("")}</div>` : "";
  const total = srch.items.length + srch.tracks.length + (L.sets || []).length;
  $("#sHead").innerHTML = "";
  $("#sBody").innerHTML = (total ? "" : `<p class="empty">Nothing of yours matches “${esc(srch.q)}”. Try the Releases tab to search all of Discogs.</p>`)
    + sec("Collection", srch.items.filter(r => r._k === "collection")) + sec("Wantlist", srch.items.filter(r => r._k === "want"))
    + sec("Found", srch.items.filter(r => r._k === "found")) + sec("Digital Crates", srch.items.filter(r => r._k === "digital"))
    + ((L.sets || []).length ? `<h5 class="lsec">Sets</h5><ul class="lsets">${L.sets.map(s => `<li data-set="${s.id}">${esc(s.name)} <span class="muted">${s.n}</span></li>`).join("")}</ul>` : "")
    + (srch.tracks.length ? `<h5 class="lsec">Tracks · ${srch.tracks.length}</h5><div class="trklist">${srch.tracks.map((t, i) => `<div class="trk ptrk" data-ti="${i}">
        ${srcIcon(t)}${thumbOr(t.thumb, t.label, "tthumb")}<span class="pos">${esc(t.position)}</span>
        <span class="tt"><b>${esc(t.title)}</b> <i>${esc(t.artist)} · ${esc(t.record)}</i></span>${keyed(t, t.release_id)}<span class="dur">${esc(t.duration || "")}</span>
        <button class="addt" data-tadd="${i}">+ add</button></div>`).join("")}</div>` : "");
}

$("#sBody").onclick = async e => {
  const setLi = e.target.closest("[data-set]");
  if (setLi) { state.setId = Number(setLi.dataset.set); return show("sets"); }
  const tAdd = e.target.closest("[data-tadd]"), tRow = e.target.closest("[data-ti]");
  if (tAdd || tRow) {
    const t = srch.tracks[+(tAdd || tRow).dataset[tAdd ? "tadd" : "ti"]];
    const rec = { id: t.release_id, artist: t.artist, title: t.record, thumb: t.thumb, label: t.label, year: t.year };
    try { await fillRecord(rec); } catch {}
    if (tAdd) { e.stopPropagation(); return openSetModal(rec, t.position); }
    return playTrack(rec, (rec.tracklist || []).find(x => x.position === t.position));
  }
  const ent = e.target.closest(".ent");
  if (ent) return openEntity(ent.dataset.kind, Number(ent.dataset.id));
  const tile = e.target.closest(".tile");
  if (tile) {
    const r = srch.items.find(x => x.id === Number(tile.dataset.id));
    openRecord(r, r._k === "found" ? "found" : r.mine === "collection" ? "collection" : r.mine === "want" ? "want" : "search");
  }
};
$("#sHead").onclick = e => {
  if (e.target.closest("#entBack")) { return history.length > 1 ? history.back() : (srch.ent = null, runSearch()); }
  if (e.target.closest("#entDig")) { const en = srch.ent; return digFromEntity(en.kind, en.id, en.name); }
};

async function openEntity(kind, id, page = 1) {
  if (page === 1) navPush({ view: "entity", kind, id });   // before switching views, so the scroll position is saved
  show("search");
  const run = srch.run = (srch.run || 0) + 1;
  try {
    const d = await api(`/api/users/${state.uid}/${kind}/${id}/discography?page=${page}`);
    if (run !== srch.run) return;
    srch.ent = d; srch.page = d.page;
    if (page === 1 && history.state?.view === "entity" && !history.state.name) history.replaceState({ ...history.state, name: d.name }, "");
    if (page === 1) srch.items = d.items; else addReleases(d.items);
    $("#sHead").innerHTML = `<div class="ehead">
      <div class="cv ${d.image ? "" : "ini"}" style="background-image:url('${esc(d.image || "")}');${kind === "label" ? "border-radius:8px" : ""}">${d.image ? "" : esc(initials(d.name))}</div>
      <div><button id="entBack" class="ghost sm">← Back</button><h2>${esc(d.name)}</h2>
        ${d.profile ? `<p>${esc(d.profile.replace(/\[[a-z]=?([^\]]*)\]/gi, "$1"))}</p>` : ""}
        <div class="entbtns"><button id="entDig">⛏ Dig from ${kind}</button><a href="https://www.discogs.com/${kind}/${d.id}" target="_blank"><button class="ghost">Discogs ↗</button></a>
          <select id="entSort" aria-label="Sort releases"></select><span id="entNote" class="mono muted" style="font-size:12px"></span></div></div></div>`;
    srch.pages = d.pages;
    drawEntity();
    if (page === 1 && entSort.get(`${kind}:${id}`)) await loadWhole();      // coming back to a label you'd sorted
  } catch (err) { $("#sHead").innerHTML = `<p class="err">${esc(err.message)}</p>`; }
}

// Sorting a label or artist page. Discogs hands releases over 100 at a time, so a sort first fetches the rest (up to ENT_PAGES).
const entSort = new Map(), ENT_PAGES = 15;
const ENT_SORTS = { new: "Year, newest", old: "Year, oldest", title: "Title A–Z", artist: "Artist A–Z", catno: "Catalog number", want: "Most wanted", have: "Most collected" };
function sortReleases(list, by) {
  const text = k => (a, b) => !a[k] - !b[k] || String(a[k] || "").localeCompare(String(b[k] || ""), undefined, { numeric: true, sensitivity: "base" });
  const num = (k, dir) => (a, b) => !a[k] - !b[k] || dir * ((a[k] || 0) - (b[k] || 0));       // unknowns go last either way
  return list.slice().sort({ new: num("year", -1), old: num("year", 1), title: text("title"), artist: text("artist"), catno: text("catno"), want: num("want", -1), have: num("have", -1) }[by]);
}
function drawEntity(busy = "") {
  const en = srch.ent, by = entSort.get(`${en.kind}:${en.id}`) || "new", has = k => srch.items.some(r => r[k]);
  const more = srch.page < srch.pages;
  $("#entSort").innerHTML = Object.entries(ENT_SORTS).filter(([k]) => k === by || !["artist", "catno", "want", "have"].includes(k) || has(k))
    .map(([k, n]) => `<option value="${k}" ${k === by ? "selected" : ""}>${n}</option>`).join("");
  $("#entNote").textContent = busy || (more ? `First ${fmtNum(srch.items.length)} releases loaded` : `${fmtNum(srch.items.length)} release${srch.items.length === 1 ? "" : "s"}`);
  $("#sBody").innerHTML = `<div class="tiles">${sortReleases(srch.items, by).map(recTile).join("")}</div>`;
  $("#sMore").classList.toggle("hidden", !more || !!busy);
}
async function loadWhole() {
  const en = srch.ent, run = srch.run = (srch.run || 0) + 1, last = Math.min(srch.pages, ENT_PAGES);
  try {
    while (srch.page < last) {
      drawEntity(`Loading the rest to sort them… ${srch.page} of ${last}`);
      const d = await api(`/api/users/${state.uid}/${en.kind}/${en.id}/discography?page=${srch.page + 1}`);
      if (run !== srch.run) return;
      addReleases(d.items); srch.page++;
    }
    drawEntity();
  } catch (err) { if (run === srch.run) { drawEntity(); $("#entNote").textContent = `Only sorted the ${fmtNum(srch.items.length)} loaded so far: ${err.message}`; } }
}
function addReleases(items) { const have = new Set(srch.items.map(r => r.id)); srch.items = srch.items.concat(items.filter(r => !have.has(r.id))); }
$("#sHead").addEventListener("change", e => {
  if (e.target.id !== "entSort" || !srch.ent) return;
  entSort.set(`${srch.ent.kind}:${srch.ent.id}`, e.target.value);
  drawEntity(); loadWhole();
});

async function digFromEntity(kind, id, name) {
  show("dig");
  state.crate = "me"; $("#crateSel").value = "me";
  state.base = `${kind}:${id}`; state.baseName = name; state.styleSel = {};
  $$("#baseSeg button").forEach(x => x.classList.remove("on"));
  $("#oneRow").classList.add("hidden"); $("#kwRow").classList.add("hidden");
  window.scrollTo({ top: 0, behavior: "smooth" });
  await refreshBase().catch(() => {});
  await runDig();
}

document.addEventListener("click", async e => {
  const st = e.target.closest(".style-l");
  if (st && state.view === "dig") {
    e.preventDefault(); e.stopPropagation();
    state.resStyle = state.resStyle === st.dataset.style ? "All" : st.dataset.style;
    renderResults(); return window.scrollTo({ top: $("#resStyles").offsetTop - 90, behavior: "smooth" });
  }
  const l = e.target.closest(".ent-l");
  if (!l) return;
  e.preventDefault(); e.stopPropagation();
  const kind = l.dataset.ek; let id = Number(l.dataset.eid) || null; const name = l.dataset.en;
  if (!id && !name) return;
  $$(".modal").forEach(m => m.classList.add("hidden")); undockPlayer();
  if (!id) {
    try { id = (await api(`/api/users/${state.uid}/resolve?kind=${kind}&name=${encodeURIComponent(name)}`)).id; }
    catch (err) { return alert(err.message); }
  }
  srch.t = kind; $$("#sTabs button").forEach(x => x.classList.toggle("on", x.dataset.t === kind));
  if (!$("#sQ").value) $("#sQ").value = name;
  openEntity(kind, id);
}, true);

// ---------------------------------------------------------------- BPM & KEY dialog
const CAM_NAMES = { "1A": "A♭ minor", "2A": "E♭ minor", "3A": "B♭ minor", "4A": "F minor", "5A": "C minor", "6A": "G minor", "7A": "D minor",
  "8A": "A minor", "9A": "E minor", "10A": "B minor", "11A": "F♯ minor", "12A": "D♭ minor", "1B": "B major", "2B": "F♯ major", "3B": "D♭ major",
  "4B": "A♭ major", "5B": "E♭ major", "6B": "B♭ major", "7B": "F major", "8B": "C major", "9B": "G major", "10B": "D major", "11B": "A major", "12B": "E major" };
const SRC_LABEL = { manual: "entered by hand", deck: "measured on the turntable", recco: "looked up on ReccoBeats", notes: "written on the Discogs page", apple: "analyzed from the Apple preview", youtube: "analyzed from the YouTube video on Discogs", youtube_search: "analyzed from a YouTube search result" };
const mdlg = { rid: null, pos: null, data: null, key: null };
async function openMeta(rid, pos) {
  Object.assign(mdlg, { rid, pos, data: null });
  $("#metaModal").classList.remove("hidden");
  $("#mdBody").innerHTML = `<p class="muted">Loading…</p>`;
  mdlg.data = await api(`/api/meta/${rid}?pos=${encodeURIComponent(pos)}`);
  mdlg.key = mdlg.data.key;
  renderMeta();
}
function renderMeta(note = "") {
  const d = mdlg.data, tr = d.track;
  const srcLine = (what, src, ok) => src ? `${what} ${SRC_LABEL[src] || src}${ok ? " · ✓ confirmed" : " · <b class='accent'>not confirmed yet</b>"}` : "";
  const status = [srcLine("BPM", d.bpm_src, d.bpm_ok), srcLine("Key", d.key_src, d.key_ok)].filter(Boolean).join("<br>") || "Not keyed yet. Type it in, pick a key, or analyze the audio.";
  const grid = l => Array.from({ length: 12 }, (_, i) => `${i + 1}${l}`).map(k => `<button class="cam ${mdlg.key === k ? "on" : ""}" data-k="${k}" title="${CAM_NAMES[k]} · ${k} · ${toOpenKey(k)}">${fmtKey(k)}</button>`).join("");
  $("#mdBody").innerHTML = `
    <h3>${esc(tr.position)}&nbsp; ${esc(tr.title || "")}</h3>
    <div class="muted">${esc(tr.artist || "")} · ${esc(tr.record || "")}</div>
    <p class="mdstatus">${status}${d.src_title ? `<br><span class="hint">${d.bpm_src === "notes" ? "BPM" : d.bpm_src === "recco" || d.key_src === "recco" ? "Matched" : "Heard"}: ${d.src_url ? `<a href="${esc(d.src_url)}" target="_blank">${esc(d.src_title)}</a>` : esc(d.src_title)}</span>` : ""}</p>
    <div class="row" style="gap:8px">
      <input id="mdBpm" placeholder="Tempo (BPM)" value="${esc(d.bpm || "")}" inputmode="decimal">
      <button class="ghost sm" data-x="0.5" title="Half time">½×</button><button class="ghost sm" data-x="2" title="Double time">2×</button>
    </div>
    ${d.alt_bpm && !d.bpm_ok ? `<p class="hint">Might be <a href="#" id="mdAlt">${esc(d.alt_bpm)} BPM</a> (half/double-time readings are the usual mistake).</p>` : ""}
    <div class="lbl">Key <span class="accent" id="mdKeyName">${mdlg.key ? `${fmtKey(mdlg.key)} · ${CAM_NAMES[mdlg.key] || ""}${d.key_name && mdlg.key === d.key && !d.key_ok ? " (analyzed)" : ""}` : "not set"}</span></div>
    <div class="hint" style="margin:0 0 4px">Minor${store.get("keyNote", "camelot") === "camelot" ? " (A)" : ""}</div><div class="camgrid" id="mdGrid">${grid("A")}</div>
    <div class="hint" style="margin:8px 0 4px">Major${store.get("keyNote", "camelot") === "camelot" ? " (B)" : ""}</div><div class="camgrid">${grid("B")}</div>
    <div class="row mdan">
      <button id="mdAnalyze" class="ghost">⚡ ${d.bpm && !d.key ? "Find the key" : ["recco", "notes"].includes(d.bpm_src) ? "Second opinion from the audio" : "Find BPM &amp; key"}</button>
      <label class="check"><input type="checkbox" id="mdYT" ${store.get("allowYT", true) ? "checked" : ""}> Use YouTube if nothing else has it</label>
    </div>
    <div id="mdBar" class="progress hidden"><div></div><span></span></div>
    ${note ? `<p class="hint">${note}</p>` : ""}
    ${d.history.length ? `<details class="mdhist"><summary class="hint">History (${d.history.length})</summary>${d.history.map(h => `<div class="hrow ${h.undone ? "undone" : ""}">
        <span>${new Date(h.at * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} · ${esc(h.who || "analysis")}:
        ${esc([h.before.bpm, fmtKey(h.before.mkey)].filter(Boolean).join(" · ") || "—")} → ${esc([h.after.bpm, fmtKey(h.after.mkey)].filter(Boolean).join(" · ") || "—")}</span>
        ${h.undone ? `<i class="hint">undone</i>` : `<a href="#" data-undo="${h.id}">undo</a>`}</div>`).join("")}</details>` : ""}
    <p class="hint">Shared with everyone on this Record Hole (never sent to Discogs). Every change is logged and can be undone.</p>
    <div class="row" style="justify-content:flex-end;gap:10px">
      <button id="mdCancel" class="ghost">Cancel</button>
      ${(d.bpm && !d.bpm_ok) || (d.key && !d.key_ok) ? `<button id="mdConfirm" class="ghost">✓ Looks right</button>` : ""}
      <button id="mdSave">Save</button></div>`;
}
$("#metaModal").onclick = async e => {
  if (e.target.id === "metaModal" || e.target.id === "mdCancel") return $("#metaModal").classList.add("hidden");
  const cam = e.target.closest(".cam");
  if (cam) { mdlg.key = mdlg.key === cam.dataset.k ? null : cam.dataset.k; $$(".cam").forEach(b => b.classList.toggle("on", b.dataset.k === mdlg.key)); $("#mdKeyName").textContent = mdlg.key ? `${fmtKey(mdlg.key)} · ${CAM_NAMES[mdlg.key]}` : "not set"; return; }
  const x = e.target.closest("[data-x]");
  if (x) { const v = parseFloat($("#mdBpm").value); if (v) $("#mdBpm").value = +(v * +x.dataset.x).toFixed(1); return; }
  if (e.target.id === "mdAlt") { e.preventDefault(); $("#mdBpm").value = mdlg.data.alt_bpm; return; }
  if (e.target.id === "mdYT") return store.set("allowYT", e.target.checked);
  const undo = e.target.closest("[data-undo]");
  if (undo) { e.preventDefault(); await api(`/api/meta/undo/${undo.dataset.undo}`, { method: "POST" }); await openMeta(mdlg.rid, mdlg.pos); return metaChanged(); }
  if (e.target.id === "mdAnalyze") {
    e.target.disabled = true;
    try {
      const job = await api(`/api/users/${state.uid}/meta/${mdlg.rid}/analyze?pos=${encodeURIComponent(mdlg.pos)}`, { method: "POST", body: { allow_youtube: $("#mdYT").checked } });
      const out = await pollJob(job, $("#mdBar"));
      const a = out.analysis;
      mdlg.data = await api(`/api/meta/${mdlg.rid}?pos=${encodeURIComponent(mdlg.pos)}`); mdlg.key = mdlg.data.key;
      const kept = (mdlg.data.bpm_ok && mdlg.data.bpm != a.bpm) || (mdlg.data.key_ok && mdlg.data.key !== a.key);
      if (out.key_only) renderMeta(`Found ${fmtKey(a.key)} (${a.key_name || ""}). The BPM is as you left it. Check the key by ear, then ✓ Looks right.`);
      else renderMeta(`${srcSays(a.source)} ${a.bpm} BPM · ${a.key ? `${fmtKey(a.key)} (${a.key_name || ""})` : "no key found"}${a.source === "recco" || a.source === "notes" ? "" : `, confidence ${Math.round(a.bpm_conf * 100)}% / ${Math.round(a.key_conf * 100)}%`}.` +
        (kept ? " A confirmed value was kept; type over it to change." : " Check it by ear, then ✓ Looks right."));
      metaChanged();
    } catch (err) { e.target.disabled = false; }
    return;
  }
  if (e.target.id === "mdConfirm") {
    await api(`/api/users/${state.uid}/meta/${mdlg.rid}?pos=${encodeURIComponent(mdlg.pos)}`, { method: "POST", body: { confirm: true } });
    $("#metaModal").classList.add("hidden"); return metaChanged();
  }
  if (e.target.id === "mdSave") {
    const bpm = $("#mdBpm").value.trim();
    await api(`/api/users/${state.uid}/meta/${mdlg.rid}?pos=${encodeURIComponent(mdlg.pos)}`, { method: "POST",
      body: { bpm, key: mdlg.key || "", confirm: true } });
    $("#metaModal").classList.add("hidden"); return metaChanged();
  }
};
document.addEventListener("click", e => {
  const m = e.target.closest("[data-meta-rid]");
  if (!m || e.target.closest("#metaModal")) return;
  e.preventDefault(); e.stopPropagation();
  openMeta(Number(m.dataset.metaRid), m.dataset.metaPos);
}, true);
// After a BPM/key change, refresh whatever is on screen that shows it.
async function metaChanged() {
  const refill = async r => { if (r?.tracklist) { try { const f = await api(`/api/users/${state.uid}/release/${r.id}`); r.tracklist = f.tracklist; } catch {} } };
  if (state.view === "sets" && state.set) { await openSet(state.set.id); }
  if (rec && !$("#recModal").classList.contains("hidden")) { await refill(rec.r); renderRecord(); }
  if (press && !$("#pressModal").classList.contains("hidden")) { for (const k of Object.keys(press.open)) { const o = press.open[k]; if (o && o !== "loading") { const f = await api(`/api/users/${state.uid}/release/${k}`); o.tracklist = f.tracklist; } } renderPressings(); }
  if (state.view === "dig") { const r = state.dig?.results?.find(x => x.id === mdlg.rid); if (r) { await refill(r); rerenderCard(r); } }
  if (!$("#trkModal").classList.contains("hidden")) loadTracks();
  if (state.view === "attention") loadAttention();
  if (state.view === "decks") decksRefresh();
}

// ---------------------------------------------------------------- needs attention
const attn = { tab: null, d: null, q: "", busy: new Set(), run: 0 };
const ATTN_HINT = {
  check: "Scanned BPMs that look wrong, usually counted at half or double speed. Play the track, tap along, then pick one.",
  no_bpm: "Neither ReccoBeats nor Apple had these. Find what's missing also tries YouTube. Or pull the record and play it with the trainer.",
  no_key: "These have a BPM but no key. The trainer can't hear keys, so look them up here or set them by ear. Your BPMs won't change.",
};
async function loadAttention() {
  const run = ++attn.run, uid = state.uid;
  if (attn.uid !== uid) { attn.uid = uid; attn.d = null; attn.tab = null; attn.busy.clear(); $("#attnMsg").textContent = ""; $("#attnList").innerHTML = ""; $("#attnSum").textContent = "Looking through your tracks…"; }
  try { const d = await api(`/api/users/${uid}/attention`); if (run !== attn.run || uid !== state.uid) return; attn.d = d; }
  catch (e) { if (run === attn.run) $("#attnSum").textContent = "⚠ " + e.message; return; }
  attnBadge(attn.d);
  attn.tab ||= ["check", "no_bpm", "no_key"].find(t => attn.d[t].length) || "check";
  renderAttention();
}
const attnBadge = d => { const n = d.check.length + [...d.no_bpm, ...d.no_key].reduce((s, r) => s + r.tracks.length, 0); $("#attnN").textContent = n.toLocaleString(); $("#attnN").classList.toggle("hidden", !n); };
const attnCount = t => t === "check" ? attn.d.check.length : attn.d[t].reduce((n, r) => n + r.tracks.length, 0);
function renderAttention() {
  const d = attn.d; if (!d) return;
  $("#attnSum").textContent = `${d.with_bpm.toLocaleString()} of ${d.tracks.toLocaleString()} tracks have a BPM. ${d.confirmed.toLocaleString()} confirmed.`;
  $$("#attnTabs button").forEach(b => { b.classList.toggle("on", b.dataset.t === attn.tab); b.innerHTML = `${{ check: "Check BPM", no_bpm: "No BPM", no_key: "No key" }[b.dataset.t]} <span class="attnn">${attnCount(b.dataset.t)}</span>`; });
  $("#attnHint").textContent = ATTN_HINT[attn.tab]; $("#attnNotes").classList.toggle("hidden", attn.tab !== "no_bpm"); $("#attnKeys").classList.toggle("hidden", attn.tab !== "no_key" || !(d.no_key.length || attn.scan));
  const words = attn.q.toLowerCase().split(/\s+/).filter(Boolean), hit = (...v) => { const s = v.join(" ").toLowerCase(); return words.every(w => s.includes(w)); };
  const play = t => `<button class="ghost sm attnplay" data-a="play" data-r="${t.release_id}" data-p="${esc(t.position)}" aria-label="Play ${esc(t.title)}">▶</button>`;
  const none = `<p class="empty">${words.length ? "Nothing here matches that search." : attn.tab === "check" ? "No BPMs look wrong." : "Nothing missing here."}</p>`;
  if (attn.tab === "check") {
    $("#attnList").innerHTML = d.check.filter(t => hit(t.artist, t.record, t.title, t.label, t.catno)).map(t => `<div class="attnrow" data-r="${t.release_id}" data-p="${esc(t.position)}">
      ${play(t)}<span class="attnart" data-a="open">${thumbOr(t.thumb, t.label, "tthumb")}</span>
      <div class="attnwhat"><b>${esc(t.position)}&nbsp; ${esc(t.title)}</b><small>${esc(t.artist)} · ${esc(t.record)}</small><small class="attnwhy">${esc(t.why)}</small></div>
      <div class="attndo"><button class="ghost sm" data-a="keep" title="This BPM is right">Keep ${esc(t.bpm)}</button>${t.suggest ? `<button class="sm" data-a="use" data-v="${esc(t.suggest)}" title="Change it to ${esc(t.suggest)}">Use ${esc(t.suggest)}</button>` : ""}
        <button class="ghost sm" data-a="edit">Edit</button></div></div>`).join("") || none;
    return;
  }
  $("#attnList").innerHTML = d[attn.tab].filter(r => hit(r.record_artist, r.record, r.label, r.catno, ...r.tracks.map(t => `${t.artist} ${t.title}`))).map(r => `<div class="attnrec" data-r="${r.release_id}">
      <div class="attnrow"><span class="attnart" data-a="open">${thumbOr(r.thumb, r.label, "tthumb")}</span>
        <div class="attnwhat" data-a="open"><b>${esc(r.record_artist)} — ${esc(r.record)}</b><small>${esc([r.label, r.catno, r.year].filter(Boolean).join(" · "))} · ${r.tracks.length} of ${r.of} missing</small></div>
        <div class="attndo"><button class="ghost sm" data-a="find" ${attn.busy.has(r.release_id) ? "disabled" : ""}>${attn.busy.has(r.release_id) ? "Looking…" : "⚡ Find what's missing"}</button></div></div>
      ${r.tracks.map(t => `<div class="attntrk" data-p="${esc(t.position)}">${play(t)}<span class="pos">${esc(t.position)}</span><span class="tt">${esc(t.title)}${t.artist && t.artist !== r.record_artist ? ` <i>${esc(t.artist)}</i>` : ""}</span>
        ${t.bpm ? `<span class="mono">${esc(t.bpm)}</span>` : ""}<button class="ghost sm" data-a="edit">${t.bpm ? "Set key" : "Set BPM"}</button></div>`).join("")}</div>`).join("") || none;
}
$("#goAttn").onclick = () => show("attention");
$("#attnTabs").onclick = e => { const b = e.target.closest("[data-t]"); if (b && attn.d) { attn.tab = b.dataset.t; $("#attnMsg").textContent = ""; renderAttention(); } };
$("#attnKeys").onclick = async () => {
  const b = $("#attnKeys"), uid = state.uid, say = m => { if (uid === state.uid) $("#attnMsg").textContent = m; };
  if (attn.scan) { b.disabled = true; return api(`/api/users/${uid}/scan/stop`, { method: "POST" }).catch(() => {}); }
  attn.scan = true; b.textContent = "Stop"; say("Starting…");
  try {
    const job = await api(`/api/users/${uid}/scan`, { method: "POST", body: { keys: true } });
    for (;;) {
      await new Promise(r => setTimeout(r, 1500));
      const j = await api(`/api/jobs/${job.id}`);
      if (j.status === "running") { say(j.message); continue; }
      if (j.status !== "done") throw new Error(j.error || "It stopped.");
      const r = j.result;
      say(!r.looked ? "ReccoBeats and Apple have already been asked about all of these. Try ⚡ on a record: that can also listen to YouTube." : `${r.stopped || "Done."} Found ${r.found} of ${r.looked} keys.${r.missing ? ` For the other ${r.missing}, try ⚡ on the record: that can also listen to YouTube.` : ""}${r.recco_off ? " ReccoBeats stopped answering, so run it again later for the rest." : ""}`);
      break;
    }
  } catch (e) { say("⚠ " + e.message); }
  attn.scan = false; b.disabled = false; b.textContent = "⚡ Find all missing keys";
  if (state.view === "attention" && uid === state.uid) loadAttention();
};
$("#attnNotes").onclick = async () => {
  const b = $("#attnNotes"), uid = state.uid; b.disabled = true; $("#attnMsg").textContent = "Reading the Discogs pages…";
  try {
    const r = await api(`/api/users/${uid}/discogs-bpms`, { method: "POST" }), n = (x, w) => `${x.toLocaleString()} ${w}${x === 1 ? "" : "s"}`;
    const m = !r.tracks ? `None of your ${n(r.records, "record")} have a BPM on Discogs that clearly belongs to a track.${r.mention ? ` ${r.mention} mention BPM, but not which track.` : ""}`
      : `Discogs has a BPM for ${n(r.tracks, "track")}. Filled in ${r.filled} you were missing.${r.agree + r.differ ? ` Of the ones you already had, ${r.agree} match${r.differ ? ` and ${r.differ} don't` : ""}.` : ""}${r.differ ? " Any you haven't confirmed are under Check BPM." : ""}`;
    if (uid === state.uid && state.view === "attention") { await loadAttention(); $("#attnMsg").textContent = m + (r.not_loaded ? ` ${n(r.not_loaded, "record")} haven't loaded their details yet.` : ""); }
  } catch (e) { $("#attnMsg").textContent = "⚠ " + e.message; }
  b.disabled = false;
};
$("#attnQ").oninput = e => { attn.q = e.target.value; renderAttention(); };
$("#attnList").onclick = async e => {
  const b = e.target.closest("[data-a]"); if (!b) return;
  const rid = Number(b.closest("[data-r]").dataset.r), pos = b.closest("[data-p]")?.dataset.p, uid = state.uid, a = b.dataset.a;
  const all = [...attn.d.check, ...attn.d.no_bpm.flatMap(r => r.tracks), ...attn.d.no_key.flatMap(r => r.tracks)];
  const t = all.find(x => x.release_id === rid && (!pos || x.position === pos)) || {};
  const grp = [...attn.d.no_bpm, ...attn.d.no_key].find(r => r.release_id === rid);
  const r = { id: rid, artist: grp?.record_artist || t.artist, title: t.record, thumb: t.thumb, label: t.label, year: t.year };
  try {
    if (a === "edit") return await openMeta(rid, pos);
    if (a === "open") return await openRecord(r, "collection");
    if (a === "play") { await fillRecord(r); const x = (r.tracklist || []).find(x => x.position === pos); return x && playTrack(r, x); }
    if (a === "keep" || a === "use") {
      b.closest(".attndo").querySelectorAll("button").forEach(x => { x.disabled = true; });
      await api(`/api/users/${uid}/meta/${rid}?pos=${encodeURIComponent(pos)}`, { method: "POST", body: a === "keep" ? { confirm_bpm: true } : { bpm: b.dataset.v } });
      $("#attnMsg").innerHTML = `✓ ${esc(t.title)}: ${esc(a === "keep" ? t.bpm : b.dataset.v)} BPM confirmed. <a href="#" id="attnUndo" data-r="${rid}" data-p="${esc(pos)}">Undo</a>`;
      return await loadAttention();
    }
    if (a === "find") {
      attn.busy.add(rid); renderAttention();
      try {
        const out = await pollJob(await api(`/api/users/${uid}/release/${rid}/analyze`, { method: "POST", body: { allow_youtube: store.get("allowYT", true) } }));
        if (uid === state.uid) $("#attnMsg").textContent = `${t.record}: found ${out.found}.${out.failed.length ? ` Couldn't find ${out.failed.map(f => f.position).join(", ")}.` : ""}`;
      } finally { attn.busy.delete(rid); }
      if (uid === state.uid && state.view === "attention") await loadAttention();
    }
  } catch (err) { $("#attnMsg").textContent = "⚠ " + err.message; if (state.view === "attention") renderAttention(); }
};
$("#attnMsg").onclick = async e => {
  if (e.target.id !== "attnUndo") return;
  e.preventDefault();
  try {
    const h = (await api(`/api/meta/${e.target.dataset.r}?pos=${encodeURIComponent(e.target.dataset.p)}`)).history.find(x => !x.undone);
    if (h) await api(`/api/meta/undo/${h.id}`, { method: "POST" });
    $("#attnMsg").textContent = "Undone."; await loadAttention();
  } catch (err) { $("#attnMsg").textContent = "⚠ " + err.message; }
};

// ---------------------------------------------------------------- printed label
const LAB_SIZES = [[4, 6], [4, 3], [4, 2], [4, 1], [3.5, 1.4], [3, 2], [3, 1], [2.25, 1.25]];
const lab = { r: null, cfg: null, run: 0 };
async function openLabel(r) {
  lab.r = r;
  $("#labelModal").classList.remove("hidden");
  $("#labFor").textContent = `${r.artist} — ${r.title}`;
  $("#labMsg").textContent = ""; $("#labCopies").value = 1; $("#labBar").classList.add("hidden");
  const c = lab.cfg = await api(`/api/users/${state.uid}/label-cfg`);
  const known = LAB_SIZES.findIndex(([w, h]) => w === c.w && h === c.h);
  $("#labSize").innerHTML = LAB_SIZES.map(([w, h], i) => `<option value="${i}">${w} × ${h} in${w === 3.5 ? " (Dymo 99012)" : ""}</option>`).join("") + `<option value="custom">Another size…</option>`;
  $("#labSize").value = known < 0 ? "custom" : known; $("#labCustom").classList.toggle("hidden", known >= 0);
  $("#labW").value = c.w; $("#labH").value = c.h; $("#labQr").checked = c.qr; $("#labSide").checked = c.sideways; $("#labPrinter").value = c.printer;
  lab.setup = lab.typing = false; lab.macs = []; labWhere(); labDraw(); labMacs();
}
const labQuery = () => new URLSearchParams({ w: lab.cfg.w, h: lab.cfg.h, qr: lab.cfg.qr, sideways: lab.cfg.sideways, keys: store.get("keyNote", "camelot") });
async function labDraw() {
  const run = ++lab.run, r = lab.r;
  const ts = (r.tracklist || []).filter(t => t.position && t.title), miss = ts.filter(t => !t.bpm || !t.key).length;
  const un = ts.filter(t => (t.bpm && t.bpm_ok === false) || (t.key && t.key_ok === false)).length;
  $("#labMissing").textContent = [miss ? `${miss} of ${ts.length} tracks need a BPM or key.` : "Every track has a BPM and key.", un ? `${un} not confirmed yet.` : ""].filter(Boolean).join(" ");
  $("#labFind").classList.toggle("hidden", !miss);
  labReady(); labNudged();
  try {
    const res = await fetch(`/api/users/${state.uid}/release/${r.id}/label.png?${labQuery()}`);
    if (!res.ok) { const d = (await res.json().catch(() => ({}))).detail; throw new Error(typeof d === "string" ? d : "That size won't work. Use 1 to 8 inches."); }
    const url = URL.createObjectURL(await res.blob());
    if (run !== lab.run) return URL.revokeObjectURL(url);
    URL.revokeObjectURL($("#labImg").src); $("#labImg").src = url; $("#labImg").classList.remove("hidden"); $("#labPdf").disabled = false;
  } catch (e) { if (run === lab.run) { $("#labImg").classList.add("hidden"); $("#labMsg").textContent = "⚠ " + e.message; $("#labPdf").disabled = $("#labPrint").disabled = true; } }
}
$("#labelModal").onchange = async e => {
  if (!lab.cfg || e.target.id === "labCopies") return;
  const v = $("#labSize").value;
  $("#labCustom").classList.toggle("hidden", v !== "custom");
  const [w, h] = v === "custom" ? [Number($("#labW").value), Number($("#labH").value)] : LAB_SIZES[v];
  $("#labW").value = w; $("#labH").value = h;
  Object.assign(lab.cfg, { w, h, qr: $("#labQr").checked, sideways: $("#labSide").checked, printer: labAt() });
  $("#labMsg").textContent = "";
  labDraw();
  await api(`/api/users/${state.uid}/label-cfg`, { method: "PUT", body: lab.cfg }).catch(() => {});
};
// Which printer: one on a Mac that's running the print script, or an address typed in.
const labAt = () => $("#labPrinter").value.trim();
// The offset is kept the way the label leaves the printer, so it stays right if you turn the label sideways.
const labTurned = () => lab.cfg.sideways || lab.cfg.w * 203 > 832;
function labNudged() {
  const { x, y } = lab.cfg, [r, d] = labTurned() ? [-y, x] : [x, y], say = (v, a, b) => Math.abs(v) < 0.005 ? "" : `${Math.abs(v).toFixed(2)}″ ${v < 0 ? a : b}`;
  $("#labNudge").textContent = [say(r, "left", "right"), say(d, "up", "down")].filter(Boolean).join(", ") || "not moved";
}
$$(".labnudge button").forEach(b => b.onclick = () => {
  const r = +b.dataset.nx, d = +b.dataset.ny, [x, y] = labTurned() ? [d, -r] : [r, d], add = (v, s) => Math.max(-.5, Math.min(.5, Math.round((v + s * .01) * 100) / 100));
  lab.cfg.x = add(lab.cfg.x, x); lab.cfg.y = add(lab.cfg.y, y); labNudged(); labSave();
});
function labReady() { $("#labPrint").disabled = $("#labLine").disabled = !labAt() || lab.setup; }
function labWhere() {
  const at = labAt(), macs = lab.macs.slice(), sel = $("#labWhere");
  if (at.startsWith("mac:") && !macs.some(m => m.id === at)) macs.push({ id: at, name: at.slice(4), on: false });
  sel.innerHTML = (at || lab.setup || lab.typing ? "" : `<option value="">Choose…</option>`)
    + macs.map(m => `<option value="${esc(m.id)}">${esc(m.name)}${m.on ? "" : " (not connected)"}</option>`).join("")
    + `<option value="+addr">Network or server printer…</option><option value="+mac">Set up a printer on a Mac…</option>`;
  sel.value = lab.setup ? "+mac" : at.startsWith("mac:") ? at : at || lab.typing ? "+addr" : "";
  $("#labMac").classList.toggle("hidden", !lab.setup);
  $("#labAddr").classList.toggle("hidden", sel.value !== "+addr");
  $("#labCmd").textContent = `curl -fsS ${location.origin}/api/printer/setup | bash`;
  labReady();
}
async function labMacs() {          // keeps the list fresh while the pop-up is open, and picks a Mac as soon as it's set up
  clearTimeout(lab.timer);
  if ($("#labelModal").classList.contains("hidden")) return;
  const old = lab.macs;
  try { lab.macs = await api("/api/printers"); } catch { }
  const fresh = lab.setup && lab.macs.find(m => m.on && !(old.find(o => o.id === m.id)?.on));
  if (fresh) { lab.setup = false; $("#labPrinter").value = fresh.id; $("#labMsg").textContent = `✓ ${fresh.name} is connected.`; labSave(); }
  if (JSON.stringify(old) !== JSON.stringify(lab.macs) || fresh) labWhere();
  clearTimeout(lab.timer); lab.timer = setTimeout(labMacs, 3000);
}
function labSave() { lab.cfg.printer = labAt(); return api(`/api/users/${state.uid}/label-cfg`, { method: "PUT", body: lab.cfg }).catch(() => {}); }
$("#labWhere").onchange = e => {
  e.stopPropagation();
  const v = e.target.value; lab.setup = v === "+mac"; lab.typing = v === "+addr"; $("#labMsg").textContent = "";
  if (v === "+addr") $("#labPrinter").value = "";
  else if (v !== "+mac") { $("#labPrinter").value = v; labSave(); }
  labWhere(); if (lab.typing) $("#labPrinter").focus();
};
$("#labCopy").onclick = async e => {
  try { await navigator.clipboard.writeText($("#labCmd").textContent); e.target.textContent = "Copied"; }
  catch { const r = document.createRange(); r.selectNodeContents($("#labCmd")); const s = getSelection(); s.removeAllRanges(); s.addRange(r); e.target.textContent = document.execCommand("copy") ? "Copied" : "Selected. Press Cmd-C"; }
  setTimeout(() => e.target.textContent = "Copy", 2500);
};
$("#labLine").onclick = async () => {
  const b = $("#labLine"); b.disabled = true; $("#labMsg").textContent = "Lining up the labels…";
  try { await api("/api/printer/line-up", { method: "POST", body: { ...lab.cfg, printer: labAt() } }); $("#labMsg").textContent = "✓ It should feed a few blank labels and stop at the edge of one."; }
  catch (e) { $("#labMsg").textContent = "⚠ " + e.message; }
  labReady();
};
$("#labPrinter").oninput = labReady;
$("#labelModal").onclick = e => { if (e.target.id === "labelModal" || e.target.id === "labClose") $("#labelModal").classList.add("hidden"); };
$("#labPdf").onclick = () => window.open(`/api/users/${state.uid}/release/${lab.r.id}/label.pdf?${labQuery()}`, "_blank");
$("#labPrint").onclick = async () => {
  const b = $("#labPrint"); b.disabled = true; $("#labMsg").textContent = "Sending to the printer…";
  try {
    await api(`/api/users/${state.uid}/release/${lab.r.id}/label/print`, { method: "POST", body: { ...lab.cfg, printer: $("#labPrinter").value.trim(),
      copies: Math.min(20, Math.max(1, Number($("#labCopies").value) || 1)), keys: store.get("keyNote", "camelot") } });
    $("#labMsg").textContent = "✓ Sent to the printer.";
  } catch (e) { $("#labMsg").textContent = "⚠ " + e.message; }
  labReady();
};
$("#labFind").onclick = async () => {
  const b = $("#labFind"), r = lab.r; b.disabled = true; $("#labMsg").textContent = "";
  try {
    const out = await pollJob(await api(`/api/users/${state.uid}/release/${r.id}/analyze`, { method: "POST", body: { allow_youtube: store.get("allowYT", true) } }), $("#labBar"));
    r.tracklist = (await api(`/api/users/${state.uid}/release/${r.id}`)).tracklist;
    if (lab.r === r) $("#labMsg").textContent = `Found ${out.found}.` + (out.failed.length ? ` Couldn't find ${out.failed.map(f => f.position).join(", ")}: add those by hand, or play them on the trainer.` : " Check them by ear before you print.");
    mdlg.rid = r.id; metaChanged(); if (lab.r === r) labDraw();
  } catch (e) { if (lab.r === r) $("#labMsg").textContent = "⚠ " + e.message; }
  b.disabled = false;
};

// ---------------------------------------------------------------- settings
const LABELI = `<svg viewBox="0 0 24 24" width="1.05em" height="1.05em" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="vertical-align:-.15em"><path d="M7 8V3.5h10V8M7 17H3.5V8h17v9H17"/><path d="M7 13.5h10v7H7z"/></svg>`;
const KEYI = `<svg class="keyi" viewBox="0 0 24 12" width="1.5em" height=".75em" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="5" cy="6" r="3.6"/><path d="M8.6 6H22M18 6v3.6M21.4 6v2.6"/></svg>`;
const QNEXT = `<svg viewBox="0 0 24 24" width="1.05em" height="1.05em" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h12M3 11h8M3 16h6"/><path d="M15 12v8M11.5 16.5 15 20l3.5-3.5"/></svg>`;
const ICO = {
  prev: `<svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor" aria-hidden="true"><path d="M6 5h2.4v14H6zM20 5.6v12.8L9.5 12z"/></svg>`,
  next: `<svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor" aria-hidden="true"><path d="M15.6 5H18v14h-2.4zM4 5.6v12.8L14.5 12z"/></svg>`,
  play: `<svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor" aria-hidden="true"><path d="M7 4.5v15L19.5 12z"/></svg>`,
  pause: `<svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor" aria-hidden="true"><path d="M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z"/></svg>`,
};
const CRATEI = `<svg viewBox="0 0 24 20" width="1.15em" height=".95em" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true" style="vertical-align:-.12em"><path d="M2 6h20v12H2z"/><path d="M2 10.5h20M2 14.5h20M6 6V3h12v3"/></svg>`;
const USB = `<svg class="usbi" viewBox="0 0 24 24" width="1.05em" height="1.05em" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.5v14"/><path d="M9.6 6 12 3.5 14.4 6"/><path d="M12 13.5 7 10.5V8.6"/><circle cx="7" cy="7.4" r="1.3" fill="currentColor"/><path d="M12 15.5l5-3v-2.3"/><rect x="15.8" y="7.8" width="2.4" height="2.4" fill="currentColor" stroke="none"/><circle cx="12" cy="19.2" r="2" fill="currentColor" stroke="none"/></svg>`;
// ---- cover close-up: every photo Discogs has for the release
const art = { imgs: [], i: 0, id: null };
async function openArt(id, fallback) {
  art.id = id; art.i = 0;
  art.imgs = fallback ? [{ uri: fallback }] : [];
  $("#artModal").classList.remove("hidden"); renderArt();
  try {
    const r = await api(`/api/users/${state.uid}/release/${id}`);
    if (art.id === id && r.images?.length) { art.imgs = r.images; renderArt(); }
  } catch {}
}
function renderArt() {
  const im = art.imgs[art.i];
  $("#artImg").src = im?.uri || "";
  $("#artCount").textContent = art.imgs.length ? `${art.i + 1} / ${art.imgs.length}${im?.type === "primary" ? " · cover" : ""}` : "No photos on Discogs";
  $("#artPrev").disabled = $("#artNext").disabled = art.imgs.length < 2;
  $("#artThumbs").innerHTML = art.imgs.length > 1 ? art.imgs.map((x, i) => `<img src="${esc(x.thumb || x.uri)}" data-ai="${i}" class="${i === art.i ? "on" : ""}" alt="">`).join("") : "";
  $("#artDiscogs").href = `https://www.discogs.com/release/${art.id}/image/`;
}
const artStep = d => { if (art.imgs.length > 1) { art.i = (art.i + d + art.imgs.length) % art.imgs.length; renderArt(); } };
const closeArt = () => $("#artModal").classList.add("hidden");
document.addEventListener("click", e => {
  const t = e.target.closest("[data-art]"); if (!t || t.classList.contains("ini")) return;
  e.preventDefault(); e.stopPropagation();
  const m = (t.style.backgroundImage || "").match(/url\(["']?(.*?)["']?\)/);
  openArt(Number(t.dataset.art), m?.[1]);
}, true);
$("#artPrev").onclick = () => artStep(-1);
$("#artNext").onclick = () => artStep(1);
$("#artClose").onclick = closeArt;
$("#artModal").onclick = e => { if (e.target.id === "artModal" || e.target.classList.contains("artstage")) closeArt(); const th = e.target.closest("[data-ai]"); if (th) { art.i = +th.dataset.ai; renderArt(); } };
document.addEventListener("keydown", e => {
  if ($("#artModal").classList.contains("hidden")) return;
  if (e.key === "ArrowLeft") artStep(-1); else if (e.key === "ArrowRight") artStep(1); else if (e.key === "Escape") closeArt(); else return;
  e.preventDefault(); e.stopImmediatePropagation();
}, true);
let artX = null;
$("#artImg").addEventListener("touchstart", e => { artX = e.touches[0].clientX; }, { passive: true });
$("#artImg").addEventListener("touchend", e => { if (artX == null) return; const dx = e.changedTouches[0].clientX - artX; if (Math.abs(dx) > 40) artStep(dx < 0 ? 1 : -1); artX = null; });

const THEMES = [
  { id: "space", name: "Space Age", year: "1971", sw: ["#EC8A1E", "#DCDCD8", "#1E1E1D", "#FF9B2F", "#9FE6C4"] },
  { id: "night", name: "Space Age Night", year: "1971", sw: ["#4A2D1A", "#3B3C3F", "#2C3346", "#FF9B2F", "#74E8AD"] },
  { id: "flat" },      // your own colors: see colors.js
];
function applyTheme(id) { if (!THEMES.some(t => t.id === id)) id = "space"; document.documentElement.dataset.theme = id; store.set("theme", id); }
applyTheme(store.get("theme", "space"));
const setHdr = () => document.documentElement.style.setProperty("--hdr", ($("header")?.offsetHeight || 62) + "px");
setHdr(); addEventListener("resize", setHdr);

function renderSettings() {
  const u = state.users.find(x => x.id === state.uid) || {};
  const kn = store.get("keyNote", "camelot");
  $("#settingsBody").innerHTML = `
  <section><h3>Look</h3><p>Pick a set of colors, make your own, or take them from a record. Saved on this device.</p><button class="ghost" id="setColors">Open Colors</button></section>
  <section class="keynote-s"><h3>Key notation</h3><p>How keys are shown everywhere. They're always stored the same way, so switching is safe.</p>
    <div class="seg keynote" id="keySeg">
      <button data-k="camelot" class="${kn === "camelot" ? "on" : ""}">Camelot · 8A</button>
      <button data-k="musical" class="${kn === "musical" ? "on" : ""}">Musical · Am</button>
      <button data-k="openkey" class="${kn === "openkey" ? "on" : ""}">Open Key · 1m</button></div>
    <div class="keyex">A minor = 8A = Am = 1m · C major = 8B = C = 1d · E minor = 9A = Em = 2m</div></section>
  <section><h3>Listening</h3><p>What plays when you hit ▶. Tracks with a video on their Discogs page always play that video.</p>
    <div class="seg keynote" id="listenSeg">
      <button data-l="youtube" class="${listenSrc() === "youtube" ? "on" : ""}">Full tracks · YouTube player</button>
      <button data-l="ytaudio" class="${listenSrc() === "ytaudio" ? "on" : ""}">Full tracks · audio only</button>
      <button data-l="apple" class="${listenSrc() === "apple" ? "on" : ""}">30s previews · Apple (faster)</button></div>
    <div class="keyex">▶ video linked on Discogs · ▷ full track found by searching YouTube · ♪ Apple preview</div>
    <p class="hint">YouTube's player has to stay visible (at least 200×200) or YouTube may stop it. <b>Audio only</b> streams the same tracks through your Record Hole server instead: no video, pitch is always ready, and each track takes a second or two longer to start.</p></section>
  <section><h3>BPM &amp; key analysis</h3><p>Looked up on ReccoBeats first. If it isn't there, this server works it out from the Apple preview, then YouTube.</p>
    <label class="check"><input type="checkbox" id="setYT" ${store.get("allowYT", true) ? "checked" : ""}> Use YouTube when nothing else has the track (most vinyl-only records)</label>
    <p style="margin-top:14px"><b>Scan my collection.</b> Fills in BPM and key from ReccoBeats and Apple previews for every track that's missing one. Results stay unconfirmed until you check them or play the record. It never changes anything that's already there.</p>
    <p id="scanInfo" class="hint" role="status">Counting…</p>
    <div class="setrow"><button class="ghost sm" id="scanTry">Try 30 records</button><button class="ghost sm" id="scanAll">Scan everything</button>
      <button class="ghost sm hidden" id="scanStop">Stop</button></div></section>
  <section><h3>Formats</h3>
    <label class="check"><input type="checkbox" id="setVinyl" ${vinylOnly() ? "checked" : ""}> Vinyl only: the ♡ pressing picker shows vinyl pressings (other formats one tap away), and 🇺🇸 seller links filter to vinyl</label></section>
  <section><h3>Digging</h3>
    <label class="check"><input type="checkbox" id="setLoad" ${store.get("loadDetails", false) ? "checked" : ""}> Load ratings &amp; prices automatically after every dig (more Discogs calls)</label>
    <div class="setrow" style="margin-top:12px"><label class="lblx">Shown-before history</label><button class="ghost sm" id="setResetShown">Reset</button>
      <span class="hint" style="margin:0">So "Skip records I've been shown before" starts fresh.</span></div>
    <div class="setrow"><label class="lblx">Hidden records (✕)</label><button class="ghost sm" id="setResetHidden">Bring them back</button>
      <span class="hint" style="margin:0" id="hiddenCount"></span></div></section>
  <section><h3>You</h3><p>Your profile on this Record Hole.</p>
    <div class="setrow"><label class="lblx">Name</label><input id="setName" value="${esc(u.name || "")}"><button class="ghost sm" id="setNameBtn">Save</button></div>
    <div class="setrow"><label class="lblx">Discogs account</label><b>${esc(u.username || "")}</b>
      <span class="hint" style="margin:0">${u.collection} records · ${u.wants} wants · synced ${ago(u.last_sync)}</span><button class="ghost sm" id="setSync">Sync now</button></div>
    <div class="setrow"><label class="lblx">Discogs token</label><input id="setToken" placeholder="Paste a new token to replace it" autocomplete="off" style="flex:1;min-width:220px"><button class="ghost sm" id="setTokenBtn">Replace</button></div>
    <div class="setrow"><label class="lblx">Leave</label><button class="ghost sm" id="setRemove">Remove me from this Record Hole</button>
      <span class="hint" style="margin:0">Deletes your sets, finds and digital crate here. Nothing on Discogs changes.</span></div>
    <p id="setMsg" class="hint"></p></section>`;
  renderScan();
  api(`/api/users/${state.uid}/dismissed`).then(r => $("#hiddenCount").textContent = `${r.count} hidden`).catch(() => {});
}
let scanWatch = 0, scanLast = "";
async function renderScan() {
  const me = ++scanWatch;                      // only the newest watcher keeps running
  while (me === scanWatch && $("#scanInfo")) {
    let s, line;
    try {
      s = await api(`/api/users/${state.uid}/scan`);
      line = `${s.confirmed} confirmed · ${s.unconfirmed} from scans · ${s.left} tracks on ${s.left_records} records left to look for (out of ${s.tracks}).`;
      if (s.checked) line += ` Within 1 BPM of your decks: ${[["ReccoBeats", "recco"], ["Apple", "apple"], ["Discogs", "notes"]].filter(([, k]) => s.by_source[k]).map(([n, k]) => [n, s.by_source[k]]).filter(([, v]) => v.checked).map(([n, v]) => `${n} ${v.close} of ${v.checked}`).join(", ")}.`;
      if (s.job) line = `${s.mine ? "" : "Someone else's scan is running. "}${(await api(`/api/jobs/${s.job}`)).message}. ${line}`;
      else if (scanLast) line = `${scanLast} ${line}`;
    } catch (e) { line = "⚠ " + e.message; }
    if (me !== scanWatch || !$("#scanInfo")) return;
    $("#scanInfo").textContent = line;
    const on = !!s?.job;
    $("#scanTry").disabled = $("#scanAll").disabled = on || !s?.left;
    $("#scanStop").classList.toggle("hidden", !on);
    if (!on) return;
    await new Promise(r => setTimeout(r, 3000));
  }
}
document.addEventListener("click", async e => {
  const id = e.target.id;
  if (!["scanTry", "scanAll", "scanStop"].includes(id)) return;
  e.target.disabled = true; scanLast = "";
  try {
    if (id === "scanStop") { await api(`/api/users/${state.uid}/scan/stop`, { method: "POST" }); scanLast = "Stopped."; }
    else {
      const job = await api(`/api/users/${state.uid}/scan`, { method: "POST", body: { records: id === "scanTry" ? 30 : null } });
      pollJob(job).then(r => { if (r) scanLast = `${r.stopped || "Done."} Found ${r.found} of ${r.looked} (${r.recco} on ReccoBeats, ${r.apple} from Apple); ${r.missing} weren't on either.${r.recco_off ? " ReccoBeats stopped answering, so run it again later for the rest." : ""}`; })
        .catch(err => { scanLast = "⚠ " + err.message; }).finally(renderScan);
    }
  } catch (err) { scanLast = "⚠ " + err.message; }
  e.target.disabled = false;
  renderScan();
});
function renderSkSetup() {
  $("#skSetPanel").innerHTML = `<div id="skSet"><p class="hint" style="margin:0 0 10px">Send tracks from your digital crate to <b>slskd</b> on another machine (like your media server). Your own setting, not shared with friends.</p>
    <div class="setrow"><label class="lblx">slskd address</label><input id="skUrl" placeholder="http://dell:5030" style="flex:1;min-width:220px"></div>
    <div class="setrow"><label class="lblx">API key</label><input id="skKey" type="password" autocomplete="off" style="flex:1;min-width:220px"></div>
    <div class="setrow"><label class="lblx">Formats</label><div class="skfmt" id="skSetFmt"></div><span class="hint" style="margin:0">Tap to allow; order of preference is FLAC → WAV → AIFF → MP3</span></div>
    <div class="setrow"><label class="lblx">Lowest MP3</label><select id="skSetBr"><option value="0">any</option><option>192</option><option>256</option><option>320</option></select>
      <label class="check" style="margin:0 0 0 12px"><input type="checkbox" id="skSetFree"> Only users with a free upload slot</label></div>
    <label class="check"><input type="checkbox" id="skSetGot"> Mark as <b>Got it</b> when the download finishes</label>
    <div class="setrow" style="margin-top:10px"><button id="skSave">Save</button><button class="ghost sm" id="skTest">Test connection</button><span id="skMsg" class="hint" style="margin:0"></span></div>
    <p class="hint">In slskd's config, add an API key under <code>web → authentication → api_keys</code> with <code>role: readwrite</code>. Downloads land in slskd's own downloads folder.</p></div>`;
  api(`/api/users/${state.uid}/slskd`).then(c => {
    state.slsk = c; skSetFmts = [...(c.formats || SK_FORMATS)];
    $("#skUrl").value = c.url || ""; $("#skKey").placeholder = c.has_key ? "•••••• saved (paste to replace)" : "Paste your slskd API key";
    $("#skSetBr").value = String(c.min_bitrate ?? 320); $("#skSetFree").checked = !!c.free_only; $("#skSetGot").checked = c.auto_got !== false;
    renderSkSetFmt();
  }).catch(() => {});
}
$("#digSlskSetup").onclick = () => { const p = $("#skSetPanel"); p.classList.toggle("hidden"); if (!p.classList.contains("hidden")) renderSkSetup(); };
let skSetFmts = [];
$("#skSetPanel").onclick = async e => {
  const sf = e.target.closest("[data-sf]");
  if (sf) { const f = sf.dataset.sf; skSetFmts = skSetFmts.includes(f) ? skSetFmts.filter(x => x !== f) : SK_FORMATS.filter(x => skSetFmts.includes(x) || x === f); if (!skSetFmts.length) skSetFmts = [f]; return renderSkSetFmt(); }
  if (e.target.id === "skSave" || e.target.id === "skTest") {
    const m = $("#skMsg");
    try {
      await saveSlsk(); m.textContent = "Saved."; loadDigital(false);
      if (e.target.id === "skTest") { m.textContent = "Testing…"; const t = await api(`/api/users/${state.uid}/slskd/test`, { method: "POST" });
        m.textContent = `✓ Connected to slskd ${t.version || ""}${t.connected === false ? " (but slskd isn't logged in to Soulseek right now)" : ""}`; }
    } catch (err) { m.textContent = "⚠ " + err.message; }
    return;
  }
};
const renderSkSetFmt = () => $("#skSetFmt").innerHTML = SK_FORMATS.map(f => `<button data-sf="${f}" class="${skSetFmts.includes(f) ? "on" : ""}">${f.toUpperCase()}</button>`).join("");
async function saveSlsk() {
  state.slsk = await api(`/api/users/${state.uid}/slskd`, { method: "PUT", body: { url: $("#skUrl").value, api_key: $("#skKey").value,
    formats: skSetFmts, min_bitrate: Number($("#skSetBr").value), free_only: $("#skSetFree").checked, auto_got: $("#skSetGot").checked } });
  $("#skKey").value = ""; $("#skKey").placeholder = state.slsk.has_key ? "•••••• saved (paste to replace)" : "Paste your slskd API key";
  $("#skUrl").value = state.slsk.url;
}
$("#settingsBody").onclick = async e => {
  if (e.target.id === "setColors") { scrollTo(0, 0); return colOpen(true); }
  const lb = e.target.closest("#listenSeg button");
  if (lb) { store.set("listen", lb.dataset.l); return renderSettings(); }
  const kb = e.target.closest("#keySeg button");
  if (kb) { store.set("keyNote", kb.dataset.k); return renderSettings(); }
  const msg = t => $("#setMsg").textContent = t;
  try {
    if (e.target.id === "setResetShown") { await api(`/api/users/${state.uid}/shown`, { method: "DELETE" }); e.target.textContent = "✓ Reset"; }
    if (e.target.id === "setResetHidden") { await api(`/api/users/${state.uid}/dismissed`, { method: "DELETE" }); renderSettings(); }
    if (e.target.id === "setSync") { show("dig"); runSync(); }
    if (e.target.id === "setNameBtn") { await api(`/api/users/${state.uid}`, { method: "PATCH", body: { name: $("#setName").value } }); state.users = await api("/api/users"); renderUserSel(); $("#userSel").value = state.uid; msg("Name saved."); }
    if (e.target.id === "setTokenBtn") { const r = await api(`/api/users/${state.uid}`, { method: "PATCH", body: { token: $("#setToken").value } }); $("#setToken").value = ""; msg(`Token replaced (Discogs account ${r.username}).`); }
    if (e.target.id === "setRemove") {
      if (!confirm("Remove yourself from this Record Hole? Your sets, finds and digital crate here are deleted.")) return;
      await api(`/api/users/${state.uid}`, { method: "DELETE" }); store.set("uid", null); state.uid = null; await loadUsers();
    }
  } catch (err) { msg("⚠ " + err.message); }
};
$("#settingsBody").onchange = e => {
  if (e.target.id === "setYT") store.set("allowYT", e.target.checked);
  if (e.target.id === "setVinyl") store.set("vinylOnly", e.target.checked);
  if (e.target.id === "setLoad") { store.set("loadDetails", e.target.checked); $("#loadDetails").checked = e.target.checked; }
};
$("#settingsBtn").onclick = () => state.uid && show("settings");

// ---------------------------------------------------------------- home
async function renderHome() {
  const el = $("#homeBody"), u = state.users.find(x => x.id === state.uid) || {};
  const [digs, found, dig, sets, base] = await Promise.all([
    api(`/api/users/${state.uid}/digs?limit=12`), api(`/api/users/${state.uid}/found`), api(`/api/users/${state.uid}/digital`),
    api(`/api/users/${state.uid}/sets`), api(`/api/users/${state.uid}/base?crate=me&base=collection`).catch(() => null)]);
  const coll = state.collCache || [];
  const styles = topN(coll, r => r.styles, 6), labels = topN(coll, r => r.label, 4);
  const decade = topN(coll, r => r.year ? `${Math.floor(r.year / 10) * 10}s` : null, 1)[0];
  const v = base?.value, friends = state.users.filter(x => x.id !== state.uid);
  const hour = new Date().getHours(), greet = hour < 12 ? "Morning" : hour < 18 ? "Afternoon" : "Evening";
  const digCard = d => `<div class="digcard" data-dig="${d.id}">
      <div class="mosaic">${[0, 1, 2, 3].map(i => `<i style="background-image:url('${esc(d.covers[i] || "")}')"></i>`).join("")}</div>
      <div class="dc"><b>${esc(d.name || digAutoTitle(d.params))}</b>
        <div class="sub">${esc([d.name ? digAutoTitle(d.params) : "", digNarrowing(d.params)].filter(Boolean).join(" · ")) || "&nbsp;"}</div>
        <div class="meta">${d.count} records · ${d.new_artists} new artists${d.top_labels.length ? ` · ${esc(d.top_labels.slice(0, 2).join(", "))}` : ""}<br>${fmtWhen(d.created_at)}</div></div>
      <div class="acts"><button data-ren="${d.id}">✎ ${d.name ? "Rename" : "Name"}</button><button data-del="${d.id}" title="Delete this dig">✕</button></div></div>`;
  el.innerHTML = `
    <section class="hero">
      <div><h1>${greet}, ${esc(u.name || "digger")}.</h1>
        <p>What are we digging tonight?</p>
        <p class="mono">${u.collection || 0} records · ${u.wants || 0} wanted${v ? ` · worth ${v.minimum} – ${v.maximum}` : ""}</p></div>
      <div class="quick">
        <button data-q="collection">⛏ Dig my collection</button>
        <button class="alt" data-q="hole">🕳 Down the hole</button>
        <button class="alt" data-q="want">♡ From my wantlist</button>
        ${friends.map(f => `<button class="alt" data-q="u:${f.id}">${esc(f.name)}'s crate</button>`).join("")}
        <button class="alt" data-q="open">Open Dig →</button>
      </div>
    </section>
    <section><h3>Your digs ${digs.length ? `<a data-go="dig">all in Dig → Past digs</a>` : ""}</h3>
      ${digs.length ? `<div class="digcards">${digs.map(digCard).join("")}</div>` : `<p class="empty-s">No digs yet. Hit “Dig my collection” to start.</p>`}</section>
    <div class="homecols">
      <section><h3>Recently found <a data-go="found">See all →</a></h3>
        ${found.length ? `<div class="mini-tiles">${found.slice(0, 6).map(r => `<div class="tile" data-found="${r.id}">
          <div class="cv ${r.cover || r.thumb ? "" : "ini"}" style="background-image:url('${esc(r.cover || r.thumb || "")}')">${r.cover || r.thumb ? "" : esc(initials(r.label || r.artist))}</div>
          <b>${esc(r.title)}</b><span>${esc(r.artist)}</span></div>`).join("")}</div>` : `<p class="empty-s">Records you ♡ while digging land here.</p>`}</section>
      <section><h3>Digital Crates <a data-go="digital">Open →</a></h3>
        ${dig.length ? `<div class="hlist">${dig.filter(d => d.status !== "bought").slice(0, 6).map(d => `<div class="hrow" data-go="digital">${thumbOr(d.thumb, d.label)}
          <div class="t"><b>${esc(d.track_title || d.title)}</b><span>${esc(d.track_artist || d.artist)}${d.track_title ? ` · ${esc(d.title)}` : ""}</span></div></div>`).join("")}</div>`
          : `<p class="empty-s">Tap the USB button on a record or track to save it for buying digitally.</p>`}</section>
      <section><h3>Sets <a data-go="sets">Open →</a></h3>
        ${sets.length ? `<div class="hlist">${sets.slice(0, 6).map(s => `<div class="hrow" data-set="${s.id}"><div class="t"><b>${esc(s.name)}</b>
          <span>${s.n} records${s.master_bpm ? ` · master ${esc(s.master_bpm)} BPM` : ""}</span></div></div>`).join("")}</div>` : `<p class="empty-s">Build a set from any record with ＋.</p>`}</section>
    </div>
    <section><h3>Your crate</h3>
      <div class="crate-stats">
        <div><small>Mostly</small><div class="tags">${styles.map(([n, c]) => `<span class="tag">${esc(n)} · ${c}</span>`).join("") || "—"}</div></div>
        <div><small>Labels you return to</small><div class="tags">${labels.map(([n, c]) => `<span class="tag on">${esc(n)} · ${c}</span>`).join("") || "—"}</div></div>
        ${decade ? `<div><small>Sweet spot</small><b>the ${decade[0]}</b></div>` : ""}
        <div><small>Last sync</small><span class="mono">${ago(u.last_sync)}</span></div>
      </div></section>`;
}
$("#homeBody").onclick = async e => {
  const q = e.target.closest("[data-q]");
  if (q) {
    const k = q.dataset.q;
    if (k === "open") return show("dig");
    show("dig");
    state.crate = k.startsWith("u:") ? k : "me"; $("#crateSel").value = state.crate;
    state.base = k === "want" ? "want" : "collection"; state.styleSel = {};
    $$("#baseSeg button").forEach(x => x.classList.toggle("on", x.dataset.base === state.base));
    $("#oneRow").classList.add("hidden"); $("#kwRow").classList.add("hidden");
    if (k === "hole") setDisc(80); else if (k === "collection") setDisc(45);
    await refreshBase().catch(() => {});
    return runDig();
  }
  const ren = e.target.closest("[data-ren]"), del = e.target.closest("[data-del]");
  if (ren) { e.stopPropagation(); const d = (await api(`/api/users/${state.uid}/digs?limit=40`)).find(x => x.id === +ren.dataset.ren);
    const name = prompt("Name this dig", d?.name || digAutoTitle(d?.params)); if (name != null) { await api(`/api/digs/${ren.dataset.ren}`, { method: "PATCH", body: { name } }); renderHome(); loadPastDigs(); } return; }
  if (del) { e.stopPropagation(); if (confirm("Delete this dig?")) { await api(`/api/digs/${del.dataset.del}`, { method: "DELETE" }); renderHome(); loadPastDigs(); } return; }
  const dc = e.target.closest("[data-dig]");
  if (dc) { show("dig"); const d = await api(`/api/digs/${dc.dataset.dig}`); state.resStyle = "All"; renderDig(d); $("#pastSel").value = dc.dataset.dig; return; }
  const fd = e.target.closest("[data-found]");
  if (fd) { const list = await api(`/api/users/${state.uid}/found`); const r = list.find(x => x.id === +fd.dataset.found); if (r) openRecord(r, "found"); return; }
  const st = e.target.closest("[data-set]");
  if (st) { state.setId = +st.dataset.set; return show("sets"); }
  const go = e.target.closest("[data-go]");
  if (go) { const g = go.dataset.go; if (g === "found") { lib.kind = "found"; show("library"); } else show(g); }
};

history.replaceState({ view: "home", idx: 0 }, "", location.pathname); navMax.set(0); updateBackBtn();
setDisc(Number(store.get("adv", 45)));
loadUsers();

// ---------------------------------------------------------------- full screen (not offered where the browser can't, like iPhones)
const fullEl = () => document.fullscreenElement || document.webkitFullscreenElement;
const fullToggle = async () => {
  const d = document, h = d.documentElement;
  try { await (fullEl() ? (d.exitFullscreen || d.webkitExitFullscreen).call(d) : (h.requestFullscreen || h.webkitRequestFullscreen).call(h)); } catch {}
};
if (document.fullscreenEnabled || document.webkitFullscreenEnabled) {
  $("#fullBtn").classList.remove("hidden"); $("#fullBtn").onclick = fullToggle;
  for (const n of ["fullscreenchange", "webkitfullscreenchange"]) document.addEventListener(n, () => { const on = !!fullEl(); $("#fullBtn").classList.toggle("on", on); $("#fullBtn").title = on ? "Leave full screen (F or Esc)" : "Full screen (F)"; $("#fullBtn").setAttribute("aria-label", on ? "Leave full screen" : "Full screen"); });
  document.addEventListener("keydown", e => {
    if (e.key.toLowerCase() !== "f" || e.repeat || e.metaKey || e.ctrlKey || e.altKey || e.target.closest?.("input, select, textarea, [contenteditable]")) return;
    e.preventDefault(); fullToggle();
  });
}
