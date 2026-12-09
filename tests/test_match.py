import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.engine import match_videos

def V(*titles): return [{"uri": f"https://youtu.be/{i:011d}", "title": t} for i, t in enumerate(titles)]
def got(tracks, vids): return [t["video"] and int(t["video"][-11:]) for t in match_videos(tracks, vids)]

def test_shared_titles_by_mix_name():
    tr = [{"position": "A1", "title": "Stage One (Space Manoeuvre's Separation Mix)"},
          {"position": "A2", "title": "Stage One (Cass Is Broken Mix)"},
          {"position": "B1", "title": "Stage One (Space Manoeuvres' Total Separation Mix)"},
          {"position": "B2", "title": "Stage One (Shan Remix)"}]
    v = V("Space Manoeuvres - Stage One (Shan Remix)", "Space Manoeuvres - Stage One (Separation Mix)",
          "Space Manoeuvres – Stage One (Total Separation Mix) [Hooj Choons]", "Stage One (Cass Is Broken Mix) - Space Manoeuvres")
    assert got(tr, v) == [1, 3, 2, 0]

def test_missing_video_stays_empty():
    tr = [{"position": "1", "title": "High (Kyle Starkey Remix)"}, {"position": "2", "title": "High (Jag Limbo Remix)"},
          {"position": "3", "title": "High (Cloud 9 Mix - 2022 Revamp)"}, {"position": "4", "title": "High (Original Mix)"}]
    v = V("Hyper Go Go - High (Kyle Starkey Remix)", "Hyper Go Go - High (Original Mix)")
    assert got(tr, v) == [0, None, None, 1]

def test_simple_and_position_tags():
    tr = [{"position": "A", "title": "Ecstasy"}, {"position": "B", "title": "Don't Go Lose It Baby (12\" Club Mix)"}]
    v = V("Endgames - Ecstasy (1983)", "Hugh Masekela - Dont Go Lose It Baby (12'' Club Mix)")
    assert got(tr, v) == [0, 1]

def test_original_vs_remix_when_all_words_shared():
    tr = [{"position": "A", "title": "High"}, {"position": "B", "title": "High (Dub)"}]
    v = V("Hyper Go Go - High (Dub)", "Hyper Go Go - High")
    assert got(tr, v) == [1, 0]
