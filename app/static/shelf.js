// The Collections screen: a list (or covers) on the right, and on wide screens the record you're on at the left with the player docked in it.
const shelf = { r: null, kind: "collection", goes: false, view: store.get("libView", "list") };
const wide = matchMedia("(min-width: 1000px)");
const sideOn = () => wide.matches && state.view === "library";

const bpmsOf = r => (r.tracklist || []).map(t => parseFloat(t.bpm)).filter(Boolean);
const loBpm = r => { const b = bpmsOf(r); return b.length ? Math.min(...b) : 0; };
function bpmSpan(r) { const b = bpmsOf(r); if (!b.length) return "–"; const lo = Math.round(Math.min(...b)), hi = Math.round(Math.max(...b)); return lo === hi ? `${lo}` : `${lo}–${hi}`; }
function keySpan(r) { const k = [...new Set((r.tracklist || []).map(t => t.key).filter(Boolean))]; return k.length ? `<b>${esc(fmtKey(k[0]))}</b>${k.length > 1 ? `<small>+${k.length - 1}</small>` : ""}` : "–"; }
const priceOf = r => r.lowest_price ? `$${Number(r.lowest_price).toFixed(2)}` : "–";

// "Goes with this": a track within 6% of what's playing, in a key that fits. A track with no key counts on tempo alone.
const nowTrack = () => player.rec && (player.rec.tracklist || []).find(t => t.position === player.track);
function goesWith(r) {
  const n = nowTrack(), b = parseFloat(n?.bpm); if (!b || r.id === player.rec.id) return false;
  return (r.tracklist || []).some(t => { const x = parseFloat(t.bpm); return x && Math.abs(x / b - 1) <= .06 && (!t.key || !n.key || keyMatch(n.key, t.key)?.ok); });
}

const thumbDiv = (r, cls = "") => { const u = r.thumb || r.cover; return `<div class="cv ${cls} ${u ? "" : "ini"}" ${u ? `style="background-image:url('${esc(u)}')"` : ""}>${u ? "" : esc(initials(r.label || r.artist))}</div>`; };
const STAT = { bought: "✓ Bought", heard: "♪ Heard", wanted: "♥ Wanted" };
function rowHTML(r) {
  return `<div class="lrow" data-id="${r.id}" tabindex="0">${thumbDiv(r)}
    <div class="lwho"><b>${esc(r.artist)}</b><span>${esc(r.title)}</span><small>${[r.year, ...(r.styles || []).slice(0, 2), lib.kind === "found" ? STAT[r.status] || STAT.wanted : ""].filter(Boolean).map(esc).join(" · ")}</small></div>
    <span class="lbpm">${bpmSpan(r)}</span><span class="lkey">${keySpan(r)}</span><span class="lprice">${priceOf(r)}</span>
    <button class="lmore ghost" aria-label="More for ${esc(r.title)}">•••</button></div>`;
}
const listHead = `<div class="lhead"><span></span><span>Record</span><span class="lbpm">BPM</span><span class="lkey">Key</span><span class="lprice" title="Lowest Discogs price when this record's details were last loaded">From</span><span></span></div>`;

// ---- the side
function renderSide() {
  const el = $("#libSide"); if (!el) return;
  if (!sideOn()) { if (el.contains($("#pMain"))) undockPlayer(); return; }
  const playing = !$("#player").classList.contains("hidden") && player.rec;
  const r = playing || (shelf.r && lib.all[lib.kind].find(x => x.id === shelf.r.id)) || shelf.r || lib.all[lib.kind][0];
  shelf.r = shelf.shown = r || null;
  if (el.contains($("#pMain"))) undockPlayer();
  if (!r) { el.innerHTML = ""; el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const deck = store.get("libArt", "cover") === "deck", art = r.cover || r.thumb;
  const img = art ? `<img src="${esc(art)}" alt="">` : `<div class="ini">${esc(initials(r.label || r.artist))}</div>`;
  el.innerHTML = `<div class="lsart ${deck ? "asdeck" : ""}">${deck
      ? `<div class="platter"><div class="disc"><div class="dlabel">${img}</div><i></i></div><div class="shine"></div>
          <svg class="tonearm" viewBox="0 0 110 260" aria-hidden="true"><circle cx="82" cy="34" r="24" class="ta1"/><g><path d="M82 34V170L58 216" class="ta2"/><rect x="74" y="4" width="16" height="22" rx="3" class="ta3"/><path d="M63 206l-14 27-10-5 13-27z" class="ta4"/></g><circle cx="82" cy="34" r="9" class="ta3"/></svg></div>`
      : `<button class="lscover" data-s="open" aria-label="Open ${esc(r.title)}">${img}</button>`}
      <button class="lsflip" data-s="flip">${deck ? "Show the cover" : "Show a turntable"}</button></div>
    <div class="lsname"><h2>${esc(r.title)}</h2><p>${esc(r.artist)}</p><small>${[r.year, r.label, r.catno].filter(Boolean).map(esc).join(" · ")}</small></div>
    <div class="lsacts">${playing ? "" : `<button data-s="play">▶ Play</button>`}<button class="ghost" data-s="dig">⛏ Dig from this</button><button class="ghost" data-s="set">＋ Set</button><button class="ghost" data-s="more" aria-label="More">•••</button></div>
    <div class="pslot"></div><div class="lstracks">${sideTracks(r)}</div>`;
  dockPlayer(); sideSpin();
}
function sideTracks(r) {
  if (!r.tracklist) return `<p class="muted">Loading tracks…</p>`;
  return r.tracklist.map(t => `<div class="ltrk ${player.rec?.id === r.id && player.track === t.position ? "playing" : ""}" data-pos="${esc(t.position)}" tabindex="0" title="${srcTip(t)}">
    <span class="pos">${esc(t.position)}</span><span class="tt">${t.artist ? `<i>${esc(t.artist)} – </i>` : ""}${esc(t.title)}</span>
    <button class="lmeta" data-s="meta" title="BPM and key">${t.bpm || t.key ? `${t.bpm ? Math.round(parseFloat(t.bpm)) : "–"} <b>${t.key ? esc(fmtKey(t.key)) : "–"}</b>` : "＋ BPM"}</button>
    <button class="lsave ${state.digital[`${r.id}:${t.position}`] ? "on" : ""}" data-s="save" title="Save to your Digital Crates" aria-label="Save to your Digital Crates">${USB}</button></div>`).join("");
}
// Called whenever the player moves: same record, just move the highlight; another record, redraw.
function syncSide() {
  if (state.view !== "library") return;
  if (sideOn()) {
    if (player.rec !== shelf.shown || !document.body.classList.contains("docked")) renderSide();
    else $("#libSide .lstracks").innerHTML = sideTracks(player.rec);
  }
  if (shelf.goes || !!parseFloat(nowTrack()?.bpm) !== !!$("#libStyles [data-goes]")) renderLibrary(); else markRow();
}
function markRow() { const id = sideOn() ? shelf.r?.id : player.rec?.id; $$("#library [data-id]").forEach(x => x.classList.toggle("on", Number(x.dataset.id) === id)); }
function sideSpin() {
  const p = $("#libSide .platter"); if (!p) return;
  const going = !$("#player").classList.contains("hidden") && (player.mode === "audio" ? !audio().paused : yt?.getPlayerState?.() === 1);
  p.classList.toggle("spin", !!going);
  const f = Number($("#pSeek").value) / 1000; p.style.setProperty("--arm", going || f ? `${8 + f * 15}deg` : "-6deg");
}
setInterval(sideSpin, 500);
document.addEventListener("rh:player", syncSide);
wide.addEventListener("change", () => { if (state.view === "library") { renderSide(); dockPlayer(); markRow(); } });

async function shelfPlay(r, t) {
  shelf.r = r;
  if (r.lean || !r.tracklist) { try { await fillRecord(r); } catch {} }
  if (shelf.r !== r) return;                                // clicked another one meanwhile
  const i = lib.shown.indexOf(r);
  player.setMode = null; player.resume = null; player.records = i >= 0 ? lib.shown : []; player.ri = Math.max(0, i);    // carries on down the list
  if (t) playTrack(r, t, true); else play(r, null, true);
}

function recMenu(r, at) {
  $("#recMenu")?.remove();
  const m = document.createElement("div"); m.id = "recMenu"; m.className = "recmenu"; m.setAttribute("role", "menu");
  const go = { "Open the record": () => openRecord(r, lib.kind), "Dig from this": () => digFrom(r), "Play next": () => queueNext(r, r.tracklist?.[0]?.position), "Add to a set": () => openSetModal(r),
    "See pressings": () => openPressings(r), "Print a label": () => openLabel(r), "Open on Discogs ↗": () => window.open(r.uri || `https://www.discogs.com/release/${r.id}`, "_blank", "noopener") };
  m.innerHTML = Object.keys(go).map(k => `<button role="menuitem">${k}</button>`).join("");
  document.body.append(m);
  const b = at.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(innerWidth - m.offsetWidth - 8, b.right - m.offsetWidth)) + "px";
  m.style.top = (b.bottom + m.offsetHeight + 8 > innerHeight ? Math.max(8, b.top - m.offsetHeight - 4) : b.bottom + 4) + "px";
  m.onclick = async e => { const f = go[e.target.textContent]; if (!f) return; m.remove(); try { if (r.lean || !r.tracklist) await fillRecord(r); await f(); } catch (err) { alert(err.message); } };
  m.firstChild.focus();
}
document.addEventListener("pointerdown", e => { const m = $("#recMenu"); if (m && !m.contains(e.target)) m.remove(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") $("#recMenu")?.remove(); });
addEventListener("scroll", () => $("#recMenu")?.remove(), { passive: true });

$("#libSide").onclick = async e => {
  const r = shelf.r; if (!r) return;
  const a = e.target.closest("[data-s]")?.dataset.s, row = e.target.closest(".ltrk"), t = row && r.tracklist.find(x => x.position === row.dataset.pos);
  try {
    if (a === "flip") { store.set("libArt", store.get("libArt", "cover") === "deck" ? "cover" : "deck"); return renderSide(); }
    if (a === "open") return openRecord(r, lib.kind);
    if (a === "play") return shelfPlay(r);
    if (a === "dig") return digFrom(r);
    if (a === "set") return openSetModal(r);
    if (a === "more") return recMenu(r, e.target);
    if (a === "meta") return openMeta(r.id, t.position);
    if (a === "save") { await toggleDigital(r, t.position, t.title, t.artist || ""); $("#libSide .lstracks").innerHTML = sideTracks(r); return; }
    if (t) return shelfPlay(r, t);
  } catch (err) { alert(err.message); }
};
$("#libSide").onkeydown = e => { if (e.key === "Enter" && e.target.classList.contains("ltrk")) e.target.click(); };

$("#library").onclick = e => {
  const x = e.target.closest("[data-id]"); if (!x) return;
  const r = lib.all[lib.kind].find(r => r.id === Number(x.dataset.id));
  if (e.target.closest(".lmore")) return recMenu(r, e.target);
  if (!wide.matches) return openRecord(r, lib.kind);
  shelfPlay(r);
};
$("#library").onkeydown = e => { if (e.key === "Enter" && e.target.classList.contains("lrow")) e.target.click(); };
$("#libViewSeg").onclick = e => { const b = e.target.closest("button"); if (!b) return; shelf.view = b.dataset.v; store.set("libView", shelf.view); renderLibrary(); };
