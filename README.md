# Daily Paper

A personal newspaper, chosen and written for you by Claude every morning (and evening), from the
sources you like. Read it as a newsprint-style web page, or on a Kindle with KOReader. It learns
what you actually read.

# Start your own paper

Each morning Claude chooses and writes your paper in the cloud, on your own Claude subscription.
You read it on a web page, on your phone, or on a Kindle. Nothing at home has to stay switched on.
Setting it up takes about 20 minutes, once.

Each step says who does it: you, or Claude in a setup session.

## 1. Accounts *(you)*

You need a Claude plan that includes Claude Code (Pro or Max), and a free GitHub account.
GitHub is where your paper's settings and issues live.

## 2. Your own private copy *(you)*

Make your own copy of the paper's repository and set it to **Private**. Issues contain full
articles and your settings include your calendar and taste, so this copy must never be public.
Copy it from the template (**Use this template**, then **Create a new repository**), not with a
fork: a fork of a public repository can't be made private.

## 3. Connect Claude to GitHub *(you)*

At claude.ai/code, connect GitHub and give Claude access to the new repository only.

## 4. The cloud environment *(you)*

In the claude.ai/code environment settings, add an environment called `DailyPaper`:

- **Network access: Full.** News sites aren't on the default allowed list.
- **Setup script:** none needed. The run installs what it needs.
- **Environment variables:** your calendar links (step 7), if you want a diary on the front page.

## 5. Tell the editor your taste *(Claude)*

Open a Claude Code session on your repository and say *"set up my paper"*. It asks you some
questions and saves your answers in `config.toml`, `feeds.json` and `editor/taste.md`:

- Your paper's name, and your town for the weather (`[home]`: rounded coordinates and your time zone).
- Your sources: pick from a starter list, or add any site that has a feed.
- What you always read, and what you skip.
- Any special editions, such as a weekly catch-up on the world.

## 6. How you like to read *(Claude, with you)*

In the same session, Claude shows each option on a sample page, and you choose. Your choices go in
`config.toml` under `[reading_comfort]`:

- Text size, and the space between lines.
- Paragraphs: traditional indents, or a gap between each one.
- Paper texture, from clean to old newsprint.
- A blackletter or a plain nameplate.

You can change any of these later with the **Aa** button on the paper.

## 7. Calendars, if you like *(you)*

The front page can show today's diary, plus a "coming up" list of holidays and countdowns.

- **Private calendars:** in Google Calendar, open Settings, choose the calendar, then
  Integrate calendar, and copy the **Secret address in iCal format**. Outlook and iCloud have the
  same option. Paste each link into an environment variable (step 4), never into the
  repository or a chat. Then name those variables in `config.toml` under `[home.calendars]`.
- **Public calendars,** such as your country's holidays, can go in `[home.calendars]` directly
  as their `https://` link. The paper comes set up with Australia's.
- **Countdowns:** any calendar you list under `countdowns` shows its events in "coming up".

## 8. The web page and the schedule *(Claude)*

The same session:

1. Publishes your paper's page once, and puts its link in `config.toml` under `[web] artifact_url`.
2. Creates two routines at claude.ai/code/routines, a morning one and an evening one:
   - **When:** daily at your chosen times. Routines use UTC, so 4:45am in Melbourne is `45 17 * * *`,
     and 5pm is `0 6 * * *`.
   - **Environment:** `DailyPaper`. **Repository:** your copy.
   - **Connectors:** Gmail only, for the classifieds (step 10). Remove the rest.
   - **Sources:** your paper repository, plus your stats repository if you set one up (step 9).
   - **Prompt:** *"Make this morning's paper: this is the morning run. Open cloud/CLOUD.md in the
     paper repository and follow it step by step, exactly as written, without asking questions.
     Finish with the report it describes."* The evening routine says "evening" instead.
   - **Notifications:** turn them off unless you want a message every morning.
3. Runs it once straight away, so you can see your first issue.

Keep the page's link, or add it to your phone's home screen.

## 9. On a Kindle, if you like *(you)*

**Kindle with KOReader:** copy the `kindle/dailypaper.koplugin` folder to
`/mnt/us/koreader/plugins/`. The plugin fetches each new issue from your private repository and
opens the daily by itself.

1. Make a GitHub token at github.com/settings/personal-access-tokens:
   - Type: **Fine-grained**.
   - Repository access: **only your paper's repository**.
   - Permissions: **Contents: Read-only**, and nothing else.
2. On the Kindle, create `/mnt/us/koreader/settings/dailypaper.conf`:

   ```
   repo=you/your-paper
   branch=claude/paper-issues
   token=github_pat_...
   ```

The token can only read this one repository, so a lost Kindle exposes nothing but your paper.

**Reading stats, so the editor learns what you read (optional):**

1. Make a second private repository, e.g. `your-paper-stats`, with a README so it isn't empty.
2. Make a second fine-grained token: **only the stats repository**, **Contents: Read and write**.
   It's a separate repository so the Kindle never holds a token that can change your paper's code.
3. Add two lines to `dailypaper.conf`:

   ```
   stats_repo=you/your-paper-stats
   stats_token=github_pat_...
   ```

4. Add the stats repository as a second source on both routines (step 8).

After each check, the Kindle uploads KOReader's reading statistics, and the next run turns them into
"read 6 min / skipped" notes for the editor.

To add a token without it landing in your shell history, run this and paste the token when it waits
(the same for `token=`):

```bash
ssh kindle 'read -r t; sed -i "s|^stats_token=.*|stats_token=$t|" /mnt/us/koreader/settings/dailypaper.conf; echo saved'
```

**Ordinary Kindle (Send-to-Kindle):** not built yet.

## 10. Classifieds, if you like *(you)*

With the Gmail connector attached, each morning's paper reads your Promotions tab and prints any
current offers that suit you as small classified ads. It only reads: nothing in your inbox is
marked, moved or deleted. Settings are in `config.toml` under `[classifieds]`, including lists of
senders to always include or never include. Set `enabled = false` to turn classifieds off.

## 11. Rate what you read *(you; coming soon)*

Mark pieces *would read* or *wouldn't read*. The editor uses your marks when it chooses each
issue, and learns most in the first week.

---

The code is MIT licensed (see `LICENSE`). The fonts are free under the SIL Open Font License; see `fonts/README.md`.
