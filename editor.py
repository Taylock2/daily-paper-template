#!/usr/bin/env python3
"""Claude as the paper's editor. In the cloud, the run itself is the editor (--prepare / --accept, see
cloud/CLOUD.md); on a computer, `python3 editor.py am` asks the Claude CLI or API instead.

    python3 editor.py am|pm|culture|...

1. build.make_pool() fetches a wide pool of candidates into editor/pool_<ed>.json.
2. Claude (the claude CLI, on the subscription) reads the pool plus editor/taste.md and chooses.
3. Its picks are checked and written to editor/picks_<ed>.json, which build.py uses if fresh.
Any failure just leaves no fresh picks file, and build.py falls back to its built-in rules.
"""
import datetime
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import settings  # noqa: E402
import rate  # noqa: E402
import reading  # noqa: E402

EDITOR = os.path.join(HERE, "editor")
ED = build.CONFIG["editor"]
CLAUDE = os.environ.get("CLAUDE_BIN") or os.path.expanduser(ED["cli"])
HISTORY = os.path.join(EDITOR, "history.jsonl")


def log(*a):
    build.log("[editor]", *a)


def target(edition):
    spec = build.edition_spec(edition, build.load_json("feeds.json", {})) or {}
    n = 0
    for src in spec.get("sources", []):
        c = src.get("count", 0)
        if src.get("kind") != "brief":
            n += c.get(edition, 0) if isinstance(c, dict) else int(c)
    return max(n, 3)


def pool_text(pool):
    out = []
    for p in pool["pieces"]:
        words = " ".join(b[2] for b in p["blocks"]).split()
        out.append("[%s] %s | %d min | %s\nTITLE: %s\nHOOK: %s\nOPENING: %s\n" % (
            p["id"], p["source"], p["minutes"], p.get("author", ""), p["title"], p["hook"], " ".join(words[:170])))
    out.append("\nNEWS HEADLINES (for In brief):")
    for b in pool["briefs"]:
        out.append("[%s] %s: %s" % (b["id"], b["title"], b["hook"][:160]))
    return "\n".join(out)


def recent_history(n=6):
    try:
        with open(HISTORY, encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except OSError:
        return "(none yet)"
    rows = []
    for line in lines:
        try:
            h = json.loads(line)
            rows.append("%s %s: %s" % (h["date"], h["edition"], "; ".join(h["titles"])))
        except (ValueError, KeyError):
            pass
    return "\n".join(rows) or "(none yet)"


def prompt(edition, pool):
    with open(os.path.join(EDITOR, "taste.md"), encoding="utf-8") as f:
        taste = f.read()
    n = target(edition)
    spec = build.edition_spec(edition, build.load_json("feeds.json", {})) or {}
    paper = {"am": "morning edition of the daily paper", "pm": "evening edition of the daily paper"}.get(
        edition, "special edition \"%s\" (%s)" % (spec.get("title", edition), spec.get("label", "special edition")))
    minutes = ED["minutes"].get(edition) or ED["minutes"].get("special", "45-60")
    briefs = ED["briefs"]["daily"] if edition in ("am", "pm") else ED["briefs"]["special"]
    special = "" if edition in ("am", "pm") else (
        "\nThis is a themed special, not the daily: keep every piece on its theme. Where the theme and the "
        "reader's general taste disagree (for example a news catch-up), the theme wins.\n")
    return f"""You are the editor of a small personal newspaper that is printed to a Kindle. Choose the {paper} from the candidate pool below.
{special}
READER'S TASTE
{taste}

RECENT ISSUES (avoid repeating their subjects)
{recent_history()}

WHAT THE READER ACTUALLY READ (from the Kindle's page timings; article boundaries are approximate)
Treat this as stronger evidence than the taste notes: lean towards the kinds of pieces, sources and
subjects that were read, and away from those skipped. A skip can also mean there was no time that day.
{reading.summary()}

HEADLINES THE READER RATED (would / wouldn't read, from rating sheets)
{rate.summary()}

YOUR JOB
- Choose about {n} pieces (between {max(3, n - 1)} and {n + 1}) from the pool, in reading order: open with something inviting, vary length and topic, end on something light or surprising. Keep the total reading time to about {minutes} minutes (one long read at most).
- If a piece's title is truncated (ends in "...") or unclear, give it a short clean "title"; otherwise leave title out.
- For each, write a one-sentence hook (under 16 words; it is printed in large type on a small screen) that tells the reader why it is worth their time. Plain, specific, no hype, no emoji.
- Full pieces are for reading: analysis, explainers, features, essays, ideas. A piece that only reports what happened is
  not worth a full read; if it matters, put it in In brief instead (any pool id can go there, pieces included), otherwise drop it.
- In brief is a quick recap of what the reader should know: {briefs} items that matter (fewer if nothing does). Skip routine
  politics, diplomacy, crime and court reports unless something genuinely notable happened. Each hook is a recap of one or
  two plain sentences (under 40 words): what happened and why it matters, so the reader never needs the article.
- Write a note of one sentence, under 22 words, for the top of the front page: what's in today's paper, in a friendly editor's voice. No greeting, no emoji, no mention of being an AI.
- Only use ids that appear in the pool. Judge pieces by their opening text: skip anything that looks broken, paywalled, mostly navigation, or not what its title promises.

Reply with only this JSON and nothing else:
{{"note": "...", "pieces": [{{"id": "p3", "hook": "...", "title": "(optional)"}}], "brief": [{{"id": "b2", "hook": "..."}}]}}

CANDIDATE POOL
{pool_text(pool)}
"""


def ask_claude(text):
    if ED["backend"] == "api":
        return ask_api(text)
    # No tools: the editor only reads the prompt and replies with JSON.
    cmd = [CLAUDE, "-p", "--output-format", "text", "--tools", ""] + (["--model", ED["model"]] if ED["model"] else [])
    r = subprocess.run(cmd, input=text, capture_output=True, text=True,
                       timeout=60 * float(ED["timeout_minutes"]), cwd=EDITOR)
    if r.returncode != 0:
        raise RuntimeError("claude exited %d: %s" % (r.returncode, (r.stderr or r.stdout)[-500:]))
    return r.stdout


def ask_api(text):
    """The Anthropic API instead of the CLI: ANTHROPIC_API_KEY, and `pip install anthropic`."""
    import anthropic  # only needed for this backend
    client = anthropic.Anthropic(timeout=60 * float(ED["timeout_minutes"]))
    # Server-side fallback: if the model declines, the API re-runs the request on a fallback model.
    r = client.beta.messages.create(
        model=ED["api_model"], max_tokens=16000,
        output_config={"effort": ED["api_effort"]},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        messages=[{"role": "user", "content": text}])
    if r.stop_reason == "refusal":
        raise RuntimeError("the API declined the request")
    return "".join(b.text for b in r.content if b.type == "text")


def parse(reply, pool):
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        raise ValueError("no JSON in reply: %r" % reply[:300])
    data = json.loads(m.group(0))
    ids = {x["id"] for x in pool["pieces"]}, {x["id"] for x in pool["briefs"]}
    pieces = [p for p in data.get("pieces", []) if isinstance(p, dict) and p.get("id") in ids[0]]
    piece_ids = {p["id"] for p in pieces}
    brief = [b for b in data.get("brief", []) if isinstance(b, dict) and b.get("id") in (ids[0] | ids[1])
             and b.get("id") not in piece_ids]  # a news piece may be recapped in In brief instead
    if len(pieces) < 3:
        raise ValueError("only %d valid pieces in reply" % len(pieces))
    return {"note": str(data.get("note", ""))[:400], "pieces": pieces, "brief": brief}


def picked_elsewhere(edition):
    """Links that other editions' fresh picks already use, so a piece never appears in two papers."""
    links = set()
    for name in os.listdir(EDITOR):
        m = re.match(r"^picks_(\w+)\.json$", name)
        if not m or m.group(1) == edition:
            continue
        picks = build.load_json(os.path.join(EDITOR, name), {})
        pool = build.load_json(os.path.join(EDITOR, "pool_%s.json" % m.group(1)), {})
        try:
            age = datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(picks["created"])
        except (KeyError, ValueError):
            continue
        if age > build.PICKS_MAX_AGE or picks.get("pool") != pool.get("id"):
            continue
        by_id = {x["id"]: x["link"] for x in pool.get("pieces", []) + pool.get("briefs", [])}
        links.update(by_id[p["id"]] for p in picks.get("pieces", []) + picks.get("brief", []) if p.get("id") in by_id)
    return links


def prepare(edition):
    """Fetches the pool and writes it; returns it, or None when it is too small to edit."""
    log("Gathering pool for", edition)
    pool = build.make_pool(edition, picked_elsewhere(edition))
    log("Pool: %d pieces, %d headlines" % (len(pool["pieces"]), len(pool["briefs"])))
    if len(pool["pieces"]) < 3:
        log("Pool too small; leaving it to the rules")
        return None
    return pool


def run(edition):
    pool = prepare(edition)
    if pool is None:
        return 1
    return accept(edition, pool, ask_claude(prompt(edition, pool)))


def accept(edition, pool, reply):
    """Checks the editor's reply against the pool and saves it as the edition's picks."""
    picks = parse(reply, pool)
    picks.update(pool=pool["id"], edition=edition,
                 created=datetime.datetime.now(datetime.timezone.utc).isoformat())
    build.write_atomic(os.path.join(EDITOR, "picks_%s.json" % edition), json.dumps(picks, ensure_ascii=False, indent=1))
    by_id = {x["id"]: x for x in pool["pieces"]}
    titles = [by_id[p["id"]]["title"] for p in picks["pieces"]]
    with open(HISTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps({"date": datetime.date.today().isoformat(), "edition": edition, "titles": titles},
                           ensure_ascii=False) + "\n")
    log("Picked:", titles)
    log("Note:", picks["note"])
    return 0


# Groups of editions made together, e.g. "morning": the daily plus every special.
GROUPS = ED["groups"]  # config.toml [editor.groups]


def session(argv):
    """The cloud run, where the Claude session itself is the editor:
        editor.py --prepare am                       -> editor/prompt_am.txt (the session reads it)
        editor.py --accept am editor/reply_am.json   -> checks the session's JSON reply, writes the picks
    """
    if argv[0] == "--prepare":
        pool = prepare(argv[1])
        if pool is None:
            return 1
        path = os.path.join(EDITOR, "prompt_%s.txt" % argv[1])
        with open(path, "w", encoding="utf-8") as f:
            f.write(prompt(argv[1], pool))
        print(path)
        return 0
    with open(argv[2], encoding="utf-8") as f:
        reply = f.read()
    return accept(argv[1], build.load_json(os.path.join(EDITOR, "pool_%s.json" % argv[1]), {}), reply)


def main():
    if sys.argv[1:2] and sys.argv[1] in ("--prepare", "--accept"):
        return session(sys.argv[1:])
    settings.load_secrets(ED["secrets"])  # Claude sign-in for either backend
    args = sys.argv[1:] or ["am" if datetime.datetime.now().hour < 12 else "pm"]
    editions = [e for a in args for e in GROUPS.get(a, [a])]
    status = 0
    for edition in editions:  # one failing edition never stops the next
        try:
            status = max(status, run(edition))
        except Exception as e:
            log("FAILED for %s: %r" % (edition, e))
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
