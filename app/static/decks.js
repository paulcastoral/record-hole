// The Decks tab: two real turntables, heard by the helper on the computer with the mixer. What's on each deck is kept on
// the server, so every page with this tab open shows the same thing. Loaded after app.js and uses its helpers.
const dk = { es: null, uid: null, tab: "play", s: null, last: null, take: [], goes: 0, match: null, asked: "", askAt: 0, timer: 0, run: 0, lib: null, libAt: 0,
  shown: 60, angle: 0, turn: 0, recent: [], lockAt: null, counted: false, rounds: 0, verdict: null, err: ["", ""], disc: 0, addTo: 0 };
const dkClock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const dkWrap = (x, n) => ((x + n / 2) % n + n) % n - n / 2;
const dkBase = () => `/api/users/${state.uid}/decks`;
const dkOn = () => state.view === "decks";

function openDecks() {
  if (dk.es && dk.uid === state.uid) return;
  closeDecks();
  if (!state.uid) return;
  Object.assign(dk, { uid: state.uid, s: null, last: null, match: null, asked: "", lib: null, goes: 0, err: ["", ""], disc: dk.disc + 1 });
  $("#dkFind").value = ""; $("#dkAdd").classList.add("hidden"); $("#dkHits").innerHTML = $("#dkDisc").innerHTML = $("#dkGoes").innerHTML = $("#dkPick").innerHTML = ""; $("#dkCards").innerHTML = "";
  dkTab(dk.tab);
  const es = dk.es = new EventSource(`${dkBase()}/events`);
  es.addEventListener("state", e => { if (dk.es === es) dkState(JSON.parse(e.data)); });
  es.addEventListener("readings", e => { if (dk.es === es) for (const m of JSON.parse(e.data)) dkReading(m); });
  es.onerror = () => { if (dk.es === es) dkWarn("Lost the connection to Record Hole. Trying again."); };
}
function closeDecks() { dk.es?.close(); dk.es = null; clearTimeout(dk.timer); }
async function decksRefresh() { try { const s = await api(dkBase()); if (dkOn()) { dk.lib = null; dk.asked = ""; dkState(s); } } catch {} }

function dkTab(t) {
  dk.tab = t;
  $$("#dkTabs button").forEach(b => b.classList.toggle("on", b.dataset.t === t));
  $$(".dkscreen").forEach(x => x.classList.toggle("hidden", x.id !== `dk-${t}`));
  if (t === "replay") dkLoadTake();
  if (t === "setup") dkHow();
}
$("#dkTabs").onclick = e => { const b = e.target.closest("[data-t]"); if (b) dkTab(b.dataset.t); };
function dkWarn(html) { $("#dkStatus").classList.toggle("hidden", !html); $("#dkStatus").innerHTML = html || ""; }

async function dkDo(what, body = {}) {      // every change goes through the server, then comes back to all pages
  const uid = state.uid;
  const s = await api(`${dkBase()}/do`, { method: "POST", body: { do: what, ...body } });
  if (uid === state.uid && dkOn()) dkState(s);
  return s;
}

// ---- the two decks
function dkState(s) {
  const had = dk.s; dk.s = s;
  dkWarn(!s.helper ? `<b>The helper isn't running.</b> It listens to the mixer from the computer it's plugged into. <button class="ghost sm" data-t="setup">How to start it</button>` : s.status ? esc(s.status) : "");
  if (s.helper !== had?.helper && dk.tab === "setup") dkHow();
  $("#dkRange").value = String(s.prefs.range); $("#dkOct").checked = s.prefs.octave; $("#dkFits").checked = s.prefs.fits; $("#dkShazam").checked = s.prefs.shazam; $("#dkAuto").checked = s.prefs.auto;
  const has = d => d.track || d.speed;
  if (!has(s.decks[dk.goes]) && has(s.decks[1 - dk.goes])) dk.goes = 1 - dk.goes;
  $$("#dkWith button").forEach(b => b.classList.toggle("on", Number(b.dataset.i) === dk.goes));
  s.decks.forEach((d, i) => dkCard(i, d));
  if (had && s.decks.some((d, i) => d.saved !== had.decks[i].saved || d.track?.bpm !== had.decks[i].track?.bpm)) dk.lib = null;
  dkMatchSoon();
}
$("#dkStatus").onclick = e => { const b = e.target.closest("[data-t]"); if (b) dkTab(b.dataset.t); };
const dkBpm = t => t.bpm ? `${t.bpm_ok ? "" : "~"}${t.bpm} BPM` : "no BPM yet";
function dkCard(i, d) {
  const t = d.track, n = i + 1;
  if (!$("#dkCards").children.length) $("#dkCards").innerHTML = [0, 1].map(j => `<div class="dkpanel dkdeck ${j ? "b" : ""}" data-i="${j}"></div>`).join("");
  const box = $("#dkCards").children[i];
  const html = `<div class="dkwho">Deck ${n}</div>
    <div class="dktrack">${t ? `<span data-a="open">${thumbOr(t.thumb, t.label, "tthumb")}</span>` : ""}<div><b>${t ? `${esc(t.position)}&nbsp; ${esc(t.title)}` : d.cued ? "Next up" : "No track picked"}</b>
      <small>${t ? `${esc(t.artist)} · ${esc(t.record)} · ${esc(dkBpm(t))}${t.key ? ` · ${esc(fmtKey(t.key))}` : ""}${d.learned ? ` · remembered ${dkClock(d.learned)} of it` : ""}` : d.cued ? "" : `Play it, or find it below and press Deck ${n}.`}</small></div></div>
    ${d.cued ? `<div class="dkcued">Next on this deck: <b>${esc(d.cued.position)} ${esc(d.cued.title)}</b> by ${esc(d.cued.artist)}. It goes on when you lift the needle. <button class="ghost sm" data-a="uncue">Cancel</button></div>` : ""}
    <div class="dkbtns">${d.pick.map(p => `<button data-a="load" data-r="${p.release_id}" data-p="${esc(p.position)}">Yes: ${esc(p.position)}, ${esc(p.record)}</button>`).join("")}
      ${d.unknown ? `<button data-a="discogs" data-q="${esc(d.unknown)}">Find it on Discogs</button>` : ""}</div>
    <div class="dknum">${d.steady ? `${(d.steady * d.times).toFixed(1)} BPM` : "--"}</div>
    <div>${d.steady ? "Steady." : d.live ? "Listening for a steady beat." : "Silent. Play the record."}</div>
    <label class="check"><input type="checkbox" data-a="reset" ${d.reset ? "checked" : ""}> Reset is on, so the pitch is at 0%</label>
    <div class="dkbtns"><button data-a="save" ${t && d.steady && d.reset ? "" : "disabled"}>Save BPM</button>
      <button class="ghost" data-a="half" ${d.steady ? "" : "disabled"}>Half</button><button class="ghost" data-a="double" ${d.steady ? "" : "disabled"}>Double</button>
      ${d.saved ? `<button class="ghost" data-a="undo">Undo</button>` : ""}
      ${t?.next || d.last?.next ? `<button class="ghost" data-a="load" data-r="${(t || d.last).release_id}" data-p="${esc((t || d.last).next)}">Next: ${esc((t || d.last).next)}</button>` : ""}
      ${!t && d.last ? `<button class="ghost" data-a="load" data-r="${d.last.release_id}" data-p="${esc(d.last.position)}">Same track again</button>` : ""}
      ${!t ? `<button class="ghost" data-a="add">＋ Add a record I own</button>` : ""}
      ${t ? `<button class="ghost" data-a="clear">Not this one</button>` : ""}</div>
    ${dk.err[i] ? `<div class="dkerr" role="alert">${esc(dk.err[i])}</div>` : ""}
    <div class="dknote" aria-live="polite">${esc(d.note || (t && d.steady && !d.reset ? "To save this BPM, turn reset on and tick the box." : d.hint))}${d.note && d.hint ? `<br>${esc(d.hint)}` : ""}</div>`;
  if (box.dataset.h !== html) { const f = box.contains(document.activeElement) && document.activeElement.dataset.a; box.innerHTML = html; box.dataset.h = html; if (f) box.querySelector(`[data-a="${f}"]`)?.focus(); }
}
$("#dkCards").onclick = async e => {
  const b = e.target.closest("[data-a]"); if (!b) return;
  const deck = Number(b.closest("[data-i]").dataset.i), a = b.dataset.a, t = dk.s.decks[deck].track;
  if (a === "open") return openRecord({ id: t.release_id, artist: t.record_artist, title: t.record, thumb: t.thumb, label: t.label }, "collection");
  if (a === "discogs") return dkDiscogs(b.dataset.q, deck);
  if (a === "add") return dkAddOpen(deck, dk.s.decks[deck].unknown || "");
  dk.err[deck] = "";
  if (b.tagName === "BUTTON") b.disabled = true;
  try {
    if (a === "load") await dkDo("load", { deck, release_id: Number(b.dataset.r), position: b.dataset.p });
    else if (a === "half" || a === "double") await dkDo("times", { deck, value: a === "half" ? 0.5 : 2 });
    else if (a === "reset") await dkDo("reset", { deck, value: b.checked });
    else await dkDo(a, { deck });
  } catch (err) { dk.err[deck] = (a === "save" ? "Didn't save. " : "") + err.message; }
  if (dk.s) { $("#dkCards").children[deck].dataset.h = ""; dkCard(deck, dk.s.decks[deck]); }
};

// ---- what you own that goes with it
const dkPrefs = { dkOct: "octave", dkFits: "fits", dkShazam: "shazam", dkAuto: "auto", dkRange: "range" };
for (const [id, name] of Object.entries(dkPrefs)) $("#" + id).onchange = e => dkDo(name, { value: id === "dkRange" ? Number(e.target.value) : e.target.checked })
  .then(() => { if (name === "fits") dkGoes(); }).catch(err => { $("#dkGoesSum").textContent = "⚠ " + err.message; });
$("#dkWith").onclick = e => { const b = e.target.closest("[data-i]"); if (!b || !dk.s) return; dk.goes = Number(b.dataset.i); dk.match = null; $("#dkPick").innerHTML = ""; dkState(dk.s); };
function dkMatchSoon() {
  const d = dk.s.decks[dk.goes], p = dk.s.prefs, t = d.track;
  const want = JSON.stringify([dk.goes, d.speed, d.times, d.reset, t && [t.release_id, t.position, t.bpm, t.bpm_ok, t.key], p.range, p.octave]);
  if (want === dk.asked) return;
  clearTimeout(dk.timer);
  dk.timer = setTimeout(() => dkMatch(want), Math.max(0, dk.askAt + 1200 - Date.now()));     // a moving pitch fader shouldn't reload the list constantly
}
async function dkMatch(want) {
  const run = ++dk.run; dk.asked = want; dk.askAt = Date.now();
  try { const m = await api(`${dkBase()}/match?deck=${dk.goes}`); if (run !== dk.run || !dkOn()) return; if (m.deck !== dk.match?.deck) dk.shown = 60; dk.match = m; dkGoes(); }
  catch (e) { if (run === dk.run) { $("#dkGoesSum").textContent = "⚠ " + e.message; dk.asked = ""; } }
}
function dkKeyOf(t) {      // the two keys as they'll sound: pitching a record moves its key
  const m = dk.match; if (!m.key || !t.key) return null;
  const k = keyMatch(m.key, shiftKey(t.key, t.shift));
  return k?.ok && Math.abs(t.bend) > 0.3 ? { ...k, txt: `${k.txt}, a bit ${t.bend > 0 ? "sharp" : "flat"}` } : k;
}
const dkPct = p => `${p > 0 ? "+" : p < 0 ? "−" : ""}${Math.abs(p).toFixed(1)}%`;
function dkFitting() { const f = dk.s.prefs.fits; return dk.match.tracks.map(t => ({ ...t, km: dkKeyOf(t) })).filter(t => !f || t.km?.ok); }
function dkRow(t, big) {
  const other = 2 - dk.goes;
  return `<div class="dkrow ${t.tier === 2 ? "doubt" : ""} ${big ? "big" : ""}" data-r="${t.release_id}" data-p="${esc(t.position)}">
    <span class="attnart" data-a="open">${thumbOr(t.thumb, t.label, "tthumb")}</span>
    <div class="attnwhat"><b>${esc(t.position)}&nbsp; ${esc(t.title)}</b><small>${esc([t.artist, t.record, t.catno].filter(Boolean).join(" · "))}</small>
      ${t.tier === 2 ? `<small class="attnwhy">Check BPM: ${esc(t.why)}${t.suggest ? `. Probably ${esc(t.suggest)}` : ""}</small>` : ""}</div>
    <div class="dkfit"><b>${dkPct(t.pct)}</b><small>${t.bpm_ok ? "" : "~"}${esc(t.bpm)}${t.times === 2 ? " ×2" : t.times === 0.5 ? " ÷2" : ""} BPM</small></div>
    <div class="dkkey ${t.km ? t.km.ok ? "ok" : "no" : ""}">${t.key ? `<b>${t.km?.ok ? "✓ " : ""}${esc(fmtKey(t.key))}</b><small>${t.km ? esc(t.km.txt) : ""}</small>` : `<small>no key</small>`}</div>
    <div class="dkbtns"><button class="sm ${big ? "" : "ghost"}" data-a="cue">Deck ${other}</button><button class="ghost sm" data-a="set">＋ Set</button></div></div>`;
}
function dkGoes() {
  const m = dk.match; if (!m || !dk.s) return;
  const d = dk.s.decks[dk.goes], list = m.bpm ? dkFitting() : [];
  $("#dkSurprise").disabled = !list.some(t => t.tier < 2);
  if (!m.bpm) { $("#dkGoesSum").textContent = d.track ? "That track has no BPM yet. Play it, and this fills in once the beat is steady." : `Play a record on deck ${dk.goes + 1}, or pick one, and I'll list what you own that goes with it.`; $("#dkGoes").innerHTML = ""; return; }
  const n = list.length;
  $("#dkGoesSum").textContent = `${n} ${n === 1 ? "track" : "tracks"} within ±${m.range}% of ${m.bpm} BPM, ${m.from === "deck" ? "the speed it's playing now" : "the BPM on file"}.${m.semitones ? ` At this pitch it sounds in ${fmtKey(shiftKey(m.key, m.semitones)) || "another key"}.` : ""}${m.key ? "" : " No key for this track, so keys aren't marked."}`;
  const names = ["Confirmed", "Scanned, not confirmed", "Check BPM first"];
  let tier = -1;
  $("#dkGoes").innerHTML = list.slice(0, dk.shown).map(t => { const h = t.tier !== tier ? `<h3>${names[tier = t.tier]} <span class="attnn">${list.filter(x => x.tier === t.tier).length}</span></h3>` : ""; return h + dkRow(t); }).join("")
    + (n > dk.shown ? `<button class="ghost" id="dkMore">Show more (${n - dk.shown})</button>` : "");
}
$("#dkSurprise").onclick = () => {
  const all = dkFitting().filter(t => t.tier < 2), had = $("#dkPick .dkrow");
  const key = t => `${t.release_id}|${t.position}`, pool = all.filter(t => !had || key(t) !== `${had.dataset.r}|${had.dataset.p}`), t = (pool.length ? pool : all)[Math.floor(Math.random() * (pool.length || all.length))];
  if (t) $("#dkPick").innerHTML = `<h3>Pull this one</h3>${dkRow(t, true)}`;
};
$("#dk-play").addEventListener("click", async e => {
  if (e.target.id === "dkMore") { dk.shown += 100; return dkGoes(); }
  const b = e.target.closest(".dkrow [data-a]"); if (!b) return;
  const row = b.closest(".dkrow"), rid = Number(row.dataset.r), pos = row.dataset.p, a = b.dataset.a;
  const t = [...(dk.match?.tracks || []), ...(dk.lib || [])].find(x => x.release_id === rid && x.position === pos);
  const r = { id: rid, artist: t.record_artist, title: t.record, thumb: t.thumb, label: t.label, year: t.year };
  row.querySelector(".dkerr")?.remove();
  try {
    if (a === "open") return await openRecord(r, "collection");
    if (a === "set") return await openSetModal(r, pos);
    const deck = b.dataset.deck !== undefined ? Number(b.dataset.deck) : 1 - dk.goes;
    b.disabled = true;
    const s = await dkDo(a, {     // "load" (from Find): this is what's playing. "cue" (from Goes with): this goes on next
       deck, release_id: rid, position: pos });
    b.textContent = s.decks[deck].cued ? `Next on deck ${deck + 1}` : `On deck ${deck + 1}`;
    setTimeout(() => { b.disabled = false; b.textContent = `Deck ${deck + 1}`; }, 2500);
  } catch (err) { b.disabled = false; row.insertAdjacentHTML("beforeend", `<div class="dkerr" role="alert">${esc(err.message)}</div>`); }
});

// ---- find a track by hand
const dkFold = s => (s || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
async function dkLibrary() {
  if (!dk.lib) { const uid = state.uid, l = (await api(`/api/users/${uid}/tracks?limit=100000`)).tracks.filter(t => t.position); if (uid !== state.uid) return []; for (const t of l) t.words = dkFold([t.title, t.artist, t.record, t.label, t.catno, t.position].join(" ")); dk.lib = l; }
  return dk.lib;
}
$("#dkFind").oninput = async () => {
  const typed = $("#dkFind").value.trim(), words = dkFold(typed).split(/\s+/).filter(Boolean);
  if (!words.length) { $("#dkHits").innerHTML = ""; return; }
  let lib; try { lib = await dkLibrary(); } catch (e) { $("#dkHits").innerHTML = `<p class="dkerr">${esc(e.message)}</p>`; return; }
  if (typed !== $("#dkFind").value.trim()) return;
  const found = lib.filter(t => words.every(w => t.words.includes(w))).sort((a, b) => a.release_id - b.release_id || a.position.localeCompare(b.position, undefined, { numeric: true }));
  $("#dkHits").innerHTML = found.slice(0, 40).map(t => `<div class="dkrow" data-r="${t.release_id}" data-p="${esc(t.position)}"><span class="attnart" data-a="open">${thumbOr(t.thumb, t.label, "tthumb")}</span>
      <div class="attnwhat"><b>${esc(t.position)}&nbsp; ${esc(t.title)}</b><small>${esc([t.artist, t.record, t.catno].filter(Boolean).join(" · "))} · ${esc(dkBpm(t))}</small></div>
      <div class="dkbtns"><button class="sm" data-a="load" data-deck="0">Deck 1</button><button class="sm" data-a="load" data-deck="1">Deck 2</button></div></div>`).join("")
    + (found.length > 40 ? `<p class="hint">Showing 40 of ${found.length}. Add a word to narrow it.</p>` : found.length ? "" : `<p class="hint">Nothing in your collection matches that.</p>`)
    + `<button class="ghost" id="dkAsk">Search Discogs for "${esc(typed)}"</button>`;
};
$("#dkHits").addEventListener("click", e => { if (e.target.id === "dkAsk") dkDiscogs($("#dkFind").value.trim(), dkNameless()); });

// ---- a record you don't have here yet: Found, or your real Discogs collection
const dkAbout = (...p) => p.filter(Boolean).join(" · ");
function dkItem(name, small, ...btns) {
  const x = document.createElement("div"); x.className = "dkrow";
  x.innerHTML = `<div class="attnwhat"><b>${esc(name)}</b><small>${esc(small)}</small></div><div class="dkbtns"></div>`;
  for (const [text, on, off] of btns) { const b = document.createElement("button"); b.className = "ghost sm"; b.textContent = text; b.disabled = !!off; b.onclick = () => on(b, x); x.lastChild.append(b); }
  return x;
}
const dkFail = (x, text) => { x.querySelector(".dkerr")?.remove(); x.insertAdjacentHTML("beforeend", `<div class="dkerr" role="alert">${esc(text)}</div>`); };
function dkUndoable(x, text, undo) {
  x.querySelector(".dkdone")?.remove(); x.insertAdjacentHTML("beforeend", `<div class="dkdone">${esc(text)} <button class="ghost sm">Undo</button></div>`);
  x.querySelector(".dkdone button").onclick = async e => { e.target.disabled = true; try { await undo(); x.querySelector(".dkdone").remove(); } catch (err) { e.target.disabled = false; dkFail(x, err.message); } };
}
// The deck that's playing something with no name yet, so a record you add goes on the right one.
const dkNameless = () => { const i = dk.s?.decks.findIndex(d => d.live && !d.track) ?? -1; return i < 0 ? dk.goes : i; };
function dkAddOpen(deck, q) {
  dk.addTo = deck; dk.disc++;
  dkTab("play"); $("#dkAdd").classList.remove("hidden"); $("#dkAddTitle").textContent = `Add the record on deck ${deck + 1}`; $("#dkAddQ").value = q; $("#dkDisc").innerHTML = "";
  $("#dkAdd").scrollIntoView({ block: "nearest" }); if (q) dkDiscogs(q, deck); else $("#dkAddQ").focus();
}
$("#dkAddClose").onclick = () => { dk.disc++; $("#dkAdd").classList.add("hidden"); };
$("#dkAddForm").onsubmit = e => { e.preventDefault(); const q = $("#dkAddQ").value.trim(); if (q) dkDiscogs(q, dk.addTo); };
async function dkWhich(rid, title, undo) {      // it's yours now: which track is playing?
  const run = ++dk.disc, box = $("#dkDisc"), uid = state.uid, deck = dk.addTo;
  box.innerHTML = `<h3>${esc(title)} is in your collection. Which track is playing on deck ${deck + 1}?</h3><p class="hint">Loading its tracks.</p>`;
  if (undo) { const x = document.createElement("div"); box.append(x); dkUndoable(x, "Added to your Discogs collection.", async () => { await undo(); dkAddOpen(deck, $("#dkAddQ").value); }); }
  try {
    const ts = ((await api(`/api/users/${uid}/release/${rid}`)).tracklist || []).filter(t => t.position && t.title); if (run !== dk.disc) return;
    box.querySelector(".hint").textContent = ts.length ? "Once you pick it, I'll remember how it sounds." : "Discogs has no track list for this pressing.";
    for (const t of ts) box.append(dkItem(`${t.position}  ${t.title}`, [t.artist, t.duration, t.bpm && `${t.bpm} BPM`].filter(Boolean).join(" · "), [`On deck ${deck + 1}`, async (b, x) => {
      b.disabled = true;
      try { await dkDo("load", { deck, release_id: rid, position: t.position }); $("#dkAdd").classList.add("hidden"); $("#dkCards").scrollIntoView({ block: "nearest" }); } catch (e) { b.disabled = false; dkFail(x, e.message); }
    }]));
  } catch (e) { if (run === dk.disc) dkFail(box, e.message); }
}
async function dkDiscogs(q, deck = dk.addTo) {
  const run = ++dk.disc, box = $("#dkDisc"), base = `/api/users/${state.uid}`;
  dk.addTo = deck; dkTab("play"); $("#dkAdd").classList.remove("hidden"); $("#dkAddTitle").textContent = `Add the record on deck ${deck + 1}`; $("#dkAddQ").value = q;
  box.innerHTML = `<p class="hint">Searching.</p>`; $("#dkAdd").scrollIntoView({ block: "nearest" });
  try {
    const [got, have] = await Promise.all([api(`${base}/search?q=${encodeURIComponent(q)}`), api(`${base}/found`)]);
    if (run !== dk.disc) return;
    const mine = new Set(have.map(x => x.id)); box.lastChild.textContent = got.results.length ? "" : "Nothing on Discogs matches that. Try the catalog number printed on the label.";
    for (const r of got.results.slice(0, 8)) box.append(dkItem(dkAbout(r.artist, r.title), dkAbout(r.year, r.label, r.catno, r.format, r.country),
      [mine.has(r.id) ? "In Found" : "Add to Found", async (b, x) => {
        b.disabled = true;
        try {
          if (!(await api(`${base}/found`)).some(y => y.id === r.id)) { await api(`${base}/release/${r.id}`); await api(`${base}/found/${r.id}`, { method: "POST", body: { status: "heard" } });
            dkUndoable(x, "It's in Found.", async () => { await api(`${base}/found/${r.id}`, { method: "DELETE" }); b.disabled = false; b.textContent = "Add to Found"; }); }
          b.textContent = "In Found";
        } catch (e) { b.disabled = false; dkFail(x, "Didn't add it. " + e.message); }
      }, mine.has(r.id)],
      r.mine === "collection" ? ["Yours: pick the track", () => dkWhich(r.id, r.title)] : ["I own this", () => dkPressings(r)]));
  } catch (e) { if (run === dk.disc) box.innerHTML = `<p class="dkerr">${esc(e.message)}</p>`; }
}
async function dkPressings(r) {
  const run = ++dk.disc, box = $("#dkDisc"), base = `/api/users/${state.uid}`, plain = s => dkFold(String(s || "")).replace(/[^a-z0-9]/g, "");
  box.innerHTML = `<h3>Which pressing of ${esc(r.title)} do you own?</h3><p class="hint">Loading pressings.</p>`; $("#dkAdd").scrollIntoView({ block: "nearest" });
  try {
    const got = (await api(`${base}/release/${r.id}/pressings`)).pressings; if (run !== dk.disc) return;
    const vinyl = got.filter(v => (v.major || []).some(m => /vinyl|acetate|lathe|flexi/i.test(m)) || /vinyl/i.test(v.format || "")), list = vinyl.length ? vinyl : got;
    box.lastChild.textContent = `${list.length} ${list.length === 1 ? "pressing" : "pressings"}. This adds the one you pick to your real Discogs collection.`;
    const cat = document.createElement("input"), out = document.createElement("div"); cat.type = "search"; cat.placeholder = "Catalog number, label, country or year"; cat.setAttribute("aria-label", cat.placeholder);
    if (list.length >= 6) box.append(cat);
    box.append(out);
    const draw = () => {
      const words = cat.value.split(/\s+/).map(plain).filter(Boolean), whole = plain(cat.value);
      const hits = list.filter(v => { const t = [v.catno, v.label, v.country, v.year, v.format].map(plain); return !whole || t.join("").includes(whole) || words.every(w => t.some(y => y.includes(w))); });
      out.replaceChildren(...hits.slice(0, 15).map(v => dkItem(dkAbout(v.catno, v.label) || r.title, dkAbout(v.year, v.country, v.format), [v.owned ? "Yours: pick the track" : "Add this one", async (b, x) => {
        if (v.owned) return dkWhich(v.id, r.title);
        x.querySelector(".dkerr")?.remove();
        const all = [...out.querySelectorAll("button")].filter(y => !y.disabled); all.forEach(y => { y.disabled = true; }); b.textContent = "Adding";
        try {      // never tried twice by itself: a slow answer could mean two copies on Discogs
          const done = await api(`${base}/collection/${v.id}`, { method: "POST" });
          v.owned = true; dk.lib = null; dk.asked = ""; if (dk.s) dkMatchSoon();
          return dkWhich(v.id, r.title, done.instance_id && (async () => { await api(`${base}/collection/${v.id}?instance=${done.instance_id}`, { method: "DELETE" }); v.owned = false; dk.lib = null; }));
        } catch (e) { b.textContent = "Add this one"; b.disabled = false; dkFail(x, "Didn't add it. " + e.message); }
        all.forEach(y => { if (y !== b) y.disabled = false; });
      }])));
      if (hits.length > 15 || !hits.length) out.insertAdjacentHTML("beforeend", `<p class="hint">${hits.length ? `Showing 15 of ${hits.length}. Type part of your catalog number to narrow it.` : "No pressing matches that."}</p>`);
    };
    cat.oninput = draw; draw();
  } catch (e) { if (run === dk.disc) box.innerHTML = `<p class="dkerr">${esc(e.message)}</p>`; }
}

// ---- live readings, five a second
function dkReading(m) {
  if (dk.last && m.t < dk.last.t) Object.assign(dk, { take: [], recent: [], lockAt: null, verdict: null });     // the helper was restarted
  dk.last = m;
  if (m.offset !== null) { dk.take.push([m.t, m.offset]); if (dk.take.length > 9000) dk.take.shift(); }
  dkSee(m); dkEar(m);
  if (dk.tab === "setup") dkLevels(m);
  if (dk.tab === "replay") dkReplay();
}
function dkLevels(m) {
  if (!$("#dkLevels").children.length) $("#dkLevels").innerHTML = [0, 1].map(i => `<div class="dkpanel ${i ? "b" : ""}"><div class="dkwho">Deck ${i + 1}</div><div class="dknum"></div><div>Signal<div class="dkbar"><i></i></div></div><div class="dknote"></div></div>`).join("");
  m.decks.forEach((d, i) => {
    const x = $("#dkLevels").children[i], live = d.db > -56, found = d.bpm && d.sure > 0.12;
    x.querySelector(".dknum").textContent = !live ? "Silent" : found ? `${d.bpm.toFixed(1)} BPM` : "Not sure yet";
    x.querySelector("i").style.width = `${Math.max(0, Math.min(100, (d.db + 60) * 2))}%`;
    x.querySelector(".dknote").textContent = !live ? "Start the record and check the channel fader is up." : found ? "Steady beat found." : "Listening. This needs about 5 seconds of drums.";
  });
}
function dkSee(m) {
  const [a, b] = m.decks, put = (id, t) => { if ($(id).textContent !== t) $(id).textContent = t; };
  put("#dkB0", a.bpm && a.sure > 0.12 ? `${a.bpm.toFixed(1)} BPM` : "--");
  put("#dkB1", m.offset !== null && m.diff !== null ? `${(a.bpm * (1 + m.diff / 100)).toFixed(1)} BPM` : b.bpm && b.sure > 0.12 ? `${b.bpm.toFixed(1)} BPM` : "--");
  if (m.offset === null) { put("#dkMs", "--"); put("#dkWhere", ""); put("#dkSpeed", ""); return put("#dkAdvice", a.db > -56 && b.db > -56 ? "Listening for the beat" : "Play both records"); }
  const turn = -m.offset / (60000 / a.bpm) * 90;
  dk.angle += dkWrap(turn - dk.turn, 90); dk.turn = turn;
  $("#dkRing").style.transform = `rotate(${dk.angle}deg)`;
  const off = Math.abs(m.offset), on = off < 12;
  put("#dkMs", `${Math.round(off)} ms`); put("#dkWhere", on ? "together" : m.offset > 0 ? "deck 2 behind" : "deck 2 ahead");
  if (m.moving || m.diff === null) return put("#dkSpeed", "Settling");
  const near = Math.abs(m.diff) < 0.15;
  put("#dkSpeed", near ? "Same speed" : `${Math.abs(m.diff).toFixed(2)}% too ${m.diff < 0 ? "slow" : "fast"}`);
  put("#dkAdvice", !near ? (m.diff < 0 ? "Deck 2 is slow. Bring the pitch up." : "Deck 2 is fast. Bring the pitch down.") : on ? "Locked. Hold it there." : m.offset > 0 ? "Speeds match. Push deck 2 forward." : "Speeds match. Hold deck 2 back.");
}
function dkSay(big, small, tone) { if ($("#dkEar").textContent !== big) $("#dkEar").textContent = big; $("#dkEarSmall").textContent = small; $("#dkEar").dataset.tone = tone || ""; }
function dkEar(m) {
  if (m.offset === null) { dk.recent = []; dk.lockAt = null; return dkSay("Not sure yet", "Play both records, somewhere with clear drums."); }
  const off = Math.abs(m.offset);
  dk.recent.push([m.t, off]); dk.recent = dk.recent.filter(r => m.t - r[0] < 1.1);
  if (off < (dk.lockAt === null ? 12 : 22)) {
    if (dk.lockAt === null) { dk.lockAt = m.t; dk.counted = false; }
    dk.verdict = null;
    const bars = Math.floor((m.t - dk.lockAt) * m.decks[0].bpm / 240);
    if (bars < 16) return dkSay("Locked", `Hold it there. ${bars} of 16 bars.`, "good");
    if (!dk.counted) { dk.counted = true; dk.rounds++; $("#dkRounds").textContent = `Rounds held: ${dk.rounds}`; }
    return dkSay("Held it", "Knock deck 2 out of time and go again.", "good");
  }
  dk.lockAt = null;
  const change = off - dk.recent[0][1];
  if (Math.abs(change) > 9) dk.verdict = { good: change < 0, until: m.t + 2.5 };
  if (dk.verdict && m.t < dk.verdict.until) return dk.verdict.good ? dkSay("Right way", "The kicks are getting closer. Keep going.") : dkSay("Other way", "The kicks are getting further apart.", "bad");
  dkSay("Fix deck 2", "Listen to the kicks. Decide if deck 2 is ahead or behind, then nudge it.");
}
async function dkLoadTake() { dkReplay(); const uid = state.uid; try { const t = await api(`${dkBase()}/take`); if (uid === state.uid) { dk.take = t; dkReplay(); } } catch {} }
function dkReplay() {
  const k = dk.take;
  if (k.length < 10) { $("#dkHeld").textContent = "Nothing recorded yet"; $("#dkLine").setAttribute("d", ""); $("#dkStory").textContent = "Play both records and mix. The replay fills in by itself."; $("#dkEnd").textContent = "0:00"; return; }
  const t0 = k[0][0], span = k[k.length - 1][0] - t0 || 1; let d = "", prev = null, best = 0, start = null, first = null;
  for (const [t, off] of k) {
    const x = (t - t0) / span * 1000, y = 140 + Math.max(-100, Math.min(100, off)) * 1.4;
    d += (prev && t - prev[0] < 1 && Math.abs(off - prev[1]) < 150 ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
    if (Math.abs(off) > 15 || (prev && t - prev[0] > 1)) start = null;
    if (Math.abs(off) <= 15) { if (start === null) start = t; best = Math.max(best, t - start); if (first === null && t - start >= 4) first = start - t0; }
    prev = [t, off];
  }
  $("#dkLine").setAttribute("d", d); $("#dkEnd").textContent = dkClock(span);
  $("#dkHeld").textContent = best >= 4 ? `Longest hold: ${dkClock(best)}` : "No hold yet";
  $("#dkStory").textContent = first === null ? "You haven't kept it within 15 ms for 4 seconds yet." : `You first locked it ${dkClock(first)} into the take.`;
}
$("#dkFresh").onclick = async () => { await dkDo("fresh").catch(() => {}); dk.take = []; dkReplay(); dkTab("ear"); };

function dkHow() {
  const me = state.users.find(u => u.id === state.uid)?.name || "", quote = s => `'${s.replace(/'/g, `'\\''`)}'`, many = state.users.length > 1;
  const first = `curl -fsSL -o ~/Downloads/record_hole_decks.py ${location.origin}/decks/record_hole_decks.py && uv run ~/Downloads/record_hole_decks.py --record-hole ${location.origin}${many ? ` --user ${quote(me)}` : ""}`;
  $("#dkHow").innerHTML = `<p><b>${dk.s?.helper ? "It's running." : "It isn't running."}</b> It runs on the computer the mixer is plugged into. The first time, or after an update, paste this into Terminal there:</p>
    <pre id="dkCmd">${esc(first)}</pre><button class="ghost sm" id="dkCopy">Copy</button>
    <p>After that, this is enough:</p><pre>uv run ~/Downloads/record_hole_decks.py</pre>
    <p>It sends tempo readings to Record Hole, never the sound. If macOS asks to let Terminal use the microphone, say yes: that's how it hears the mixer.</p>`;
}
$("#dkHow").onclick = async e => {
  if (e.target.id !== "dkCopy") return;
  try { await navigator.clipboard.writeText($("#dkCmd").textContent); e.target.textContent = "Copied"; }
  catch { const r = document.createRange(); r.selectNodeContents($("#dkCmd")); const s = getSelection(); s.removeAllRanges(); s.addRange(r); e.target.textContent = document.execCommand("copy") ? "Copied" : "Selected. Press Cmd-C"; }     // plain http pages can't use the clipboard
};
