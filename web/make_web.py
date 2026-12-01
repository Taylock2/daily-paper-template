#!/usr/bin/env python3
"""Builds the web edition from the issues on the shelf.

    python3 web/make_web.py OUT_DIR

Writes OUT_DIR/index.html (paper.html with paper.css inlined) and OUT_DIR/papers.json
(every issue on the shelf: articles, briefs, the front-page data, and the reader's
reading-comfort defaults from config.toml). OUT_DIR holds full article text and calendar
entries, so keep it somewhere private.
"""
import html
import json
import os
import re
import sys
import zipfile

WEB = os.path.dirname(os.path.abspath(__file__))
HERE = os.path.dirname(WEB)
sys.path.insert(0, HERE)
from settings import CONFIG, path as config_path  # noqa: E402

SHELF = os.environ.get("PAPER_OUT") or config_path(CONFIG["paper"]["output_dir"])
ISSUE = re.compile(r"(\d{4}-\d{2}-\d{2})_(\d{6})_([a-z0-9]+)\.epub$")
LABELS = {"am": "Morning edition", "pm": "Evening edition"}


def text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def first(pattern, doc):
    m = re.search(pattern, doc, re.S)
    return m.group(1) if m else ""


def pool_links():
    """Title -> link from the editor's candidate pools, for issues built before briefs carried links."""
    links = {}
    for name in os.listdir(os.path.join(HERE, "editor")):
        if name.startswith("pool_") and name.endswith(".json"):
            try:
                with open(os.path.join(HERE, "editor", name), encoding="utf-8") as f:
                    pool = json.load(f)
            except (OSError, ValueError):
                continue
            for item in pool.get("pieces", []) + pool.get("briefs", []):
                if item.get("title") and item.get("link"):
                    links.setdefault(item["title"].strip(), item["link"])
    return links


def read_issue(path, feeds, home, links):
    date, time, ed = ISSUE.search(path).groups()
    z = zipfile.ZipFile(path)
    opf = z.read("OEBPS/content.opf").decode()
    hrefs = dict(re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf))
    spine = [hrefs[i] for i in re.findall(r'<itemref idref="([^"]+)"', opf)]
    spec = feeds.get("daily" if ed in LABELS else ed, {})
    issue = {"id": ed, "file": os.path.basename(path), "date": date, "time": time[:2] + ":" + time[2:4],
             "title": spec.get("title", ed.title()), "label": LABELS.get(ed, spec.get("label", "")),
             "note": text(first(r'<p class="hook">(.*?)</p>', z.read("OEBPS/contents.xhtml").decode())),
             "articles": [], "briefs": []}
    for href in spine:
        body = first(r"<body>(.*)</body>", z.read("OEBPS/" + href).decode())
        if re.match(r"a\d+\.xhtml$", href):
            meta = [p.strip() for p in text(first(r'<p class="meta">(.*?)</p>', body)).split("·")]
            mins = next((int(re.match(r"\d+", p).group()) for p in meta if re.match(r"\d+ min", p)), None)
            rest = re.sub(r'<h1>.*?</h1>|<p class="(meta|hook|src|kicker)">.*?</p>|<img[^>]*>|<hr[^>]*>|'
                          r'<span class="endmark">.*?</span>', "", body, flags=re.S)
            issue["articles"].append({
                "title": text(first(r"<h1>(.*?)</h1>", body)), "source": meta[0],
                "author": meta[1] if len(meta) > 2 else "", "minutes": mins,
                "hook": text(first(r'<p class="hook">(.*?)</p>', body)),
                "link": text(first(r'<p class="src">(.*?)</p>', body)), "body": rest.strip()})
        elif href == "brief.xhtml":
            for attrs, title, para in re.findall(r"<h3([^>]*)>(.*?)</h3>\s*<p>(.*?)</p>", body, re.S):
                link = html.unescape(first(r'data-src="([^"]*)"', attrs)) or links.get(text(title), "")
                issue["briefs"].append({"title": text(title), "link": link,
                                        "text": text(re.sub(r'<span class="meta">.*?</span>', "", para)),
                                        "source": text(first(r'<span class="meta">\((.*?)\)</span>', para))})
    if ed in LABELS:
        issue["home"] = {k: home.get(k) for k in ("weather", "events_title", "events", "coming_up")}
    return issue


def main(out):
    with open(os.path.join(HERE, "feeds.json"), encoding="utf-8") as f:
        feeds = json.load(f)
    try:
        with open(os.path.join(HERE, "home.json"), encoding="utf-8") as f:
            home = json.load(f)
    except (OSError, ValueError):
        home = {}
    try:
        with open(os.path.join(SHELF, "index.txt"), encoding="utf-8") as f:
            order = [line.strip() for line in f if ISSUE.search(line.strip())]
    except OSError:
        order = []  # a brand-new paper: the page says the first edition is on its way
    try:
        with open(os.path.join(HERE, "editor", "classifieds.json"), encoding="utf-8") as f:
            classifieds = json.load(f).get("items", [])
    except (OSError, ValueError):
        classifieds = []
    data = {"stand_title": CONFIG["paper"]["stand_title"],
            "comfort": CONFIG["reading_comfort"],
            "issues": [read_issue(os.path.join(SHELF, name), feeds, home, pool_links()) for name in order]}
    for issue in data["issues"]:
        if issue["id"] in LABELS and classifieds:
            issue["classifieds"] = classifieds   # offers from the reader's promotions inbox, daily paper only
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "papers.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    with open(os.path.join(WEB, "paper.html"), encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(WEB, "paper.css"), encoding="utf-8") as f:
        page = page.replace("/*PAPER_CSS*/", f.read())
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    for i in data["issues"]:
        print("%-10s %d articles, %d briefs (%d linked)" % (i["id"], len(i["articles"]), len(i["briefs"]),
                                                        sum(1 for b in i["briefs"] if b["link"])))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
