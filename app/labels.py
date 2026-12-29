"""Record labels for a thermal label printer (made for a Zebra GX420d: 203 dpi, 4.09" wide, ZPL).

One black-and-white picture is drawn at the printer's own resolution, and everything else is made from it:
the preview (PNG), a page to print from any computer (PDF), and the Zebra's own language (ZPL).
"""
import functools
import io
import os
import re
import socket

import segno
from PIL import Image, ImageDraw, ImageFont

DPI = 203
HEAD = 832                      # dots the print head can reach
FONTS = os.path.join(os.path.dirname(__file__), "fonts")
FALLBACKS = ["/usr/share/fonts-droid-fallback/truetype/DroidSansFallbackFull.ttf",
             "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]
MUSICAL = {"1A": "Abm", "2A": "Ebm", "3A": "Bbm", "4A": "Fm", "5A": "Cm", "6A": "Gm", "7A": "Dm", "8A": "Am", "9A": "Em", "10A": "Bm",
           "11A": "F#m", "12A": "Dbm", "1B": "B", "2B": "F#", "3B": "Db", "4B": "Ab", "5B": "Eb", "6B": "Bb", "7B": "F", "8B": "C",
           "9B": "G", "10B": "D", "11B": "A", "12B": "E"}


class LabelError(ValueError):
    pass


# ------------------------------------------------------------------ text
@functools.lru_cache(maxsize=256)
def font(kind, size):
    if kind == "head":
        f = ImageFont.truetype(os.path.join(FONTS, "ArchivoNarrow.ttf"), size)
        f.set_variation_by_axes([700])
        return f
    if kind == "fallback":
        path = next((p for p in FALLBACKS if os.path.exists(p)), None)
        return ImageFont.truetype(path, size) if path else None
    return ImageFont.truetype(os.path.join(FONTS, f"IBMPlexSansCondensed-{'SemiBold' if kind == 'bold' else 'Medium'}.ttf"), size)


@functools.lru_cache(maxsize=4096)
def _has(kind, ch):
    """Does this font have the character? (Missing ones all draw the same empty box.)"""
    f = font(kind, 40)
    return ch.isspace() or bytes(f.getmask(ch)) != bytes(f.getmask("\U0010fffe"))


def _runs(kind, text):
    """Split text so Japanese and other characters our fonts lack are drawn with a fallback font."""
    out = []
    for ch in text:
        k = kind if _has(kind, ch) or not font("fallback", 40) else "fallback"
        if out and out[-1][0] == k:
            out[-1][1] += ch
        else:
            out.append([k, ch])
    return out


def width(kind, size, text):
    return sum(font(k, size).getlength(t) for k, t in _runs(kind, text))


def draw_text(d, x, base, kind, size, text):
    for k, t in _runs(kind, text):
        d.text((x, base), t, font=font(k, size), fill=0, anchor="ls")
        x += font(k, size).getlength(t)


def clip(kind, size, text, room):
    if width(kind, size, text) <= room:
        return text
    while text and width(kind, size, text + "…") > room:
        text = text[:-1]
    return text.rstrip(" ,.-(–") + "…"


def fit(kind, text, room, big, small):
    """Largest size that fits the room, else the smallest size, shortened."""
    for s in range(big, small, -1):
        if width(kind, s, text) <= room:
            return s, text
    return small, clip(kind, small, text, room)


# ------------------------------------------------------------------ content
def show_key(key, how="camelot"):
    m = re.fullmatch(r"(\d{1,2})([AB])", key or "")
    if not m:
        return key or ""
    if how == "musical":
        return MUSICAL.get(key, key)
    if how == "openkey":
        return f"{(int(m[1]) - 8 + 12) % 12 + 1}{'m' if m[2] == 'A' else 'd'}"
    return key


def show_bpm(bpm):
    try:
        return str(int(float(bpm) + 0.5))
    except (TypeError, ValueError):
        return ""


def rows_for(rec, keys="camelot"):
    clean = lambda s: re.sub(r"\s+\(\d+\)(?=$|,)", "", s or "").strip()     # Discogs' "Artist (2)"
    out = []
    for t in rec.get("tracklist") or []:
        if not t.get("title"):
            continue
        who = clean(t.get("artist"))
        title = t["title"] if not who or who.lower() == clean(rec.get("artist")).lower() else f"{who} – {t['title']}"
        out.append({"pos": t.get("position") or "", "title": title, "bpm": show_bpm(t.get("bpm")), "key": show_key(t.get("key"), keys)})
    return out


def _split(rows, cols):
    """Two columns break between sides (A | B) when that's about even, else down the middle."""
    if cols == 1:
        return [rows]
    side = lambda r: re.sub(r"\d.*$", "", r["pos"])
    n = len(rows)
    breaks = [i for i in range(1, n) if side(rows[i]) != side(rows[i - 1])]
    at = min(breaks, key=lambda i: abs(i - n / 2), default=None)
    if at is None or max(at, n - at) > n * 0.7 + 1:
        at = (n + 1) // 2
    return [rows[:at], rows[at:]]


def _tracks(d, rows, x, y, w, h):
    """Draw the tracks as large as they'll go: one or two columns, whichever keeps titles whole and readable."""
    if not rows or h < 16:
        return
    best = None
    for cols in (1, 2) if len(rows) > 1 else (1,):
        groups = _split(rows, cols)
        most = max(len(g) for g in groups)
        gap = 26
        cw = (w - gap * (cols - 1)) / cols
        for s in range(46 if h > 500 else 34, 14, -1):
            step = min(h / most, s * 1.5)
            if step < s * 1.16:
                continue
            pos_w = max(width("bold", s, r["pos"]) for r in rows) + s * 0.55
            bpm_w = max(width("bold", s, r["bpm"] or "000") for r in rows)
            key_w = max(width("bold", s, r["key"] or "00A") for r in rows) + s * 0.7
            room = cw - pos_w - bpm_w - key_w - s * 1.1
            if room < s * 2:
                continue
            kept = sum(min(1, room / max(width("text", s, r["title"]), 1)) for r in rows) / len(rows)
            score = s * (1 - 2.2 * (1 - kept))
            if best is None or score > best[0]:
                best = (score, groups, s, step, cw, gap, pos_w, bpm_w, key_w, room)
    if not best:                                  # more tracks than the label can hold: show what fits
        s, step = 15, 17.5
        n = int(h // step)
        half = int(n * 2)
        if n < 1:
            return
        if len(rows) > half:
            left = len(rows) - half + 1
            rows = rows[:half - 1] + [{"pos": "", "title": f"+ {left} more", "bpm": "", "key": "", "note": True}]
        return _tracks_at(d, [rows[:n], rows[n:]], x, y, (w - 20) / 2, 20, s, step)
    _, groups, s, step, cw, gap, *_ = best
    _tracks_at(d, groups, x, y, cw, gap, s, step)


def _tracks_at(d, groups, x, y, cw, gap, s, step):
    rows = [r for g in groups for r in g]
    pos_w = max(width("bold", s, r["pos"]) for r in rows) + s * 0.55
    bpm_w = max(width("bold", s, r["bpm"] or "000") for r in rows)
    key_w = max(width("bold", s, r["key"] or "00A") for r in rows) + s * 0.7
    cap = s * 0.7
    for i, g in enumerate(groups):
        cx = x + i * (cw + gap)
        if i:
            d.line([(cx - gap / 2, y + 2), (cx - gap / 2, y + step * max(len(q) for q in groups) - 2)], fill=0, width=2)
        for j, r in enumerate(g):
            base = y + step * j + (step + cap) / 2
            right = cx + cw
            draw_text(d, cx, base, "bold", s, r["pos"])
            draw_text(d, cx + pos_w, base, "text", s, clip("text", s, r["title"], cw - pos_w - bpm_w - key_w - s * 1.1))
            if r.get("note"):
                continue
            # the box stays, empty, when there's no key: it can be filled in with a pen
            pad = min(step * 0.46, s * 0.62)
            mid = base - cap / 2
            d.rounded_rectangle([right - key_w, mid - pad, right - 1, mid + pad], radius=5, outline=0, width=2)
            draw_text(d, right - key_w / 2 - width("bold", s, r["key"]) / 2, base, "bold", s, r["key"])
            draw_text(d, right - key_w - s * 0.45 - width("bold", s, r["bpm"]), base, "bold", s, r["bpm"])


def genres(rec):
    """Discogs styles (House, Disco), which say more to a DJ than its genres (Electronic); those only if there are no styles."""
    return list(dict.fromkeys(rec.get("styles") or rec.get("genres") or []))


def _wrap(size, items, room):
    """Fill lines with "House, Deep House, Disco", keeping each genre together. None if a word is too wide."""
    lines = [""]
    parts = []
    for i, g in enumerate(items):
        g += "," if i < len(items) - 1 else ""
        parts += [g] if width("bold", size, g) <= room else g.split()      # only split a genre that can't fit on a line
    for w in parts:
        if width("bold", size, w) > room:
            return None
        both = f"{lines[-1]} {w}".strip()
        if width("bold", size, both) <= room:
            lines[-1] = both
        else:
            lines.append(w)
    return lines


def _under_code(d, items, x, w, y, h, big):
    """Genres under the QR code, centered, as large as fits (so fewer genres print bigger). One per line if there's room, else run together with
    commas; if even that doesn't fit, the last ones go. Returns where they end."""
    ways = [lambda s: items if all(width("bold", s, g) <= w for g in items) else None]
    ways += [lambda s, n=n: _wrap(s, items[:n], w) for n in range(len(items), 0, -1)]
    for way in ways:
        for s in range(big, 14, -1):
            lines = way(s)
            if lines and len(lines) * s * 1.16 <= h:
                for line in lines:
                    draw_text(d, x + (w - width("bold", s, line)) / 2, y + s * 0.8, "bold", s, line)
                    y += s * 1.16
                return y
    return y


def render(rec, w_in, h_in, qr=True, keys="camelot"):
    """The label as it's read, in printer dots. Pure black and white."""
    W, H = round(w_in * DPI), round(h_in * DPI)
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    m = max(14, min(24, round(min(W, H) * 0.065)))
    tall = H > W * 0.9
    k = min(1.6, max(0.62, (min(H, W * 0.75)) / 300))
    q_w = 0
    if qr:
        code = [list(r) for r in segno.make(f"https://www.discogs.com/release/{rec['id']}", error="m", micro=False).matrix]
        n = len(code)
        cell = max(3, min(int(min(H * (0.24 if tall else 0.52), W * 0.27) // n), 7))
        q_w = n * cell
        if q_w > H - 2 * m or q_w > W * 0.45:
            raise LabelError("This label is too small for a QR code. Turn the code off or pick a bigger size.")
        for r, line in enumerate(code):
            for c, on in enumerate(line):
                if on:
                    x0, y0 = W - m - q_w + c * cell, m + r * cell
                    d.rectangle([x0, y0, x0 + cell - 1, y0 + cell - 1], fill=0)
    lw = W - 2 * m - (q_w + max(18, m) if qr else 0)

    clean = re.sub(r"\s+\(\d+\)(?=$|,)", "", rec.get("artist") or "")
    s1, t1 = fit("head", clean, lw, round(50 * k), max(18, round(27 * k)))
    s2, t2 = fit("text", rec.get("title") or "", lw, round(37 * k), max(16, round(22 * k)))
    meta = " · ".join(str(v) for v in (rec.get("label"), rec.get("catno")) if v and str(v).lower() != "none")
    year = str(rec.get("year") or "")                    # first and bold, so it's quick to spot
    lead = lambda s: width("bold", s, year) + (width("text", s, " · ") if meta else 0) if year else 0
    big, small = round(27 * k), max(15, round(18 * k))
    s3 = next((s for s in range(big, small, -1) if lead(s) + width("text", s, meta) <= lw), small)
    y = m + s1 * 0.74
    draw_text(d, m, y, "head", s1, t1)
    y += s2 * 1.12
    draw_text(d, m, y, "text", s2, t2)
    y += s3 * 1.4
    draw_text(d, m, y, "bold", s3, year)
    if meta:
        at = m + lead(s3)
        if year:
            draw_text(d, m + width("bold", s3, year), y, "text", s3, " · ")
        draw_text(d, at, y, "text", s3, clip("text", s3, meta, lw - lead(s3)))
    y += round(13 * k)
    tw, bottom = lw, H - m
    tags = genres(rec)
    if qr:
        top = m + q_w + 3 * cell              # phones need some white around the code
        room = 6 * 26 if tall else H - m * 0.6 - top
        end = _under_code(d, tags, W - m - q_w, q_w, top, room, max(18, round(42 * k)))
        if tall:
            y, tw = max(y, end + 10), W - 2 * m
    elif tags:
        s4 = max(15, round(23 * k))
        y += s4 * 0.8
        draw_text(d, m, y, "bold", s4, clip("bold", s4, ", ".join(tags), lw))
        y += round(11 * k)
    d.line([(m, y), (m + tw, y)], fill=0, width=3)
    y += 8
    _tracks(d, rows_for(rec, keys), m, y, tw, bottom - y)
    return im.point(lambda p: 255 if p > 140 else 0).convert("1", dither=Image.Dither.NONE)


# ------------------------------------------------------------------ output
def png(im):
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def for_printer(im, sideways=False):
    """Turn it the way the roll feeds. Anything wider than the print head has to go sideways."""
    if sideways or im.width > HEAD:
        im = im.transpose(Image.Transpose.ROTATE_90)
    if im.width > HEAD:
        raise LabelError(f'Too wide: this printer reaches {HEAD / DPI:.2f}" across.')
    return im


def nudge(im, x=0.0, y=0.0):
    """Move the print on the label, in inches, to make up for how the roll sits. Stops before anything would be cut off."""
    ink = im.convert("L").point(lambda p: 255 - p).getbbox()
    if not ink or not (x or y):
        return im
    dx = max(-ink[0], min(round(x * DPI), im.width - ink[2]))
    dy = max(-ink[1], min(round(y * DPI), im.height - ink[3]))
    out = Image.new("1", im.size, 255)          # 255, not 1: 1 looks white here but prints black
    out.paste(im, (dx, dy))
    return out


def pdf(im):
    b = io.BytesIO()
    im.save(b, "PDF", resolution=DPI)
    return b.getvalue()


def zpl(im, copies=1):
    row = (im.width + 7) // 8
    data = im.point(lambda p: 255 - p).tobytes()         # ZPL wants 1 = black
    if im.width % 8:                                      # keep the padding bits at the row's end white
        mask = 0xFF << (8 - im.width % 8) & 0xFF
        b = bytearray(data)
        for i in range(row - 1, len(b), row):
            b[i] &= mask
        data = bytes(b)
    n = len(data)
    return (f"^XA^PW{im.width}^LL{im.height}^LH0,0^FO0,0^GFA,{n},{n},{row},{data.hex().upper()}^FS^PQ{copies}^XZ\n").encode()


def line_up(w_in, h_in, sideways=False):
    """Tell the printer the label size and have it find the gaps between labels. It feeds a few blanks and remembers."""
    w, h = round(w_in * DPI), round(h_in * DPI)
    if sideways or w > HEAD:
        w, h = h, w
    if w > HEAD:
        raise LabelError(f'Too wide: this printer reaches {HEAD / DPI:.2f}" across.')
    return f"^XA^MTD^MNY^PW{w}^LL{h}^LH0,0^JUS^XZ\n~JC\n".encode()


def send(target, data):
    """target: a network printer ('192.168.8.50' or '192.168.8.50:9100') or a USB printer on this server ('/dev/usb/lp0'),
    or one on somebody's Mac ('mac:name')."""
    target = (target or "").strip()
    if target.startswith("mac:"):
        from . import printers
        return printers.submit(target, data)
    if re.fullmatch(r"/dev/usb/lp\d", target):
        try:
            with open(target, "wb", buffering=0) as f:
                view = memoryview(data)
                while view:
                    view = view[f.write(view):]
        except FileNotFoundError as e:
            raise LabelError(f"No printer at {target}. Is it plugged into the Record Hole server and switched on?") from e
        except OSError as e:
            raise LabelError(f"Couldn't print to {target}: {e.strerror}") from e
        return
    m = re.fullmatch(r"([A-Za-z0-9._-]+)(?::(\d{2,5}))?", target)
    if not m:
        raise LabelError("Enter the printer's address, like 192.168.8.50 (or /dev/usb/lp0 if it's plugged into the server).")
    try:
        with socket.create_connection((m[1], int(m[2] or 9100)), timeout=6) as s:
            s.sendall(data)
    except (OSError, OverflowError) as e:
        raise LabelError(f"Couldn't reach a printer at {target}. Is it on, and is the address right?") from e
