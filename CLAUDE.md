# Daily Paper

A personal newspaper. Scheduled Claude Code cloud sessions fetch the reader's sources, act as the editor,
print the issues (EPUB for a Kindle, plus a web edition published as a claude.ai artifact) and save state
to `claude/paper-state` and `claude/paper-issues` branches.

- **"Set up my paper"** (or anything like it): follow `SETUP-SESSION.md`.
- **A scheduled run**: follow `cloud/CLOUD.md`.
- **Changing the paper later** ("add a source", "less politics", "move my morning time"): edit
  `feeds.json`, `editor/taste.md` or `config.toml`, commit and push to main; routine times are changed on
  the routine itself.

Where things live:
- `config.toml`: all settings. `feeds.json`: editions and sources. `editor/taste.md`: the reader's taste.
- `build.py` gathers and prints; `editor.py` prepares the editor's prompt and checks its reply;
  `reading.py` turns KOReader stats into "what was read"; `cloud/` holds the run's scripts.
- `web/paper.css` is the design system (all sizes derive from `--base-size`, `--ratio`, `--leading`);
  `web/paper.html` the page; `web/make_web.py` builds it from the shelf.
- `kindle/dailypaper.koplugin`: the KOReader plugin that fetches issues and uploads reading stats.

Rules:
- Never commit secrets: calendar links and tokens live in the cloud environment's variables or on the
  Kindle. Keep this repository private; issues contain full articles.
- Reading layouts must stay easy to read: a visible gap between paragraphs, ragged-right text, no
  auto-hyphenation, and readable faces.
