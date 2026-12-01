#!/usr/bin/env python3
"""What the reader actually read: KOReader's page statistics, turned into time per article.

    python3 reading.py           # harvest from the Kindle (if it is awake) and update editor/reading.json
    python3 reading.py --show    # print the summary the editor sees

KOReader logs every page turn (page, start time, seconds) in koreader/settings/statistics.sqlite3,
keyed by a fingerprint of the book file, and keeps it after the book is deleted. This copies that
database over SSH (the Kindle is only reachable while it is awake), matches each book to an issue
by the same fingerprint, and splits its pages between the issue's articles by text length.
Article page ranges are estimates (the stats know pages, not articles).

Each issue's article map is cached in editor/issues/<fingerprint>.json the first time it is seen,
so issues still count after they leave the shelf.
"""
import datetime
import glob
import hashlib
import html
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
EDITOR = os.path.join(HERE, "editor")
ISSUES = os.path.join(EDITOR, "issues")
READING = os.path.join(EDITOR, "reading.json")
sys.path.insert(0, HERE)
from settings import CONFIG, path as config_path  # noqa: E402  (config.toml)

R = CONFIG["reading"]
SHELF = os.environ.get("PAPER_OUT") or config_path(CONFIG["paper"]["output_dir"])
KINDLE = os.environ.get("KINDLE_SSH", R["kindle_ssh"])
STATS = R["stats_path"]
KEEP_DAYS = int(R["keep_days"])
ISSUE_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{6})_([a-z0-9]+)\.epub$")


def log(*a):
    print(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "[reading]", *a, flush=True)


def partial_md5(path):
    """KOReader's book fingerprint (util.partialMD5): 1 KB samples at 0, 1K, 4K, 16K ... 1G."""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for i in range(-1, 11):
            f.seek(0 if i == -1 else 1024 << (2 * i))
            b = f.read(1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def text_of(fragment):
    return html.unescape(re.sub(r"<[^>]+>", " ", fragment))


def issue_map(path):
    """The issue's reading order: one entry per spine document, weighted by its text length."""
    m = ISSUE_NAME.match(os.path.basename(path))
    z = zipfile.ZipFile(path)
    opf = z.read("OEBPS/content.opf").decode("utf-8")
    hrefs = dict(re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf))
    parts = []
    for idref in re.findall(r'<itemref idref="([^"]+)"', opf):
        href = hrefs[idref]
        doc = z.read("OEBPS/" + href).decode("utf-8")
        weight = len(" ".join(text_of(doc).split()))
        if "<img" in doc:
            weight += 1500  # the front page image fills a page or two
        part = {"kind": "other", "weight": weight}
        if re.match(r"a\d+\.xhtml$", href):
            title = re.search(r"<h1>(.*?)</h1>", doc, re.S)
            meta = re.search(r'<p class="meta">(.*?)</p>', doc, re.S)
            link = re.search(r'<p class="src">(.*?)</p>', doc, re.S)
            part.update(kind="article", title=text_of(title.group(1)).strip() if title else href,
                        source=text_of(meta.group(1)).split(" · ")[0].strip() if meta else "",
                        link=html.unescape(link.group(1)).strip() if link else "")
        elif href == "brief.xhtml":
            part.update(kind="brief", title="In brief")
        elif href == "cover.xhtml":
            part.update(kind="front", title="Front page")
        elif href == "contents.xhtml":
            part.update(kind="contents", title="In this issue")
        parts.append(part)
    return {"file": os.path.basename(path), "date": m.group(1) if m else "",
            "edition": m.group(3) if m else "", "parts": parts}


def cache_shelf():
    """Fingerprint and map every issue on the shelf that is not cached yet."""
    os.makedirs(ISSUES, exist_ok=True)
    for path in glob.glob(os.path.join(SHELF, "*.epub")):
        if not ISSUE_NAME.match(os.path.basename(path)):
            continue
        try:
            md5 = partial_md5(path)
            dest = os.path.join(ISSUES, md5 + ".json")
            if not os.path.exists(dest):
                with open(dest, "w", encoding="utf-8") as f:
                    json.dump(issue_map(path), f, ensure_ascii=False)
                log("mapped", os.path.basename(path))
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            log("could not map", path, e)


def fetch_stats(dest):
    """Copies the stats database from the Kindle. False if the Kindle is asleep or away."""
    # No scp/sftp on KOReader's dropbear: cat it, and check the SQLite header to be sure it is whole.
    try:
        r = subprocess.run(["ssh", "-o", "ConnectTimeout=8", "-o", "BatchMode=yes", KINDLE, "cat " + STATS],
                           capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False
    if r.returncode != 0 or not r.stdout.startswith(b"SQLite format 3"):
        return False
    with open(dest, "wb") as f:
        f.write(r.stdout)
    return True


def read_issue(con, book_id, total_fallback, imap):
    rows = con.execute("SELECT page, SUM(duration), MAX(total_pages), MIN(start_time), MAX(start_time + duration)"
                       " FROM page_stat_data WHERE id_book = ? GROUP BY page", (book_id,)).fetchall()
    if not rows:
        return None
    pages = max(r[2] for r in rows) or total_fallback or 1
    total_w = sum(p["weight"] for p in imap["parts"]) or 1
    spans, acc = [], 0
    for p in imap["parts"]:
        start = acc / total_w * pages
        acc += p["weight"]
        spans.append((p, start, acc / total_w * pages))
    out = [dict(p, seconds=0, pages_seen=0, pages=max(1, round(end - start))) for p, start, end in spans]
    for page, secs, _, _, _ in rows:
        for n, (_, start, end) in enumerate(spans):
            if start < page <= end + 0.5 or n == len(spans) - 1:
                out[n]["seconds"] += secs
                out[n]["pages_seen"] += 1
                break
    for o in out:
        o.pop("weight", None)
        o["pages_seen"] = min(o["pages_seen"], o["pages"])
    return {"first_read": min(r[3] for r in rows), "last_read": max(r[4] for r in rows),
            "seconds": sum(r[1] for r in rows), "parts": out}


def stats_from_file(dest):
    """The cloud version: the Kindle uploads its stats database; read that copy instead of SSH."""
    src = config_path(os.environ.get("STATS_FILE") or R["stats_file"])
    try:
        with open(src, "rb") as f:
            data = f.read()
    except OSError:
        return False
    if not data.startswith(b"SQLite format 3"):
        return False
    with open(dest, "wb") as f:
        f.write(data)
    return True


def harvest():
    use_file = bool(os.environ.get("STATS_FILE") or R.get("stats_file"))
    if not KINDLE and not use_file:
        log("reading stats are off (config.toml [reading] kindle_ssh / stats_file)")
        return False
    cache_shelf()
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "statistics.sqlite3")
        if not (stats_from_file(db) if use_file else fetch_stats(db)):
            log("no reading stats to read (Kindle asleep, or no uploaded copy)")
            return False
        con = sqlite3.connect(db)
        try:
            books = con.execute("SELECT id, md5, pages FROM book").fetchall()
            data = {}
            for book_id, md5, pages in books:
                path = os.path.join(ISSUES, "%s.json" % md5)
                if not md5 or not os.path.exists(path):
                    continue  # not one of our issues (or never seen on the shelf)
                with open(path, encoding="utf-8") as f:
                    imap = json.load(f)
                got = read_issue(con, book_id, pages, imap)
                if got:
                    data[md5] = dict(file=imap["file"], date=imap["date"], edition=imap["edition"], **got)
        finally:
            con.close()
    cutoff = (datetime.date.today() - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    data = {k: v for k, v in data.items() if v["date"] >= cutoff}
    tmp = READING + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, READING)
    log("reading log updated: %d issues" % len(data))
    return True


def verdict(part):
    s, frac = part["seconds"], part["pages_seen"] / max(part["pages"], 1)
    if s >= 90 and frac >= 0.5:
        return "read %d min" % round(s / 60)
    if s >= 45:
        return "read part (%d min, %d of %d pages)" % (round(s / 60) or 1, part["pages_seen"], part["pages"])
    if s > 0:
        return "glanced (%ds)" % s
    return "skipped"


def summary(days=None):
    """Plain text for the editor's prompt: what was read and skipped in recent issues."""
    try:
        with open(READING, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return "(no reading data yet)"
    days = int(days or R["summary_days"])
    cutoff = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    lines = []
    for issue in sorted(data.values(), key=lambda i: i["first_read"]):
        if issue["date"] < cutoff or issue["seconds"] < 60:
            continue  # barely opened: says nothing about the articles
        lines.append("%s %s (%d min in total):" % (issue["date"], issue["edition"], round(issue["seconds"] / 60)))
        for p in issue["parts"]:
            if p["kind"] == "article":
                lines.append("  - %s [%s]: %s" % (p["title"], p["source"], verdict(p)))
            elif p["kind"] == "brief":
                lines.append("  - In brief headlines: %s" % verdict(p))
    return "\n".join(lines) or "(no reading data yet)"


if __name__ == "__main__":
    if "--show" in sys.argv:
        print(summary(os.environ.get("DAYS")))
    else:
        harvest()
