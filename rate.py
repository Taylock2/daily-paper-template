#!/usr/bin/env python3
"""Rating sheets: candidate front pages the reader marks "would read" / "wouldn't read".

    python3 rate.py make am [--fronts 3]                  # fetch candidates, draw numbered front pages
    python3 rate.py record am --would 1,4 --wouldnt 2,3 [--maybe 5]  # save the verdicts for that sheet

make: fetches a wide pool for the edition (not yet printed pieces only, and without touching the
editor's pool or picks), deals the pieces across a few front pages in the paper's own design with
every headline numbered, and saves them as editor/rating/<date>_<edition>_<n>.png with a key
(editor/rating/<date>_<edition>.json).
record: appends one line per verdict to editor/ratings.jsonl, which the editor reads as taste.
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402

RATING = os.path.join(build.EDITOR, "rating")
RATINGS = os.path.join(build.EDITOR, "ratings.jsonl")


def deal(pieces, fronts, per):
    """Round-robin by source, so every sheet mixes sources instead of one sheet per feed."""
    by_src = {}
    for p in pieces:
        by_src.setdefault(p["source"], []).append(p)
    order = []
    while any(by_src.values()):
        for src in list(by_src):
            if by_src[src]:
                order.append(by_src[src].pop(0))
    order = order[:fronts * per]
    return [order[i:i + per] for i in range(0, len(order), per)]


def make(edition, fronts):
    editions = build.load_json("feeds.json", {})
    spec = build.edition_spec(edition, editions)
    if spec is None:
        raise SystemExit("Unknown edition %r" % edition)
    if edition in ("am", "pm"):
        masthead, label = build.CONFIG["paper"]["title"], "Rating sheet"
    else:
        masthead, label = spec.get("title", edition.title()), "Rating sheet"
    seen = build.load_json("seen.json", {})
    found = build.gather(spec.get("sources", []), edition, dict(seen), wide=True)
    pieces = [p for p in found if not p.get("brief")]
    if not pieces:
        raise SystemExit("No candidates found")
    today = datetime.date.today()
    date_label = "%s %d %s" % (today.strftime("%A"), today.day, today.strftime("%B %Y"))
    os.makedirs(RATING, exist_ok=True)
    key, n = [], 0
    sheets = deal(pieces, fronts, build.FRONT_PIECES)
    for s, sheet in enumerate(sheets, 1):
        shown = []
        for p in sheet:
            n += 1
            key.append({"n": n, "title": p["title"], "source": p["source"], "link": p["link"],
                        "minutes": p["minutes"], "hook": p["hook"]})
            shown.append(dict(p, number=n))
        home = {"date_label": date_label,
                "editor_note": "Sheet %d of %d. Which of these would you read?" % (s, len(sheets))}
        png = build.front_page(home, build.no_emoji(shown), [], label, masthead)
        path = os.path.join(RATING, "%s_%s_%d.png" % (today.isoformat(), edition, s))
        with open(path, "wb") as f:
            f.write(png)
        print(path)
    with open(os.path.join(RATING, "%s_%s.json" % (today.isoformat(), edition)), "w", encoding="utf-8") as f:
        json.dump({"date": today.isoformat(), "edition": edition, "items": key}, f, ensure_ascii=False, indent=1)
    for k in key:
        print("%2d. [%s] %s" % (k["n"], k["source"], k["title"]))


def nums(text):
    return {int(x) for x in (text or "").replace(" ", "").split(",") if x}


def record(edition, would, wouldnt, maybe=None):
    sheets = sorted(f for f in os.listdir(RATING) if f.endswith("_%s.json" % edition))
    if not sheets:
        raise SystemExit("No rating sheet for %s" % edition)
    with open(os.path.join(RATING, sheets[-1]), encoding="utf-8") as f:
        sheet = json.load(f)
    yes, no, mid = nums(would), nums(wouldnt), nums(maybe)
    rows = []
    for item in sheet["items"]:
        v = "would" if item["n"] in yes else "wouldn't" if item["n"] in no else "maybe" if item["n"] in mid else None
        if v:
            rows.append({"date": sheet["date"], "edition": edition, "verdict": v, "title": item["title"],
                         "source": item["source"], "link": item["link"]})
    with open(RATINGS, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("Recorded %d verdicts from %s" % (len(rows), sheets[-1]))


def summary(n=60):
    """Plain text for the editor's prompt: the reader's most recent verdicts."""
    try:
        with open(RATINGS, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()][-n:]
    except (OSError, ValueError):
        return "(none yet)"
    would = ["  + %s [%s]" % (r["title"], r["source"]) for r in rows if r["verdict"] == "would"]
    maybe = ["  ? %s [%s]" % (r["title"], r["source"]) for r in rows if r["verdict"] == "maybe"]
    wouldnt = ["  - %s [%s]" % (r["title"], r["source"]) for r in rows if r["verdict"] == "wouldn't"]
    return "\n".join(["Would read:"] + (would or ["  (none)"]) + ["Maybe:"] + (maybe or ["  (none)"])
                     + ["Wouldn't read:"] + (wouldnt or ["  (none)"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["make", "record", "show"])
    ap.add_argument("edition", nargs="?", default="am")
    ap.add_argument("--fronts", type=int, default=3)
    ap.add_argument("--would")
    ap.add_argument("--wouldnt")
    ap.add_argument("--maybe")
    a = ap.parse_args()
    if a.action == "make":
        make(a.edition, a.fronts)
    elif a.action == "record":
        record(a.edition, a.would, a.wouldnt, a.maybe)
    else:
        print(summary())
