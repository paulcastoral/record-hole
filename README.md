# Record Hole 🕳️

*Like a rabbit hole, but for records.*

Find records you'll love, starting from your Discogs collection. Runs on your own box, shared with a few friends.

- **Home** (click the Record Hole logo; it's also the landing page):
  - One-click digs: your collection, Down the hole, your wantlist, or a friend's crate.
  - **Your digs** as cards. Name them (✎), reopen them, or delete them. Unnamed digs describe themselves, e.g. "Collection · Down the hole · only Deep House · 70 records · 12 new artists · Strictly Rhythm, Prescription".
  - Recently found, digital crate, sets, and your crate at a glance: top styles, the labels you return to, your sweet-spot decade, and collection value.
- **← → arrows** next to the logo, plus the browser's Back/Forward, step through where you've been and restore scroll.
- **Dig**: choose *whose crate* (yours, a friend's on this server, or any collector's public Discogs collection) and base it on your Collection, Wantlist, Both, a folder, or One record.
  - **Narrow the base**, with a live "37 of 517" count and Clear: style chips (tap = keep only, again = leave out, again = clear), artist/label/title text, years, format, only this folder / leave out folder, added since, and **Browse the crate** to leave out specific records, artists or labels.
  - **Discovery**: *Familiar* (labels and artists you already return to, well-loved records), *Balanced*, or *Down the hole* (follows remixers, aliases and players further out, favoring obscure records and new names). There's a fine-tune slider too.
  - **Dig depth**: Quick (~35 Discogs calls, 40 results), Normal (~60, 80) or Deep (~95, 120). Cached data makes repeat digs much cheaper.
  - Options: skip what I own or want, skip records I've been shown before (with reset), new-to-me artists only (fills every slot with new names), has vinyl release.
  - After each dig, a **Done** line: how many records came back, how many are by new artists or on labels you don't have, and Discogs calls vs cache hits.
- **Results** have a 0–100 match score, a NEW ARTIST badge, and *On Label* / *Via Person* chips showing why each one turned up (hover "Data provided by Discogs." for the full reasons). They show have/want with the want-to-have ratio, which turns red above 1× (more people want it than have it), plus the lowest price. You can filter by style, sort (best match, new artists first, most wanted, most in demand, want/have ratio, highest rated, cheapest, fewest for sale, rarest, newest, oldest, artist A–Z), and Play all.
  - The best ~45 come with full details. The rest are "lean" to save API calls: tick **Load ratings & prices** to fill them in.
- **Search** (header box on every page, or press `/`):
  - **Releases / Artists / Labels** search all of Discogs. Release results show have/want and whether you own or want them, with one card per record (♡ opens every pressing). Clicking one opens its record sheet.
  - **Artist and label pages** show the discography with **⛏ Dig from this artist / label**, which digs outward from their records (up to 25), skipping the ones they made and anything you own.
  - **Yours** searches your collection, wantlist, found, digital crate, sets and individual tracks in one go.
- **Everything is clickable**:
  - The cover opens the record's label page (discography + ⛏ Dig from this label).
  - Each artist name opens that artist's page, so multi-artist records link to every artist, and the label name opens the label.
  - Chips open their page: *On Label* → the label, *Via Person* → that person, *Alias of X* → X.
  - Style chips filter the current results to that style; click again to clear.
  - "Open on Discogs ↗" always opens Discogs in a new window.
- **Aliases & groups**: when a dig follows an artist, it also follows their other names and the groups they're in (e.g. Ian Pooley → Bluelite), shown as *Alias of X* / *Group with X* chips.
- **Taste profile** shows the labels you return to, the people in your credits, your artists and styles, and which threads each dig pulled.
- **Tracks on every card**: click any track to play the **full track**. **▶** means the YouTube video embedded on the record's Discogs page (matched to the track by its mix name), **▷** means Record Hole searched YouTube for that exact track (best match on title, artist and length, remembered after the first time), and **♪** means an Apple 30-second preview (the fallback, or everything if you pick "Apple previews (faster)" in Settings → Listening). Videos are embedded, never downloaded. Each track has **＋** (add it to a set) and **◇** (digital crate).
- **♡ Wantlist** opens a **pressing picker** with every pressing, with the earliest vinyl suggested and have/want for each. Expand a pressing to play its tracks, see whether they're keyed, and **+ add** a track to a set, then ♡ the exact pressing you want.
- **Decks**: practice beatmatching on two real turntables, and see what you own that goes with the record that's playing.
  - A small **helper** runs on the computer your DJM-450 is plugged into and sends tempo readings (never audio) to Record Hole, so a phone or tablet can be the display. **Decks > Setup** has the command to start it (it needs [uv](https://docs.astral.sh/uv/)). Every page with the tab open shows the same decks.
  - **See it** (two rings), **By ear** (tells you which way you're going, not how far) and **Replay**.
  - **Save BPM** needs reset on (pitch at 0%). It confirms or corrects a scanned BPM and leaves the key alone.
  - **Goes with** lists your tracks within your pitch range of the speed playing *now*: confirmed BPMs first, then scanned ones (~), then doubtful ones marked Check BPM. Keys are compared as they'll sound once pitched. **Surprise me** picks one to practice on.
  - Records you've confirmed are remembered by their sound on the helper's computer (`~/.beatmatch_trainer/records`). Shazam is asked about unknown ones only if you leave that on.
- **◇ Digital crate**: save whole records or single tracks you want digitally. It's local only and never touches your Discogs wantlist. Each item gets quick links to Bandcamp, Beatport, Juno, Traxsource, Apple and YouTube, plus To get / Got it tabs and CSV export.
- **⛏ Dig from this** digs outward from that one record. **✕** hides a record forever.
- **Collections**: Collection / Wantlist / Found tabs with a summary line, search, sort, shuffle, style chips and a cover grid. Tap a cover for its record sheet: Listen, Dig from this, wantlist, digital crate, add to a set, Open on Discogs, and the full clickable tracklist.
- **Found**: everything you hearted through Record Hole. Mark the ones you bought.
- **Pitch** (the **±** button in the player), Technics-style:
  - A pitch fader with **±6 / ±10 / ±16 / WIDE (±50)** ranges, ±0.1% nudge buttons, a readout, and **Reset** (or double-click the fader).
  - **Master Tempo**: off gives vinyl-style pitch, where the key moves with the speed and the readout shows the new key; on locks the key.
  - The BPM readout follows the fader ("127.3 BPM · from 124"). **Detect BPM** opens the analyzer for unkeyed tracks.
  - In a set, **Match master tempo** pitches each track to the set's master BPM as it plays, so you hear the transitions as they'll actually sit.
  - How it works: the embedded YouTube player can only do coarse, key-locked speed steps, so as soon as you pitch a YouTube track, Record Hole switches it to **deck mode**. Your server downloads that track's audio once with yt-dlp (a few seconds; the player shows "loading…"), keeps it in `data/audio/`, and plays it in your browser from the same spot. After that, scrubbing and pitch are instant, and the next track is fetched in the background while the current one plays. The cache keeps itself under 2 GB by dropping the least recently played tracks (set `RECORDHOLE_AUDIO_MB` to change that). Apple previews pitch directly. (Fetching YouTube audio is against YouTube's terms; this is meant for personal use on your own server.)
- **Player**: seekable progress bar, play/pause, and "Track 2 of 4 · year · label". It auto-advances through a record's tracks, then on to the next record in Play all.
- **Sets** (the set editor):
  - **Deck strip**: *On the deck*, then *Into the next track*, then *Next*. The middle panel shows the transition: BPM change, the pitch needed, and Camelot key compatibility (same key, relative, ±1, or ⚠ clash). It says "Needs tempo and key" until you've entered them. ⏮ ▶ ⏭ step through the set.
  - **Timeline**: one block per record, sized by track length, with a progress bar while it plays. Click a block to jump there.
  - **Master tempo**: track 1 is played up or down from its own tempo to this, and every track after is pitched to it. The **Mix** column shows the pitch % for each track and turns red beyond ±8% (turntable range). Keys assume master tempo / key lock is on.
  - Pick the track per record. Click any BPM/Key cell (or any "◌ Not keyed" badge anywhere in the app) for the **BPM & KEY** dialog. It has a tempo box with ½× / 2×, the Camelot grid (hover a key for its name: 8A = A minor), and **⚡ Analyze the audio**.
  - **⚡ Analyze set** fills in every chosen track that isn't confirmed yet. Key cells go green or red against the previous track.
  - **Tags** per record (opener, peak, vocal…), drag to reorder, and ○/◉ to put a record on the deck.
  - **Play set** plays each record's chosen track in order, then moves on to the next record.
  - **≡ Add tracks** / **Tracks** library: search every track across your collection, wantlist or digital crate (by title, artist, BPM or key) and add the exact track.
  - Side panel: **Next** from your collection, **Tracklist** (○/◉ picks the track), and **To buy**. Export to CSV.
- **Settings** (⚙ in the header):
  - **Look**: five color profiles. Record Hole (default), LinnDrum (1982), MPC60 (1988, a light theme), SP-12 (1985), and Maestro Rhythm & Sound (1968). The choice is saved per device.
  - **Key notation**: Camelot (default, 8A), Musical (Am) or Open Key (1m). Keys are always stored as Camelot, so switching only changes how they're shown.
  - Use YouTube for analysis, auto-load ratings & prices, reset shown-before history, bring back hidden (✕) records.
  - Your profile: rename yourself, sync, replace your Discogs token, or remove yourself from this Record Hole.
- Your collection value (min / median / max) from Discogs, and **Past digs** to go back to.

## BPM & key analysis
Record Hole looks BPM and key up first, and works them out **on your own machine** when it has to (Essentia on the CPU, a few seconds per track; no GPU or AI service needed).
1. **ReccoBeats** has ready-made BPM and key. It only knows recordings by ID, so Deezer's free search finds that first. Artist, title and version all have to agree, and the track time on Discogs picks between the 7" and the 12". Only the artist and title are sent.
2. **Apple's 30-second preview**, used only when the artist and title clearly match.
3. **YouTube** is the last resort (on by default; there's a checkbox in the dialog). It uses the track's video linked on Discogs, or a YouTube search if there isn't one. This is where most vinyl-only records will come from. Grabbing YouTube audio is against YouTube's terms, and vinyl rips can run slightly off-speed, so results are clearly labeled with their source.

Analyzed values show with a **~** and "not confirmed yet" until a person checks them (✓ Looks right) or types over them. Analysis **never overwrites a value a person confirmed**. Half/double-time readings are flagged with a one-click fix.

**Scan my collection** (Settings) does this for every track that has no BPM yet, from ReccoBeats, then Apple previews. It matches more strictly than the dialog (artist, title *and* version have to agree), searches at the pace Apple allows, remembers what neither has, and picks up where it left off. The deck trainer confirms scanned BPMs when you play the record; Settings shows how close the scans were.

Values live in Record Hole's own database, **shared by everyone on this server**, never sent to Discogs (it has no BPM/key fields, and machine guesses would pollute it). Every change is logged with who made it and can be undone from the dialog's History.

The Docker image includes ffmpeg, Essentia, yt-dlp and Deno (the JavaScript runtime yt-dlp needs for YouTube). yt-dlp updates itself each time the container starts, because YouTube changes often. **The first build takes a few minutes** because of the audio libraries.

## Run it

### Docker (recommended on the Dell micro)
```bash
docker compose up -d --build
# open http://<box>:8077
```
Data lives in `./data/recordhole.db`. Back it up by copying that file.

### Without Docker
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8077
```

## Add people
Everyone gets their own token at **Discogs → Settings → Developers → Generate new token**. Open the app, press **＋**, and paste the token. The first sync reads each record's full details (that's where the credits come from) at about 1 per second, so 200 records take about 4 minutes. After that, syncs and digs are quick.

Release data is cached and **shared** between everyone on the server. If your crates overlap with a friend's, you save each other API calls.

## Share with friends
Put it behind **Tailscale**. Friends join your tailnet (or you share the machine with them) and open `http://<box-tailscale-name>:8077`. Don't port-forward it to the open internet: there's no login, and each person's Discogs token is stored on the box. Anyone who can reach the box can switch between users.

## Tuning
All the scoring lives in `app/engine.py` and is commented. Good knobs to try:
- `role_weight()`: how much a remixer counts vs a mastering engineer vs a session player.
- `_type_factor()`: label vs artist vs credit weighting, and how the adventure slider shifts it.
- The popularity term `1 / (1 + adv * 0.35 * log10(have + 1))`: raise 0.35 to push harder toward obscure records.

`RECORDHOLE_RATE` (default 55) is the per-token requests/minute cap. Discogs allows 60.

## Tests
```bash
pip install pytest && python -m pytest -q -s tests
```
These run against a fake Discogs (`tests/fake_discogs.py`), so they never touch the real API.

## Later
- Live: read BPM/key from decks over Pro DJ Link (beat-link / prolink-connect), which would also fill BPM/key in sets.
- "In key only" for Next, once records have keys.
- Feed Set Finds or rekordbox history in as seeds.
- Export sets to rbxport / rekordbox playlists.
