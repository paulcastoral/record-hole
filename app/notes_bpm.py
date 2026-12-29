"""BPMs people typed into Discogs, in a release's notes or its track titles.

Strict on purpose: a number is only used when it's clear which track it belongs to. Anything ambiguous or contradictory is skipped.
"""
import re

NUM = r"(\d{2,3}(?:[.,]\d{1,2})?)"
WORD = r"b\.?\s?p\.?\s?m\b\.?(?:'?s\b)?"
PAIR = re.compile(rf"(?<![\d.,:/]){NUM}(?:\s*[/|]\s*{NUM})?\s*{WORD}|{WORD}\s*(?:is|of|at|approx\.?)?\s*[:=\-–(]?\s*(?<!\d){NUM}(?:\s*[/|]\s*{NUM})?(?![\d:'’\"]|[.,]\d)", re.I)
HAS = re.compile(rf"(?<![a-z]){WORD}", re.I)


def _num(v):
    n = float(v.replace(",", "."))
    return n if 55 <= n <= 210 else None


def _value(m):
    """One BPM out of a match. '80/160' is one track counted two ways; '118/124' could be two tracks, so it's nobody's."""
    a, b = [g for g in m.groups() if g] + [None] if len([g for g in m.groups() if g]) == 1 else [g for g in m.groups() if g][:2]
    x = _num(a)
    if not b or not x:
        return x if not b else None
    y = _num(b)
    if not y or abs(max(x, y) / min(x, y) - 2) > 0.03:
        return None
    return next((v for v in (x, y) if 85 <= v <= 170), x)


def _clean(s):
    s = re.sub(r"\[url=[^\]]*\](.*?)\[/url\]", r"\1", s or "", flags=re.S | re.I)
    s = re.sub(r"\[(?:a|l|r|m|t|g)=?([^\]]*)\]", r"\1", s)
    return re.sub(r"\[/?[a-z]+\]", "", s, flags=re.I).replace("\r", "")


def _tracks(rel):
    out = []
    for t in rel.get("tracklist") or []:
        for x in [t, *(t.get("sub_tracks") or [])]:
            if (x.get("position") or "").strip() and x.get("type_", "track") != "heading":
                out.append((x["position"], x.get("title") or ""))
    return out


def _places(line, tracks):
    """Where a line names a track, by position (A1, B, 2) or by its full title: [(start, end, position)], in order."""
    hits = []
    for pos, title in tracks:
        p = re.escape(pos.strip())
        if re.fullmatch(r"[A-Za-z]+\d+[a-z]?", pos.strip()):
            pat = rf"(?<![A-Za-z0-9]){p}(?![A-Za-z0-9])"
        else:        # a lone letter or number is only a position at the start, after "side"/"track", or right before a separator
            pat = rf"(?:(?<=^)|(?<=[\s,;/|(])){p}(?=\s*[:=)\]]|\s+[-–]\s|\.\s)|(?:side|track)\s+{p}(?![A-Za-z0-9])"
        hits += [(m.start(), m.end(), pos) for m in re.finditer(pat, line, 0 if len(pos) < 3 else re.I)]
        name = title.strip()
        if len(re.sub(r"\W", "", name)) >= 4 and sum(t.strip().lower() == name.lower() for _, t in tracks) == 1:
            hits += [(m.start(), m.end(), pos) for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)(?!\s*[(\[](?!\s*\d))", line, re.I)]
    hits.sort(key=lambda h: (h[0], -h[1]))
    out = []
    for h in hits:                                 # "A1 Song Name" is one mention; so is a short title inside a longer one
        if out and (h[0] < out[-1][1] or h[2] == out[-1][2]):
            out[-1] = (out[-1][0], max(out[-1][1], h[1]), out[-1][2])
        else:
            out.append(h)
    return out


def _from_line(line, tracks, listing):
    """[(position, bpm)] from one line. listing: we're under a 'BPM' heading, so plain numbers count."""
    at = _places(line, tracks)
    pairs = [(m.start(), m.end(), _value(m)) for m in PAIR.finditer(line)]
    if at and len({p for *_, p in at}) == len(at):
        # "BPM: A1 118, A2 124": the word once, a number right after each track
        nums = []
        for i, (s, e, pos) in enumerate(at):
            gap = line[e:at[i + 1][0] if i + 1 < len(at) else len(line)]
            m = re.match(rf"\s*[:=\-–(.]*\s*(?<![\d:]){NUM}(?!\d|[:'’\"]\d|[.,]\d|\s*[/|]\s*\d|\s*(?:rpm|copies|min|sec|kbps|hz|%|st\b|nd\b|rd\b|th\b))", gap, re.I)
            nums.append((pos, _num(m[1]) if m else None))
        if (listing or HAS.search(line)) and all(n for _, n in nums) and len(pairs) <= 1:
            return nums
        # "A1 - 118 BPM / A2 - 124 BPM" or "118 BPM (A1), 124 BPM (A2)": the same order all the way along
        if len(pairs) == len(at) and all(v for *_, v in pairs):
            first = at[0][0] < pairs[0][0]
            mixed = sorted([(s, 0) for s, *_ in at] + [(s, 1) for s, *_ in pairs])
            if [k for _, k in mixed] == ([0, 1] if first else [1, 0]) * len(at):
                return [(a[2], p[2]) for a, p in zip(at, pairs)]
    return []


def find(rel):
    """{position: BPM} for every track Discogs gives one clear BPM."""
    tracks, got = _tracks(rel), {}
    add = lambda pos, v: got.setdefault(pos, set()).add(v)
    for pos, title in tracks:
        found = list(PAIR.finditer(title))
        if len(found) == 1 and _value(found[0]):
            add(pos, _value(found[0]))
    notes = _clean(rel.get("notes"))
    if HAS.search(notes):
        listing = False
        for line in notes.split("\n"):
            if not line.strip():
                listing = False
                continue
            for pos, v in _from_line(line, tracks, listing):
                add(pos, v)
            if HAS.search(line) and not re.search(NUM, line):
                listing = True
        said = [_value(m) for m in PAIR.finditer(notes)]
        if len(tracks) == 1 and len(said) == 1 and said[0]:
            add(tracks[0][0], said[0])
    return {p: next(iter(v)) for p, v in got.items() if len(v) == 1}


def mentions(rel):
    return bool(HAS.search(rel.get("notes") or "") or any(HAS.search(t) for _, t in _tracks(rel)))
