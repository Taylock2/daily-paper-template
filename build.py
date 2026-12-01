#!/usr/bin/env python3
"""The paper's builder: gathers the sources, applies the editor's picks and prints each issue as an EPUB.
(It began life inside Home Assistant, which can still call it with front-page data as its second argument.)

    python3 /config/kindle_paper/build.py am|pm

Reads   home.json   front-page data written by the HA automation (weather, calendar...)
        feeds.json  sources, with how many pieces each gives per edition
        seen.json   links already used, so nothing repeats
Writes  /config/www/kindle/<date>-<edition>.epub and latest.txt
        (served at http://<ha>:8123/local/kindle/, which the Kindle plugin polls)

Standard library only, plus Pillow for the front-page image.
"""
import concurrent.futures as cf
import datetime
import html
import io
import json
import os
import random
import re
import sys
import urllib.parse
import urllib.request
import uuid
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from settings import CONFIG, path as config_path  # noqa: E402  (config.toml)

OUT = os.environ.get("PAPER_OUT") or config_path(CONFIG["paper"]["output_dir"])
UA = "kindle-paper/1.0 (personal RSS digest)"
DAILY_KEEP = int(CONFIG["paper"]["daily_keep"])  # 1: the evening edition replaces the morning one
SEEN_DAYS = int(CONFIG["paper"]["seen_days"])
W, H = 1072, 1448  # Paperwhite 3 screen

# Hacker News slot: skip security/legal/politics drama, keep projects, deep dives (AI welcome).
HN_BLOCK = re.compile(
    r"\b(security|breach\w*|hack(ed|ers?)|"
    r"vulnerabilit\w*|cve|exploit\w*|ransomware|malware|leak(ed|s)?|lawsuit|sues?|sued|"
    r"alleges?|banned|layoffs?|trump|musk|elon)\b", re.I)
BOILER = re.compile(
    r"(subscribe|newsletter|sign up|cookie|all rights reserved|©|advertisement|"
    r"share this|follow us|support our|donate|read more:|related:)", re.I)


def log(*a):
    print(datetime.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(4_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
        return data, charset, r.geturl()


EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]")


def no_emoji(v):
    """The front-page fonts have no emoji (countdown titles often start with one)."""
    if isinstance(v, str):
        return EMOJI.sub("", v).strip()
    if isinstance(v, list):
        return [no_emoji(x) for x in v]
    if isinstance(v, dict):
        return {k: no_emoji(x) for k, x in v.items()}
    return v


def load_json(name, default):
    try:
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------- HTML -> clean blocks

class Extractor(HTMLParser):
    """Turns messy HTML into a list of (tag, inline_xhtml, plain_text, article_id) blocks."""
    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form",
                 "figure", "figcaption", "button", "iframe", "select", "template", "video", "audio"}
    SKIP_CLASS = re.compile(r"caption|newsletter|promo|related|share|social|byline|footer|subscribe|"
                            r"comment|sidebar|advert|cookie|signup|recirc", re.I)
    BLOCKS = {"p": "p", "h2": "h3", "h3": "h3", "h4": "h3", "li": "li", "pre": "pre"}
    INLINE = {"em": "em", "i": "em", "strong": "strong", "b": "strong", "code": "code"}

    def __init__(self, lenient=False):
        super().__init__(convert_charrefs=True)
        if lenient:  # only drop code; for pages whose layout tags confuse the strict pass
            self.SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "figcaption"}
            self.SKIP_CLASS = re.compile(r"caption|newsletter|cookie", re.I)
        self.blocks = []
        self.title = ""
        self._in_title = False
        self._skip = None       # [tag, depth] while inside something we drop
        self._articles = []     # stack of open <article> ids
        self._next_article = 0
        self._cur = None        # [tag, parts, text_parts, article]
        self._inline = []

    def handle_starttag(self, tag, attrs):
        if self._skip:
            if tag == self._skip[0]:
                self._skip[1] += 1
            return
        cls = " ".join(v or "" for k, v in attrs if k in ("class", "id"))
        if tag in self.SKIP_TAGS or (tag in ("div", "section", "p", "ul") and self.SKIP_CLASS.search(cls)):
            self._flush()
            self._skip = [tag, 1]
            return
        if tag == "title":
            self._in_title = True
        elif tag == "article":
            self._articles.append(self._next_article)
            self._next_article += 1
        elif tag in self.BLOCKS:
            self._flush()
            self._cur = [self.BLOCKS[tag], [], [], self._articles[-1] if self._articles else -1]
            self._inline = []
        elif tag == "br" and self._cur:
            self._cur[1].append("<br/>")
            self._cur[2].append(" ")
        elif tag in self.INLINE and self._cur:
            t = self.INLINE[tag]
            self._cur[1].append("<%s>" % t)
            self._inline.append(t)

    def handle_endtag(self, tag):
        if self._skip:
            if tag == self._skip[0]:
                self._skip[1] -= 1
                if self._skip[1] == 0:
                    self._skip = None
            return
        if tag == "title":
            self._in_title = False
        elif tag == "article" and self._articles:
            self._flush()
            self._articles.pop()
        elif tag in self.BLOCKS and self._cur:
            self._flush()
        elif tag in self.INLINE and self._cur and self._inline and self._inline[-1] == self.INLINE[tag]:
            self._cur[1].append("</%s>" % self._inline.pop())

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._skip or not self._cur:
            return
        self._cur[1].append(html.escape(data, quote=False))
        self._cur[2].append(data)

    def _flush(self):
        if not self._cur:
            return
        tag, parts, text, art = self._cur
        while self._inline:
            parts.append("</%s>" % self._inline.pop())
        plain = re.sub(r"\s+", " ", "".join(text)).strip()
        if plain:
            inner = re.sub(r"\s+", " ", "".join(parts)).strip()
            self.blocks.append((tag, inner, plain, art))
        self._cur = None

    def close(self):
        super().close()
        self._flush()


def extract(html_text, whole=False, lenient=False):
    """Returns (title, blocks) where blocks are (tag, inline_xhtml, plain)."""
    p = Extractor(lenient)
    try:
        p.feed(html_text)
        p.close()
    except Exception as e:  # malformed HTML: keep what we got
        log("  parse problem:", e)
    blocks = p.blocks
    if not whole:
        # Prefer the <article> with the most text, if one holds the real body.
        by_art = {}
        for b in blocks:
            if b[3] >= 0:
                by_art[b[3]] = by_art.get(b[3], 0) + len(b[2])
        if by_art:
            best, size = max(by_art.items(), key=lambda kv: kv[1])
            if size >= 1500:
                blocks = [b for b in blocks if b[3] == best]
    out, seen = [], set()
    for tag, inner, plain, _ in blocks:
        if plain in seen:
            continue
        if tag in ("p", "li") and (len(plain) < 25 or (len(plain) < 200 and BOILER.search(plain))):
            continue
        seen.add(plain)
        out.append((tag, inner, plain))
    return re.sub(r"\s+", " ", p.title).strip(), out


def plain_text(fragment):
    return " ".join(b[2] for b in extract(fragment or "", whole=True)[1]) or \
        re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def hook_from(text, limit=170):
    text = re.sub(r"The post .{0,300}? appeared first on [^.]*\.?", " ", text or "")
    text = re.sub(r"(Article|Comments) URL:\s*\S+|Points: \d+|# Comments: \d+|https?://\S+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    m = re.match(r"(.{40,}?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------- sources

ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
DC = "{http://purl.org/dc/elements/1.1/}creator"


def parse_feed(data):
    root = ET.fromstring(data)
    items = []
    for it in root.iter("item"):
        items.append({
            "title": plain_text(it.findtext("title") or ""),
            "link": (it.findtext("link") or "").strip(),
            "summary": it.findtext("description") or "",
            "content": it.findtext(CONTENT) or "",
            "author": (it.findtext(DC) or "").strip(),
        })
    for it in root.iter(ATOM + "entry"):
        link = ""
        for l in it.findall(ATOM + "link"):
            if l.get("rel", "alternate") == "alternate":
                link = l.get("href", "")
                break
        items.append({
            "title": plain_text(it.findtext(ATOM + "title") or ""),
            "link": link.strip(),
            "summary": it.findtext(ATOM + "summary") or "",
            "content": it.findtext(ATOM + "content") or "",
            "author": (it.findtext(ATOM + "author/" + ATOM + "name") or "").strip(),
        })
    return items


def read_page(url):
    data, charset, final = fetch(url)
    page = data.decode(charset, errors="replace")
    title, blocks = extract(page)
    if sum(len(b[2]) for b in blocks) < 1000:
        t2, b2 = extract(page, lenient=True)
        if sum(len(b[2]) for b in b2) > sum(len(b[2]) for b in blocks):
            title, blocks = t2 or title, b2
    return title, blocks


def tidy(blocks, title, hook):
    """Drops the repeated standfirst and the 'related articles' tail most sites append."""
    key = hook.rstrip("…").strip()[:80]
    blocks = [b for b in blocks if b[2] != title and not (key and b[2].startswith(key))
              and not b[2].startswith(("Tags:", "Filed under", "Read more"))]
    # Trailing run of short blocks that contains a heading = a "more from us" box.
    start = len(blocks)
    while start > 3 and len(blocks[start - 1][2]) < 180:
        start -= 1
    heads = [i for i in range(start, len(blocks)) if blocks[i][0] == "h3"]
    return blocks[:heads[0]] if heads else blocks


def make_piece(src, item, blocks):
    hook = hook_from(plain_text(item.get("summary", ""))) or hook_from(" ".join(b[2] for b in blocks[:3]))
    blocks = tidy(blocks, item["title"], hook)
    text = " ".join(b[2] for b in blocks)
    words = len(text.split())
    return {
        "source": src["name"],
        "title": item["title"] or "Untitled",
        "author": item.get("author", ""),
        "link": item["link"],
        "hook": hook,
        "blocks": blocks,
        "minutes": max(1, round(words / 230)),
    }


def pick_rss(src, want, seen):
    data, _, _ = fetch(src["url"])
    items = parse_feed(data)
    skip = re.compile(src["skip_url"]) if src.get("skip_url") else None
    skip_title = re.compile(src["skip_title"], re.I) if src.get("skip_title") else None
    picked = []
    for item in items[: want * 6 + 6]:
        if len(picked) >= want:
            break
        link = item["link"]
        if not link or link in seen or (skip and skip.search(link)) or \
                (skip_title and skip_title.search(item["title"])):
            continue
        if src.get("filter") == "hn" and HN_BLOCK.search(item["title"]):
            log("  skip (filter):", item["title"])
            continue
        blocks = []
        if src.get("text") == "follow":
            # Link blogs: the post is a one-line pointer, so read what it points at.
            body = item["content"] or item["summary"]
            host = urllib.parse.urlparse(link).netloc
            targets = [u for u in re.findall(r'href="(https?://[^"]+)"', body)
                       if urllib.parse.urlparse(u).netloc not in (host, "") and
                       not re.search(r"youtube|youtu\.be|vimeo|instagram|tiktok|bsky|twitter|x\.com|"
                                     r"amazon\.|bookshop\.org|\.(jpg|png|gif|mp4)$", u)]
            for target in targets[:2]:
                if target in seen:
                    continue
                try:
                    blocks = read_page(target)[1]
                except Exception as e:
                    log("  page failed:", target, e)
                    continue
                if sum(len(b[2]) for b in blocks) >= src.get("min_chars", 800):
                    item = dict(item, summary=body, author=urllib.parse.urlparse(target).netloc
                                .replace("www.", "") + " via " + src["name"])
                    break
                blocks = []
            if not blocks:  # nothing readable to follow: use the post itself if it's substantial
                own = extract(body, whole=True)[1]
                if sum(len(b[2]) for b in own) >= 800:
                    blocks = own
        elif src.get("text") == "feed":
            blocks = extract(item["content"] or item["summary"], whole=True)[1]
        else:
            try:
                blocks = read_page(link)[1]
            except Exception as e:
                log("  page failed:", link, e)
            if sum(len(b[2]) for b in blocks) < src.get("min_chars", 800):
                blocks = extract(item["content"] or item["summary"], whole=True)[1] or blocks
        if sum(len(b[2]) for b in blocks) < src.get("min_chars", 800):
            log("  skip (too short):", item["title"])
            continue
        picked.append(make_piece(src, item, blocks))
    return picked


def looks_like_listing(blocks):
    """An index page, not an article: many short paragraphs that mostly open the same way
    ("Allen Wyma talks with...", "Jon and Ben discuss..."), like a podcast's episode list."""
    paras = [b[2] for b in blocks if b[0] in ("p", "li")]
    if len(paras) < 8:
        return False
    openings = {}
    for t in paras:
        key = " ".join(t.split()[:2]).lower()
        openings[key] = openings.get(key, 0) + 1
    repeated = sum(n for n in openings.values() if n >= 3)
    short = sum(1 for t in paras if len(t) < 320)
    return repeated / len(paras) >= 0.3 and short / len(paras) >= 0.7


def pick_marginalia(src, want, seen):
    data, charset, _ = fetch(src["url"])
    page = data.decode(charset, errors="replace")
    # The random results are the big tiles; footer links (licences etc.) are not.
    links = re.findall(r'<a href="(https?://[^"]+)" class="focus:', page) or \
        re.findall(r'href="(https?://[^"]+)"', page)
    links = [l for l in dict.fromkeys(links) if "marginalia" not in urllib.parse.urlparse(l).netloc]
    random.shuffle(links)
    picked = []
    for link in links[:12]:
        if len(picked) >= want:
            break
        if link in seen:
            continue
        try:
            title, blocks = read_page(link)
        except Exception as e:
            log("  page failed:", link, e)
            continue
        if sum(len(b[2]) for b in blocks) < src.get("min_chars", 800):
            continue
        if looks_like_listing(blocks):
            log("  skip (a listing, not an article):", link)
            continue
        host = urllib.parse.urlparse(link).netloc
        if len(title) < 4 or re.match(r"^\S+\.(html?|php)$", title, re.I) or title.lower() in ("home", "index"):
            title = host
        picked.append(make_piece(src, {"title": title, "link": link, "author": host}, blocks))
    return picked


def pick_brief(src, want, seen):
    """Headlines only, for 'is there anything I should know'. No full articles."""
    data, _, _ = fetch(src["url"])
    out = []
    for item in parse_feed(data):
        if len(out) >= want:
            break
        if not item["link"] or item["link"] in seen:
            continue
        title = re.sub(r"^(Live|LIVE|Live updates):\s*", "", item["title"])
        out.append({"brief": True, "source": src["name"], "title": title, "link": item["link"],
                    "hook": hook_from(plain_text(item["summary"]), 240)})
    return out


def gather(sources, edition, seen, wide=False):
    """wide=True: a bigger candidate pool for the editor, including sources this edition normally skips."""
    jobs = {}
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        for i, src in enumerate(sources):
            count = src.get("count", 0)
            want = count.get(edition, 0) if isinstance(count, dict) else int(count)
            if wide:
                most = max(count.values()) if isinstance(count, dict) else int(count)
                if most <= 0:
                    continue
                want = 20 if src.get("kind") == "brief" else 3 if src.get("kind") == "marginalia" else 5
            if want <= 0:
                continue
            fn = {"marginalia": pick_marginalia, "brief": pick_brief}.get(src.get("kind"), pick_rss)
            jobs[pool.submit(fn, src, want, seen)] = (i, src["name"])
        results = {}
        for fut in cf.as_completed(jobs):
            i, name = jobs[fut]
            try:
                results[i] = fut.result()
                log(name, "->", [p["title"] for p in results[i]])
            except Exception as e:
                log(name, "FAILED:", e)
    return [p for i in sorted(results) for p in results[i]]


# ---------------------------------------------------------------- editor (Claude) hand-off
#
# editor.py (on the laptop) calls make_pool() to fetch a wide pool of candidates into editor/pool_<ed>.json,
# asks Claude to choose, and writes editor/picks_<ed>.json. The normal build uses those picks when they
# are fresh and sound; otherwise it falls back to the rule-based picks below, so a paper always arrives.

EDITOR = os.path.join(HERE, "editor")
PICKS_MAX_AGE = datetime.timedelta(hours=float(CONFIG["editor"]["picks_max_age_hours"]))


def edition_spec(edition, editions):
    if edition in ("am", "pm"):
        return editions.get("daily", {})
    return editions.get(edition)


def make_pool(edition, also_seen=()):
    """also_seen: links other editions have already picked today, so two papers never share a piece."""
    editions = load_json("feeds.json", {})
    spec = edition_spec(edition, editions)
    if spec is None:
        raise SystemExit("Unknown edition %r" % edition)
    seen = load_json("seen.json", {})
    seen.update({link: "picked" for link in also_seen})
    found = gather(spec.get("sources", []), edition, seen, wide=True)
    pieces = [dict(p, id="p%d" % n) for n, p in enumerate((p for p in found if not p.get("brief")), 1)]
    briefs = [dict(p, id="b%d" % n) for n, p in enumerate((p for p in found if p.get("brief")), 1)]
    pool = {"id": uuid.uuid4().hex, "edition": edition,
            "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "pieces": pieces, "briefs": briefs}
    os.makedirs(EDITOR, exist_ok=True)
    write_atomic(os.path.join(EDITOR, "pool_%s.json" % edition), json.dumps(pool, ensure_ascii=False))
    return pool


def editor_picks(edition, seen):
    """(pieces, briefs, note) from a fresh editor file, or None to use the rules."""
    picks = load_json(os.path.join(EDITOR, "picks_%s.json" % edition), None)
    pool = load_json(os.path.join(EDITOR, "pool_%s.json" % edition), None)
    if not picks or not pool:
        log("Editor: no picks for %s, using the rules" % edition)
        return None
    try:
        age = datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(picks["created"])
    except (KeyError, ValueError):
        age = PICKS_MAX_AGE * 2
    if age > PICKS_MAX_AGE or picks.get("pool") != pool.get("id"):
        log("Editor: picks are stale or for another pool, using the rules")
        return None
    by_id = {x["id"]: x for x in pool["pieces"] + pool["briefs"]}

    def chosen(key, want_brief):
        out = []
        for pk in picks.get(key, []):
            x = by_id.get(pk.get("id"))
            if not x or (not want_brief and x.get("brief")) or x["link"] in seen or x in out:
                continue
            x = dict(x, brief=True) if want_brief else dict(x)  # a news piece can be recapped as a brief
            if (pk.get("hook") or "").strip():
                x["hook"] = pk["hook"].strip()
            if (pk.get("title") or "").strip() and not pk["title"].startswith("("):
                x["title"] = pk["title"].strip()
            out.append(x)
        return out

    pieces = chosen("pieces", False)
    used = {p["link"] for p in pieces}
    briefs = [b for b in chosen("brief", True) if b["link"] not in used]
    if len(pieces) < 3:
        log("Editor: only %d usable picks, using the rules" % len(pieces))
        return None
    log("Editor: using %d picks and %d briefs" % (len(pieces), len(briefs)))
    return pieces, briefs, (picks.get("note") or "").strip()


# ---------------------------------------------------------------- front page image

# Front page: smallest text ~22px (about the size of the weather summary), and only the top few of each list.
_F = CONFIG["front_page"]
FRONT_PIECES, FRONT_EVENTS, FRONT_BRIEFS, FRONT_COMING = (int(_F[k]) for k in ("pieces", "events", "briefs", "coming_up"))


def front_page(home, pieces, briefs, edition_label, masthead):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        log("Pillow missing: issue will have no front-page image")
        return None

    def font(name, size):
        return ImageFont.truetype(os.path.join(HERE, "fonts", name), size)

    # The web edition's faces: Caslon text, Old Standard headlines, Franklin labels, a blackletter nameplate.
    SERIF, SERIF_B, SANS, SANS_B = ("LibreCaslonText-Regular.ttf", "OldStandardTT-Bold.ttf",
                                    "LibreFranklin-Medium.ttf", "LibreFranklin-Bold.ttf")
    NAMEPLATE = "GrenzeGotisch-Bold.ttf"
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    M = 52

    def wrap(text, f, width, max_lines=99):
        words, lines, line = (text or "").split(), [], ""
        for w in words:
            while d.textlength(w, font=f) > width and len(w) > 8:
                cut = len(w) - 1
                while cut > 1 and d.textlength(w[:cut], font=f) > width:
                    cut -= 1
                if line:
                    lines.append(line)
                    line = ""
                lines.append(w[:cut])
                w = w[cut:]
            test = (line + " " + w).strip()
            if d.textlength(test, font=f) <= width:
                line = test
            else:
                if line:
                    lines.append(line)
                line = w
        if line:
            lines.append(line)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = lines[-1].rstrip(".,;:") + "…"
        return lines

    def block(x, y, text, f, width, gap=6, max_lines=99, fill=0, limit=H):
        for ln in wrap(text, f, width, max_lines):
            h = f.getbbox("Ag")[3]
            if y + h > limit:
                return y
            d.text((x, y), ln, font=f, fill=fill)
            y += h + gap
        return y

    # Masthead
    title = masthead
    f = font(NAMEPLATE, 100 if len(title) <= 14 else 80)
    box = d.textbbox((0, 0), title, font=f)   # sit the blackletter on a fixed line, clear of the date below
    d.text(((W - (box[2] - box[0])) / 2 - box[0], 132 - box[3]), title, font=f, fill=0)
    sub = "%s  ·  %s" % (home.get("date_label", ""), edition_label)
    f = font(SANS, 24)
    d.text(((W - d.textlength(sub, font=f)) / 2, 146), sub, font=f, fill=0)
    d.rectangle([M, 188, W - M, 192], fill=0)
    d.rectangle([M, 198, W - M, 199], fill=0)

    top, bottom = 226, H - 86
    col_l, col_w = M, 590
    side_x = M + col_w + 38
    side_w = W - M - side_x
    if briefs or "events" in home or home.get("weather") or home.get("coming_up"):
        d.line([side_x - 20, top, side_x - 20, bottom], fill=0, width=1)
    else:  # nothing for the sidebar: the issue gets the whole page
        col_w = W - 2 * M

    # Left column: the issue's pieces
    y = top
    if home.get("editor_note"):
        y = block(col_l, y, home["editor_note"], font(SERIF, 26), col_w, gap=6, max_lines=4) + 24
    d.text((col_l, y), "IN THIS ISSUE", font=font(SANS_B, 24), fill=0)
    y += 42
    for n, p in enumerate(pieces, 1):
        if y > bottom - 210 or n > FRONT_PIECES:  # no room for another piece and the "+N more" line
            more = len(pieces) - n + 1
            d.text((col_l, min(y, bottom - 36)), "+ %d more inside" % more, font=font(SANS_B, 25), fill=0)
            break
        label = "%d  ·  %s  ·  %d MIN" % (p.get("number", n), p["source"].upper(), p["minutes"])
        d.text((col_l, y), label, font=font(SANS, 22), fill=30)
        y += 32
        y = block(col_l, y, p["title"], font(SERIF_B, 35), col_w, gap=4, max_lines=3, limit=bottom)
        y = block(col_l, y + 4, p["hook"], font(SERIF, 25), col_w, gap=5, max_lines=3, fill=20, limit=bottom)
        y += 26

    # Right column: weather, calendar, coming up
    y = top
    wx = home.get("weather") or {}
    if wx:
        head = "WEATHER" + ("  ·  " + wx["label"].upper() if wx.get("label") else "")
        d.text((side_x, y), head, font=font(SANS_B, 24), fill=0)
        y += 36
        temps = "%s° / %s°" % (wx.get("max", "–"), wx.get("min", "–"))
        d.text((side_x, y), temps, font=font(SERIF_B, 54), fill=0)
        y += 70
        extra = "  ·  ".join(s for s in [
            "Rain %s%%" % wx["rain"] if wx.get("rain") not in (None, "") else "",
            "UV %s" % wx["uv"] if wx.get("uv") not in (None, "") else ""] if s)
        if extra:
            d.text((side_x, y), extra, font=font(SANS, 25), fill=0)
            y += 36
        y = block(side_x, y, wx.get("summary", ""), font(SERIF, 25), side_w, max_lines=3)
        for day in wx.get("next", [])[:2]:
            y = block(side_x, y + 6, "%s  %s° / %s°  %s" % (day.get("label", ""), day.get("max", "–"),
                      day.get("min", "–"), day.get("summary", "")), font(SANS, 22), side_w, max_lines=2, fill=20)
        y += 26

    if "events" in home:  # the daily's calendar; specials have none
        d.text((side_x, y), home.get("events_title", "TODAY").upper(), font=font(SANS_B, 24), fill=0)
        y += 36
        events = home.get("events") or []
        if not events:
            y = block(side_x, y, "Nothing on the calendar.", font(SERIF, 25), side_w)
        for e in events[:FRONT_EVENTS]:
            if y > bottom - 60:
                break
            d.text((side_x, y), e.get("time", ""), font=font(SANS_B, 22), fill=0)
            y += 30
            y = block(side_x, y, e.get("title", ""), font(SERIF, 25), side_w, max_lines=2, limit=bottom)
            y += 8
        y += 18

    if briefs and y < bottom - 120:
        d.text((side_x, y), "IN BRIEF", font=font(SANS_B, 24), fill=0)
        y += 38
        for b in briefs[:FRONT_BRIEFS if "events" in home else 8]:
            if y > bottom - 50:
                break
            y = block(side_x, y, b["title"], font(SERIF, 24), side_w, gap=4, max_lines=3, limit=bottom)
            y += 12
        y += 14

    coming = home.get("coming_up") or []
    if coming and y < bottom - 80:
        d.text((side_x, y), "COMING UP", font=font(SANS_B, 24), fill=0)
        y += 38
        for c in coming[:FRONT_COMING]:
            if y > bottom - 50:
                break
            d.text((side_x, y), c.get("when", ""), font=font(SANS_B, 22), fill=0)
            y += 30
            y = block(side_x, y, c.get("title", ""), font(SERIF, 25), side_w, max_lines=2, limit=bottom)
            y += 8

    # Footer
    total = sum(p["minutes"] for p in pieces)
    foot = "%d pieces  ·  about %d minutes of reading  ·  then you're done" % (len(pieces), total)
    d.rectangle([M, H - 70, W - M, H - 69], fill=0)
    f = font(SANS, 23)
    d.text(((W - d.textlength(foot, font=f)) / 2, H - 58), foot, font=f, fill=0)

    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------- EPUB

# The issue's stylesheet: the web edition's newsprint design, adapted for e-ink (black ink, no grain).
# Sizes follow the same idea as web/paper.css: a base size, a ratio between steps, a line height,
# and two thirds of a line between paragraphs. KOReader's own font and size settings still apply.
EPUB_FONTS = [  # (file in fonts/, family, weight, style)
    ("LibreCaslonText-Regular.ttf", "Libre Caslon Text", "normal", "normal"),
    ("LibreCaslonText-Italic.ttf", "Libre Caslon Text", "normal", "italic"),
    ("LibreCaslonText-Bold.ttf", "Libre Caslon Text", "bold", "normal"),
    ("OldStandardTT-Bold.ttf", "Old Standard TT", "bold", "normal"),
    ("OldStandardTT-Italic.ttf", "Old Standard TT", "normal", "italic"),
    ("LibreFranklin-Medium.ttf", "Libre Franklin", "normal", "normal"),
    ("LibreFranklin-Bold.ttf", "Libre Franklin", "bold", "normal"),
    ("GrenzeGotisch-Bold.ttf", "Grenze Gotisch", "bold", "normal"),
]
CSS = "".join('@font-face { font-family: "%s"; font-weight: %s; font-style: %s; src: url(fonts/%s); }\n'
              % (fam, wt, st, f) for f, fam, wt, st in EPUB_FONTS) + """
body { margin: 0; padding: 0 5%; font-family: "Libre Caslon Text", serif; line-height: 1.6; text-align: left; hyphens: none; }
p { margin: 0; text-indent: 0; }
p + p { margin-top: 1.07em; }          /* two thirds of a line */
h1, h2, h3 { font-family: "Old Standard TT", serif; font-weight: bold; text-align: left; }
h1 { font-size: 1.75em; line-height: 1.15; margin: 0.15em 0 0.35em 0; }
h3 { font-size: 1.15em; line-height: 1.25; margin: 1.4em 0 0.4em 0; }
li { margin: 0 0 0.4em 0; }
pre { white-space: pre-wrap; font-size: 0.8em; line-height: 1.4; }
.kicker, .label, .meta, .src { font-family: "Libre Franklin", sans-serif; text-transform: uppercase; letter-spacing: 0.08em; }
.kicker { font-size: 0.72em; font-weight: bold; margin: 0; }
.meta { font-size: 0.68em; margin: 0 0 0.5em 0; color: #333; }
.hook, .deck { font-family: "Old Standard TT", serif; font-style: italic; font-size: 1.12em; line-height: 1.35; margin: 0 0 0.9em 0; color: #222; }
.rule { border: 0; border-top: 3px solid #000; margin: 0.9em 0 1.1em 0; height: 0; }
.rule-hair { border: 0; border-top: 1px solid #000; margin: 0.6em 0; height: 0; }
.endmark { font-size: 0.7em; }
.src { font-size: 0.62em; margin-top: 2em; word-break: break-all; color: #444; }
/* front matter: the nameplate and folio, like the web edition's masthead */
.nameplate { font-family: "Grenze Gotisch", serif; font-weight: bold; font-size: 2.6em; line-height: 1; text-align: center; margin: 0.2em 0 0.15em 0; }
.folio { font-family: "Libre Franklin", sans-serif; font-weight: bold; font-size: 0.62em; letter-spacing: 0.08em; text-transform: uppercase;
         text-align: center; border-top: 3px double #000; border-bottom: 2px solid #000; padding: 0.35em 0; margin: 0 0 1em 0; }
.section { font-family: "Old Standard TT", serif; font-weight: bold; font-size: 1.35em; border-top: 6px solid #000;
           padding-top: 0.25em; margin: 1.2em 0 0.6em 0; }
.toc .item { margin: 0 0 1.1em 0; }
.toc .item p + p { margin-top: 0.2em; }
.toc .title { font-family: "Old Standard TT", serif; font-weight: bold; font-size: 1.1em; line-height: 1.25; }
.toc .title a { text-decoration: none; color: #000; }
.toc .page { font-family: "Libre Franklin", sans-serif; font-weight: bold; }
.brief .item { border-top: 1px dotted #555; padding-top: 0.7em; margin-top: 0.7em; }
.brief .item:first-child { border-top: 0; margin-top: 0; padding-top: 0; }
.brief h3 { margin: 0 0 0.3em 0; }
.brief p { font-size: 0.92em; }
body.cover-page { padding: 0; }   /* the front page image fills the screen */
.cover { text-align: center; margin: 0; padding: 0; }
.cover img { height: 100%; max-width: 100%; }
"""



def roman(n):
    out = ""
    for v, r in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
                 (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            out, n = out + r, n - v
    return out


def xhtml(title, body, body_class=""):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
            '<head><meta charset="utf-8"/><title>%s</title><link rel="stylesheet" href="style.css"/></head>'
            '<body%s>%s</body></html>' % (html.escape(title), ' class="%s"' % body_class if body_class else "", body))


def build_epub(path, home, pieces, briefs, edition_label, masthead, cover_png):
    esc = html.escape
    issue_title = "%s — %s, %s" % (masthead, home.get("date_label", ""), edition_label)
    book_id = "urn:uuid:%s" % uuid.uuid4()
    files = []  # (href, media_type, content, id, properties)

    if cover_png:
        files.append(("cover.png", "image/png", cover_png, "cover-image", "cover-image"))
        files.append(("cover.xhtml", "application/xhtml+xml",
                      xhtml("Front page", '<div class="cover"><img src="cover.png" alt="Front page"/></div>', "cover-page"),
                      "cover", None))

    toc_rows = "".join(
        '<div class="item"><p class="kicker"><span class="page">%d</span> · %s · %d min</p>'
        '<p class="title"><a href="a%02d.xhtml">%s</a></p><p>%s</p></div>'
        % (i, esc(p["source"]), p["minutes"], i, esc(p["title"]), esc(p["hook"])) for i, p in enumerate(pieces, 1))
    when = datetime.date.fromisoformat(home["date"]) if home.get("date") else datetime.date.today()
    folio = "Vol. %s · No. %d · %s · %s" % (roman(when.year), when.timetuple().tm_yday, home.get("date_label", ""), edition_label)
    files.append(("contents.xhtml", "application/xhtml+xml",
                  xhtml("In this issue", '<div class="toc"><p class="nameplate">%s</p><p class="folio">%s</p>%s'
                        '<p class="section">Inside</p>%s</div>' % (
                            esc(masthead), esc(folio),
                            '<p class="hook">%s</p>' % esc(home["editor_note"]) if home.get("editor_note") else "",
                            toc_rows)), "contents", None))

    for i, p in enumerate(pieces, 1):
        meta = " · ".join(s for s in [p["source"], p["author"], "%d min read" % p["minutes"]] if s)
        body = ['<p class="kicker">%s</p>' % esc(p["source"]), '<h1>%s</h1>' % esc(p["title"]),
                '<p class="hook">%s</p>' % esc(p["hook"]), '<p class="meta">%s</p>' % esc(meta), '<hr class="rule"/>']
        blocks = list(p["blocks"])
        for n, (tag, inner, _) in enumerate(blocks):
            end = '<span class="endmark"> ■</span>' if n == len(blocks) - 1 and tag == "p" else ""
            if tag == "li":
                body.append("<p>• %s%s</p>" % (inner, end))
            else:
                body.append("<%s>%s%s</%s>" % (tag, inner, end, tag))
        body.append('<p class="src">%s</p>' % esc(p["link"]))
        files.append(("a%02d.xhtml" % i, "application/xhtml+xml", xhtml(p["title"], "".join(body)),
                      "a%02d" % i, None))

    if briefs:
        # data-src carries the article's address for the web edition; the Kindle ignores it
        rows = "".join('<div class="item"><h3 data-src="%s">%s</h3><p>%s <span class="meta">(%s)</span></p></div>'
                       % (esc(b.get("link", "")), esc(b["title"]), esc(b["hook"]), esc(b["source"])) for b in briefs)
        files.append(("brief.xhtml", "application/xhtml+xml",
                      xhtml("In brief", '<div class="brief"><p class="section">In Brief</p>'
                            '<p class="meta">The news in short</p>%s</div>' % rows),
                      "brief", None))

    nav_items = ([("cover.xhtml", "Front page")] if cover_png else []) + [("contents.xhtml", "In this issue")] + \
        [("a%02d.xhtml" % i, "%s: %s" % (p["source"], p["title"])) for i, p in enumerate(pieces, 1)] + \
        ([("brief.xhtml", "In brief")] if briefs else [])
    nav = xhtml("Contents", '<nav epub:type="toc"><h1>Contents</h1><ol>%s</ol></nav>' % "".join(
        '<li><a href="%s">%s</a></li>' % (h, esc(t)) for h, t in nav_items))
    ncx = ('<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
           '<head><meta name="dtb:uid" content="%s"/></head><docTitle><text>%s</text></docTitle><navMap>%s</navMap></ncx>'
           % (book_id, esc(issue_title), "".join(
               '<navPoint id="n%d" playOrder="%d"><navLabel><text>%s</text></navLabel><content src="%s"/></navPoint>'
               % (n, n, esc(t), h) for n, (h, t) in enumerate(nav_items, 1))))

    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style.css" media-type="text/css"/>'] + [
                '<item id="font%d" href="fonts/%s" media-type="font/ttf"/>' % (n, f[0]) for n, f in enumerate(EPUB_FONTS)]
    spine = []
    for href, mt, _, fid, props in files:
        manifest.append('<item id="%s" href="%s" media-type="%s"%s/>'
                        % (fid, href, mt, ' properties="%s"' % props if props else ""))
        if mt == "application/xhtml+xml":
            spine.append('<itemref idref="%s"/>' % fid)
    modified = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    opf = ('<?xml version="1.0" encoding="utf-8"?>'
           '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="bookid">%s</dc:identifier><dc:title>%s</dc:title><dc:language>en</dc:language>'
           '<dc:creator>Daily Paper</dc:creator><dc:date>%s</dc:date>'
           '<meta property="dcterms:modified">%s</meta>%s</metadata>'
           '<manifest>%s</manifest><spine toc="ncx">%s</spine></package>'
           % (book_id, esc(issue_title), home.get("date", ""), modified,
              '<meta name="cover" content="cover-image"/>' if cover_png else "",
              "".join(manifest), "".join(spine)))

    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>', compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", CSS, compress_type=zipfile.ZIP_DEFLATED)
        for f in EPUB_FONTS:
            z.write(os.path.join(HERE, "fonts", f[0]), "OEBPS/fonts/" + f[0], compress_type=zipfile.ZIP_DEFLATED)
        for href, mt, content, _, _ in files:
            z.writestr("OEBPS/" + href, content,
                       compress_type=zipfile.ZIP_STORED if mt == "image/png" else zipfile.ZIP_DEFLATED)
    os.replace(tmp, path)


# ---------------------------------------------------------------- shelf

ISSUE_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{6})_([a-z0-9]+)\.epub$")


def write_atomic(path, text):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def prune_shelf(editions):
    """Keeps the newest DAILY_KEEP dailies and the newest `keep` (default 1) of each special,
    then writes index.txt: every issue on the shelf, newest first. The Kindle mirrors it."""
    groups = {}
    for fname in os.listdir(OUT):
        if not fname.endswith(".epub"):
            continue
        m = ISSUE_NAME.match(fname)
        if not m:  # older naming scheme from the first test builds
            os.remove(os.path.join(OUT, fname))
            continue
        ed = m.group(3)
        groups.setdefault("daily" if ed in ("am", "pm") else ed, []).append(fname)
    shelf = []
    for group, files in groups.items():
        keep = DAILY_KEEP if group == "daily" else int(editions.get(group, {}).get("keep", 1))
        files.sort(reverse=True)
        shelf += files[:keep]
        for old in files[keep:]:
            os.remove(os.path.join(OUT, old))
    shelf.sort(reverse=True)
    write_atomic(os.path.join(OUT, "index.txt"), "".join(n + "\n" for n in shelf))
    return shelf


# ---------------------------------------------------------------- main

def main():
    edition = sys.argv[1] if len(sys.argv) > 1 else ("am" if datetime.datetime.now().hour < 12 else "pm")
    if len(sys.argv) > 2:
        # Front-page data from the HA script, base64-encoded JSON.
        raw = sys.argv[2].strip()
        log("Front-page data from HA: %d chars" % len(raw))
        try:
            import base64
            data = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
            with open(os.path.join(HERE, "home.json"), "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
        except Exception as e:
            log("Could not read front-page data:", e, repr(raw[:80]))
    home = no_emoji(load_json("home.json", {}))
    if len(sys.argv) > 2:  # called by the HA script: its payload names the edition (am, pm or a special)
        edition = home.get("edition") or edition
    date = home.get("date") or datetime.date.today().isoformat()
    if not home.get("date_label"):  # running outside HA: still print the date on the masthead
        d = datetime.date.fromisoformat(date)
        home["date_label"] = "%s %d %s" % (d.strftime("%A"), d.day, d.strftime("%B %Y"))
    editions = load_json("feeds.json", {})
    if isinstance(editions, list):
        editions = {"daily": {"sources": editions}}
    if edition in ("am", "pm"):
        spec = editions.get("daily", {})
        edition_label = "Morning edition" if edition == "am" else "Evening edition"
        masthead = home.get("title") or CONFIG["paper"]["title"]
    elif edition in editions:
        spec = editions[edition]
        edition_label = spec.get("label", "Special edition")
        masthead = spec.get("title", edition.title())
    else:
        log("Unknown edition %r; known: am, pm, %s" % (edition, ", ".join(editions)))
        return 2
    log("Building", date, edition)

    seen = load_json("seen.json", {})
    cutoff = (datetime.date.fromisoformat(date) - datetime.timedelta(days=SEEN_DAYS)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff}

    edited = editor_picks(edition, seen)
    if edited:
        pieces, briefs, home["editor_note"] = edited
    else:
        found = gather(spec.get("sources", []), edition, seen)
        briefs = [p for p in found if p.get("brief")]
        pieces = [p for p in found if not p.get("brief")]
    if not pieces:
        log("No pieces found; keeping the previous issue")
        return 1

    os.makedirs(OUT, exist_ok=True)
    # Time suffix makes every build a new file, so a manual rebuild still reaches the Kindle.
    # <date>_<time>_<edition>: sorts by build time, so the newest issue (daily or special) wins.
    # HA's run passes its scheduled time; a hand run always gets the current time, so it is a new file.
    stamp = (home.get("time") if len(sys.argv) > 2 else None) or datetime.datetime.now().strftime("%H%M%S")
    name = "%s_%s_%s.epub" % (date, stamp, edition)
    # Weather, calendar and countdowns belong to the daily; specials carry just their own news.
    front_home = home if edition in ("am", "pm") else \
        {k: v for k, v in home.items() if k not in ("weather", "events", "events_title", "coming_up")}
    cover = front_page(front_home, no_emoji(pieces), no_emoji(briefs), edition_label, masthead)
    build_epub(os.path.join(OUT, name), home, pieces, briefs, edition_label, masthead, cover)
    if cover and edition in ("am", "pm"):  # front.png is the daily's front page
        with open(os.path.join(OUT, "front.png"), "wb") as f:
            f.write(cover)
    for p in pieces + briefs:
        seen[p["link"]] = date
    with open(os.path.join(HERE, "seen.json"), "w") as f:
        json.dump(seen, f, indent=0)

    shelf = prune_shelf(editions)
    if edition in ("am", "pm"):  # only the daily paper opens itself on the Kindle
        write_atomic(os.path.join(OUT, "latest.txt"), name + "\n")
    log("Done:", name, "%d pieces" % len(pieces))
    return 0


if __name__ == "__main__":
    sys.exit(main())
