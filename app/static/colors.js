// Colors: four picks (background, panels, text, accent) and everything else worked out from them. Space Age and Space Age Night
// are the hardware skins with their own textures; the rest use the "flat" theme in style.css. Saved on this device.
const PALS = [["Space Age", "space", "#ec8a1e", "#dcdcd8", "#1f1e1c", "#ff9b2f"], ["Night", "night", "#4a2d1a", "#3a3b3e", "#ebe7e0", "#ff9b2f"],
  ["Saffron", 0, "#ec8a1e", "#dcdcd8", "#1f1e1c", "#ff9b2f"], ["303", 0, "#aeb2b7", "#ecece8", "#1c1c1e", "#e8402f"], ["909", 0, "#d8cfba", "#f6f1e4", "#23211e", "#f47a1f"],
  ["Dubplate", 0, "#0c3328", "#14503e", "#f5eed6", "#f4c430"], ["Klein", 0, "#1f35d8", "#f1f2ff", "#0d1452", "#ff6a45"], ["Blush", 0, "#ee9fb0", "#fff2f0", "#4a1026", "#e8447a"],
  ["Grape", 0, "#321a5c", "#482880", "#f7f0ff", "#ffb0d0"], ["Pool", 0, "#86c6da", "#f1fafc", "#10303c", "#ffd23f"], ["Blackout", 0, "#050505", "#171717", "#f2f2f2", "#f2f2f2"], ["Test press", 0, "#ffffff", "#f0f0ed", "#111111", "#ffe100"]]
  .map(([name, skin, ...c]) => ({ name, skin, c }));
const HEX = /^#[0-9a-f]{6}$/i;
const rgbOf = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)), hexOf = a => "#" + a.map(v => Math.round(v).toString(16).padStart(2, "0")).join("");
const lumOf = h => { const [r, g, b] = rgbOf(h).map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
const ratioOf = (a, b) => { const x = lumOf(a), y = lumOf(b); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); };
const mixOf = (a, b, t) => { const x = rgbOf(a), y = rgbOf(b); return hexOf(x.map((v, i) => v + (y[i] - v) * t)); };
const inkOn = c => ratioOf(c, "#141210") >= ratioOf(c, "#ffffff") ? "#141210" : "#ffffff";
const satOf = h => { const v = rgbOf(h); return Math.max(...v) - Math.min(...v); };
// The accent as lettering: pushed toward the text color until it can be read on that background.
function readable(c, on, ink) { let t = 0; while (t < 1 && ratioOf(mixOf(c, ink, t), on) < 4.5) t += .1; return mixOf(c, ink, Math.min(t, 1)); }

let pal = store.get("pal", null);
if (!Array.isArray(pal) || pal.length !== 4 || !pal.every(c => HEX.test(c))) pal = null;

function paintPal(c) {
  pal = c;
  const [room, pan, txt, acc] = c, rink = inkOn(room), light = lumOf(pan) > .3;
  const vars = { room, pan, txt, acc, rink, "on-acc": inkOn(acc), "acc-txt": readable(acc, pan, txt), "acc-room": readable(acc, room, rink),
    "good-c": readable(light ? "#1d7a4c" : "#6fdca4", pan, txt), "err-c": readable(light ? "#b3301a" : "#ff9a80", pan, txt), "warn-c": readable(light ? "#855700" : "#f2c46a", pan, txt), tone: light ? "light" : "dark" };
  Object.entries(vars).forEach(([k, v]) => document.documentElement.style.setProperty("--" + k, v));
  store.set("pal", c); store.set("palVars", vars);
}
function setLook(skin, c) { if (!skin) paintPal(c); applyTheme(skin || "flat"); drawColors(); }
// What the picker starts from: your own colors, or the skin you're on.
const curPal = () => store.get("theme", "space") === "flat" && pal ? pal : (PALS.find(p => p.skin === store.get("theme", "space")) || PALS[0]).c;

const sleeve = c => `<span class="sleeve" style="--a1:${c[0]};--a2:${c[1]};--a4:${c[3]}"><b></b><u></u></span>`;
function drawColors() {
  const c = curPal(), th = store.get("theme", "space");
  $("#colNow").innerHTML = sleeve(c);
  $("#colSw").innerHTML = PALS.map((p, i) => { const on = p.skin ? th === p.skin : th === "flat" && p.c.join() === c.join(); return `<button data-i="${i}" class="${on ? "on" : ""}" aria-pressed="${on}">${sleeve(p.c)}${p.name}</button>`; }).join("");
  c.forEach((v, i) => { $("#colP" + i).value = v; $("#colH" + i).textContent = v.toUpperCase(); });
  $("#colWarn").classList.toggle("hidden", ratioOf(c[1], c[2]) >= 4.5);
  $("#colFollow").checked = store.get("palFollow", false);
}
$("#colPicks").innerHTML = ["Background", "Panels", "Text", "Accent"].map((n, i) => `<label class="colpick"><input type="color" id="colP${i}"><span>${n}</span><span id="colH${i}"></span></label>`).join("");
$("#colPicks").oninput = e => { const c = curPal().slice(); c[+e.target.id.slice(-1)] = e.target.value; stopFollow(); setLook(0, c); };
$("#colSw").onclick = e => { const b = e.target.closest("button"); if (b) { const p = PALS[b.dataset.i]; stopFollow(); setLook(p.skin, p.c); } };
const stopFollow = () => store.set("palFollow", false);

// ---- colors from a record's cover
function palFrom(cols) {
  const room = [...cols].sort((a, b) => b.n * (40 + satOf(b.c)) - a.n * (40 + satOf(a.c)))[0].c;
  const far = c => { const x = rgbOf(c), y = rgbOf(room); return Math.hypot(...x.map((v, i) => v - y[i])); };
  const acc = cols.map(x => x.c).filter(c => far(c) > 70 && satOf(c) > 45).sort((a, b) => satOf(b) + far(b) / 3 - satOf(a) - far(a) / 3)[0] || (far("#ff9b2f") > 90 ? "#ff9b2f" : "#f4e04d");
  const dark = lumOf(room) < .1, pan = dark ? mixOf(room, "#ffffff", .1) : mixOf(room, "#ffffff", .85);
  return [room, pan, dark ? mixOf(room, "#ffffff", .93) : mixOf(room, "#0d0b0a", .85), acc];
}
async function matchRecord(quiet) {
  const r = player.rec || (typeof shelf !== "undefined" && shelf.r), say = m => { $("#colMsg").textContent = m; };
  if (!r) return say("Play or pick a record first.");
  try {
    const d = await api(`/api/release/${r.id}/colors`);
    if (quiet && player.rec !== r) return;
    setLook(0, palFrom(d.colors)); say(`Colors from ${r.title}`);
  } catch (e) { if (!quiet) say(e.message); }
}
$("#colMatch").onclick = () => matchRecord();
$("#colFollow").onchange = e => { store.set("palFollow", e.target.checked); if (e.target.checked) matchRecord(); };
let palRec = null;
document.addEventListener("rh:player", () => { if (player.rec && player.rec.id !== palRec) { palRec = player.rec.id; if (store.get("palFollow", false)) matchRecord(true); } });

const colOpen = on => { $("#colPop").classList.toggle("hidden", !on); $("#colBtn").setAttribute("aria-expanded", on); if (on) { drawColors(); $("#colMsg").textContent = ""; } };
$("#colBtn").onclick = () => colOpen($("#colPop").classList.contains("hidden"));
$("#colX").onclick = () => colOpen(false);
document.addEventListener("pointerdown", e => { const p = e.composedPath(); if (!p.includes($("#colPop")) && !p.includes($("#colBtn"))) colOpen(false); });
document.addEventListener("keydown", e => { if (e.key === "Escape") colOpen(false); });
if (store.get("theme", "space") === "flat") paintPal(pal || PALS[2].c);
drawColors();
