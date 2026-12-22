// Record Hole — Bandcamp tab. Search Bandcamp, open releases, play them in the normal player
// (full tracks through /api/bc/stream, so pitch and Master Tempo work). Loaded after app.js.
const bc = { q: "", kind: "album", hits: [], recs: {}, token: 0, busy: new Set(), tol: store.get("bcTol", 0.04), keys: store.get("bcKeys", false) };
const BC_KINDS = { album: "releases", track: "tracks", artist: "artists", label: "labels" };

// One record object per Bandcamp URL, shared by the cards and the player.
function bcRec(h) {
  return bc.recs[h.url] ||= { source: "bandcamp", id: "bcu-" + Object.keys(bc.recs).length, uri: h.url, loaded: false,
    title: h.title, artist: h.artist, thumb: h.image, cover: h.image, tags: h.tags || [] };
}

async function bcLoad(r) {
  if (r.loaded) return r;
  const full = await api(`/api/bc/release?url=${encodeURIComponent(r.uri)}`);
  full.tracklist.forEach(t => { if (t.streamable) t.stream = `/api/bc/stream?url=${encodeURIComponent(full.uri)}&pos=${encodeURIComponent(t.position)}`; });
  Object.assign(r, full, { loaded: true });
  return r;
}

function bcOpen() {
  $("#bcQ").value = bc.q;
  bcNear();
  if (!bc.q) { $("#bcQ").focus(); bcRender(); }
}

async function bcSearch() {
  bc.q = $("#bcQ").value.trim();
  if (!bc.q) return;
  const token = ++bc.token;
  $("#bcHead").textContent = "Searching Bandcamp…"; $("#bcBody").innerHTML = "";
  try {
    const hits = await api(`/api/bc/search?q=${encodeURIComponent(bc.q)}&kind=${bc.kind}`);
    if (token !== bc.token) return;
    bc.hits = hits;
    bcRender();
  } catch (e) { if (token === bc.token) $("#bcHead").textContent = e.message; }
}

const bcPlayable = () => bc.hits.filter(h => h.kind === "album" || h.kind === "track").map(bcRec);

function bcRender() {
  const n = bc.hits.length, what = BC_KINDS[bc.kind];
  $("#bcHead").innerHTML = !bc.q ? `Search Bandcamp for artists, releases and labels. Tracks play right here in the player.`
    : !n ? `Nothing on Bandcamp for “${esc(bc.q)}” in ${what}.`
    : `${n} ${n === 1 ? what.replace(/s$/, "") : what} for “${esc(bc.q)}”` +
      (bcPlayable().length ? ` · <a href="#" id="bcPlayAll">▶ Play all</a> · <a href="#" id="bcShuffle">Shuffle</a>` : "");
  $("#bcBody").innerHTML = bc.hits.map(h => h.kind === "album" || h.kind === "track" ? bcCardHTML(bcRec(h)) : bcEntityHTML(h)).join("");
  const pa = $("#bcPlayAll"), sh = $("#bcShuffle");
  if (pa) pa.onclick = e => { e.preventDefault(); playAll(bcPlayable()); };
  if (sh) sh.onclick = e => { e.preventDefault(); playAll(bcPlayable(), true); };
}

// BPM/key badge: "◌ BPM" detects it from the Bandcamp audio; a known value opens a quick edit.
function bcBpmHTML(r, t) {
  if (bc.busy.has(`${r.uri}|${t.position}`)) return `<span class="keyed no">…</span>`;
  if (t.bpm) {
    const un = !t.bpm_ok;
    return `<span class="keyed bcbpm ${un ? "un" : ""}" data-act="bcedit" data-pos="${esc(t.position)}"
      title="${un ? "Detected from the Bandcamp audio" : "Set by hand"}${t.key_name ? ` · ${esc(t.key_name)}` : ""}. Click to fix it.">${un ? "~" : ""}${[t.bpm, fmtKey(t.key)].filter(Boolean).map(esc).join(" · ")}</span>`;
  }
  return t.streamable ? `<span class="keyed no bcbpm" data-act="bcdetect" data-pos="${esc(t.position)}" title="Detect BPM and key from the Bandcamp audio (a few seconds)">◌ BPM</span>` : "";
}

function bcTracksHTML(r) {
  if (!r.loaded) return `<div class="tracks"><button class="more" data-act="bctracks">Show tracks ⌄</button></div>`;
  if (!r.tracklist.length) return "";
  return `<div class="tracks">${r.tracklist.map(t => {
    const now = player.rec === r && player.track === t.position;
    return `<div class="trk ${now ? "playing" : ""} ${t.streamable ? "" : "nostream"}" data-act="track" data-pos="${esc(t.position)}"
      title="${t.streamable ? "Play the full track from Bandcamp" : "Not streamable on Bandcamp; Record Hole will look for it elsewhere"}">
      <span class="src ${t.streamable ? "" : "pv"}">${t.streamable ? "▶" : "▷"}</span><span class="pos">${esc(t.position)}</span>
      <span class="tt">${t.artist ? `<i>${esc(t.artist)} – </i>` : ""}${esc(t.title)}</span>${bcBpmHTML(r, t)}<span class="dur">${esc(t.duration || "")}</span>
      <button class="dg" data-act="tnext" data-pos="${esc(t.position)}" title="Play next, without stopping what's playing">${QNEXT}</button></div>`;
  }).join("")}</div>`;
}

function bcCardHTML(r) {
  const meta = [r.year || "", r.label, r.catno].filter(Boolean).map(esc).join(" · ");
  return `<div class="rcard bccard" data-id="${esc(r.id)}" data-url="${esc(r.uri)}">
    <div class="rtop">
      <div class="rthumb" style="background-image:url('${esc(r.cover || r.thumb || "")}')"></div>
      <div class="rinfo">
        <div class="artist">${esc(r.artist)}</div>
        <h4>${esc(r.title)}</h4>
        <div class="meta">${meta || (r.loaded ? "" : "&nbsp;")}</div>
        <div class="tags">${(r.tags || []).slice(0, 4).map(t => `<span class="tag">${esc(t)}</span>`).join("")}</div>
        <div class="credits"><a class="credit dlink" href="${esc(r.uri)}" target="_blank" rel="noopener">Open on Bandcamp ↗</a></div>
      </div>
    </div>
    ${bcTracksHTML(r)}
    <div class="ractions">
      <button class="listen" data-act="bcplay">▶ Play</button>
      ${r.loaded && r.tracklist.some(t => t.streamable && !t.bpm) ? `<button class="digfrom" data-act="bcdetectall" title="Detect BPM and key for every track on this release">◌ BPM all</button>` : ""}
    </div>
  </div>`;
}

function bcEntityHTML(h) {
  const meta = [h.kind === "label" ? "Label" : "Artist", h.location, h.genre].filter(Boolean).map(esc).join(" · ");
  return `<div class="rcard bccard bcent">
    <div class="rtop">
      <div class="rthumb ${h.image ? "" : "ini"}" style="background-image:url('${esc(h.image || "")}')">${h.image ? "" : esc(initials(h.name))}</div>
      <div class="rinfo">
        <h4>${esc(h.name)}</h4>
        <div class="meta">${meta}</div>
        <div class="tags">${(h.tags || []).slice(0, 4).map(t => `<span class="tag">${esc(t)}</span>`).join("")}</div>
        <div class="credits"><a class="credit dlink" href="${esc(h.url)}" target="_blank" rel="noopener">Open on Bandcamp ↗</a></div>
      </div>
    </div>
  </div>`;
}

function bcRerender(r) {
  const el = $(`#bcBody .bccard[data-url="${CSS.escape(r.uri)}"]`);
  if (el) el.outerHTML = bcCardHTML(r);
}

$("#bcBody").onclick = async e => {
  const btn = e.target.closest("[data-act]"), card = e.target.closest(".bccard[data-url]");
  if (!btn || !card) return;
  const r = bc.recs[card.dataset.url];
  const act = btn.dataset.act;
  try {
    if (act === "bctracks") { btn.textContent = "Loading…"; await bcLoad(r); return bcRerender(r); }
    if (act === "bcplay") { await bcLoad(r); bcRerender(r); return play(r); }
    if (act === "bcdetect") { e.stopPropagation(); return bcDetect(r, btn.dataset.pos); }
    if (act === "bcedit") { e.stopPropagation(); return bcEdit(r, btn.dataset.pos); }
    if (act === "bcdetectall") {
      await bcLoad(r);
      for (const t of r.tracklist.filter(t => t.streamable && !t.bpm)) await bcDetect(r, t.position).catch(() => {});
      return;
    }
    if (act === "tnext") { e.stopPropagation(); return queueNext(r, btn.dataset.pos); }
    if (act === "track") return playTrack(r, r.tracklist.find(t => t.position === btn.dataset.pos));
  } catch (err) { alert(err.message); }
};

$("#bcGo").onclick = bcSearch;
$("#bcQ").onkeydown = e => { if (e.key === "Enter") bcSearch(); };
$$("#bcKinds button").forEach(b => b.onclick = () => {
  bc.kind = b.dataset.k;
  $$("#bcKinds button").forEach(x => x.classList.toggle("on", x === b));
  if (bc.q) bcSearch(); else bcRender();
});
bcRender();

// ---------------------------------------------------------------- BPM catalog
// Every BPM we detect (or you type in) is saved on the server, so the "Near" panel can
// suggest saved Bandcamp tracks close to whatever is playing.

async function bcDetect(r, pos, overwrite = false) {
  const key = `${r.uri}|${pos}`;
  if (bc.busy.has(key)) return;
  bc.busy.add(key); bcRerender(r);
  try {
    const job = await api("/api/bc/analyze", { method: "POST", body: { url: r.uri, pos, overwrite } });
    const m = await pollJob(job, null);
    Object.assign(r.tracklist.find(t => t.position === pos), m);
  } catch (err) { toast(`BPM: ${err.message}`); }
  finally { bc.busy.delete(key); bcRerender(r); bcNear(); }
}

async function bcEdit(r, pos) {
  const t = r.tracklist.find(t => t.position === pos);
  const v = prompt(`BPM for “${t.title}”\n(Leave empty to detect it again from the audio.)`, t.bpm || "");
  if (v === null) return;
  if (!v.trim()) return bcDetect(r, pos, true);
  if (!(parseFloat(v) > 0)) return toast("That doesn't look like a BPM");
  Object.assign(t, await api("/api/bc/meta", { method: "POST", body: { url: r.uri, pos, bpm: v.trim() } }));
  bcRerender(r); bcNear();
}

// What's playing right now, with its BPM if we know it (Bandcamp or one of your Discogs tracks).
function bcNowPlaying() {
  const r = player.rec, q = player.queue?.[player.i];
  if (!r || !q?.pos) return null;
  const t = (r.tracklist || []).find(x => x.position === q.pos);
  return t ? { r, t, bpm: num(t.bpm), key: t.key } : null;
}

// Auto-detect: when a Bandcamp track starts playing and we don't know its BPM yet.
$("#pAudio").addEventListener("playing", () => {
  const np = bcNowPlaying();
  if (np && np.r.source === "bandcamp" && !np.bpm && np.t.streamable && store.get("bcAuto", true))
    bcDetect(np.r, np.t.position);
  else bcNear();
});

async function bcNear() {
  const el = $("#bcNear");
  if (!el) return;
  const np = bcNowPlaying();
  let rows = [], stats = { tracks: 0 };
  try {
    [stats, rows] = await Promise.all([api("/api/bc/stats"),
      np?.bpm ? api(`/api/bc/similar?bpm=${np.bpm}&tol=${bc.tol}${np.r.source === "bandcamp" ? `&url=${encodeURIComponent(np.r.uri)}&pos=${encodeURIComponent(np.t.position)}` : ""}`) : []]);
  } catch { return; }
  if (np?.bpm && bc.keys && np.key) rows = rows.filter(x => keyMatch(np.key, x.key)?.ok);
  bc.near = rows;
  const tols = [0.02, 0.04, 0.08].map(v => `<button data-tol="${v}" class="${bc.tol === v ? "on" : ""}">±${v * 100}%</button>`).join("");
  const head = np?.bpm
    ? `<b>Near ${esc(np.t.bpm)} BPM</b>${np.key ? ` · ${esc(fmtKey(np.key))}` : ""} <span class="muted">· from ${esc(np.t.title)}</span>`
    : np ? `<b>Near…</b> <span class="muted">· “${esc(np.t.title)}” has no BPM yet${np.r.source === "bandcamp" ? "" : ". Detect it with its key badge."}</span>`
    : `<b>Near…</b> <span class="muted">· play something to see saved tracks close to its BPM</span>`;
  el.innerHTML = `<div class="bcnear-top"><span class="bcnear-h">${head}</span>
      <div class="seg bctol">${tols}</div>
      <label class="bcchk"><input type="checkbox" id="bcKeysChk" ${bc.keys ? "checked" : ""}> Mixable keys only</label></div>
    ${np?.bpm ? (rows.length ? `<div class="bcnear-list">${rows.map((x, i) => {
      const km = np.key && x.key ? keyMatch(np.key, x.key) : null;
      return `<div class="bcnear-row" data-i="${i}" title="Play · ${esc(x.release)}${x.label ? ` · ${esc(x.label)}` : ""}">
        <img src="${esc(x.cover || "")}" alt="" loading="lazy">
        <span class="tt"><b>${esc(x.title)}</b><i>${esc(x.artist)} · ${esc(x.release)}</i></span>
        <span class="keyed ${x.bpm_ok ? "" : "un"}">${esc(x.bpm)}${x.time ? ` <small>${x.time === "double time" ? "2×" : "½×"}</small>` : ""}</span>
        <span class="keyed ${km ? (km.ok ? "" : "clash") : "no"}" title="${km ? esc(km.txt) : ""}">${esc(fmtKey(x.key) || "—")}</span>
        <span class="bcpitch ${Math.abs(x.pitch) > 8 ? "far" : ""}" title="Pitch needed to match">${x.pitch > 0 ? "+" : ""}${x.pitch}%</span></div>`;
    }).join("")}</div>` : `<p class="muted bcnear-empty">Nothing saved within ±${bc.tol * 100}% yet.</p>`) : ""}
    <div class="bcnear-foot muted"><label class="bcchk"><input type="checkbox" id="bcAutoChk" ${store.get("bcAuto", true) ? "checked" : ""}> Detect BPM as Bandcamp tracks play</label>
      · ${stats.tracks} track${stats.tracks === 1 ? "" : "s"} in your BPM catalog</div>`;
  $$(".bctol button", el).forEach(b => b.onclick = () => { bc.tol = +b.dataset.tol; store.set("bcTol", bc.tol); bcNear(); });
  $("#bcKeysChk").onchange = e => { bc.keys = e.target.checked; store.set("bcKeys", bc.keys); bcNear(); };
  $("#bcAutoChk").onchange = e => store.set("bcAuto", e.target.checked);
  $$(".bcnear-row", el).forEach(row => row.onclick = async () => {
    const x = bc.near[+row.dataset.i];
    const r = bcRec({ url: x.url, title: x.release, artist: x.artist, image: x.cover, tags: x.tags });
    try { await bcLoad(r); playTrack(r, r.tracklist.find(t => t.position === x.position)); } catch (err) { toast(err.message); }
  });
}
