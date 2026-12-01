# Setting up a new reader's paper

Follow this when the reader says "set up my paper" (README steps 5 to 8). You are helping someone who may not
be technical: ask one or two things at a time, in plain words, offer sensible defaults, and do the
fiddly parts yourself. Don't show them TOML or JSON unless they ask.

Before you start, check what's already done: README steps 1 to 4 are theirs (accounts, a private copy
of this repository, GitHub connected to Claude, and a cloud environment named `DailyPaper` with full
network access). If something's missing, explain the step briefly and wait.

Never put a secret in the repository or ask for one in chat: private calendar links and GitHub tokens
go in the environment's variables or on the Kindle, where the README says.

## 1. About the paper (`config.toml`)

- **Name** of the daily paper (`[paper] title`, default "The Daily") and of the web edition's front
  page (`stand_title`, default "The Newsstand").
- **Town**, for the weather. Look up its coordinates with Open-Meteo's geocoding
  (`https://geocoding-api.open-meteo.com/v1/search?name=<town>&count=3`), confirm the right place
  with them, round to two decimals, and set `[home] latitude`, `longitude` and `timezone`.
- **When**: the morning and evening times they want the paper, in their time zone. You'll need them
  in step 6.

## 2. What goes in it (`feeds.json`, `[editor.groups]`)

- Show the starter sources by name with one line each on what they're like, and ask what to drop.
- Ask for anything to add: sites, newsletters with a feed, topics. For a site, find its RSS or Atom
  feed and check it loads. Add it to the daily, or to a special edition.
- **Special editions** are themed papers made each morning beside the daily (the starter has "The World"
  and "Pop Culture"). Ask whether to keep, drop, or add one (for example their country's news, a hobby,
  a field they work in). Keep `[editor.groups] morning` in step with `feeds.json`.
- **In brief** headlines come from a news feed (the starter uses BBC World). Offer their country's
  public broadcaster instead.

## 3. Their taste (`editor/taste.md`)

Ask, a couple at a time:
- What do they love reading? A recent article they enjoyed is a great example.
- What do they always skip?
- How long do they have in the morning, and in the evening? (`[editor.minutes]`)
- News: want it, or only "what I really should know"?

Rewrite `editor/taste.md` in their words, in the same shape as the starter: short bullets, first person.
Read it back to them.

## 4. How they like to read (`[reading_comfort]`)

Explain the choices in one line each and suggest the defaults: text size (medium), space between lines
(comfortable), a gap between paragraphs (two thirds of a line; or traditional indents with no gap), paper
texture (light) and the nameplate (blackletter, or a plain serif if blackletter is hard to read).
Mention that a gap between paragraphs and a plain nameplate are easier on tired or unusual eyes, and
that they can change all of it later with the **Aa** button.

## 5. Calendars and classifieds (optional)

- **Calendars** (`[home.calendars]`): explain README step 7. For their country's public holidays, Google
  has public calendars at
  `https://calendar.google.com/calendar/ical/en.<country>%23holiday%40group.v.calendar.google.com/public/basic.ics`
  (for example `australian`, `uk`, `usa`, `new_zealand`); check the link loads, then put it in `holidays`.
  For private calendars, they add each secret link as an environment variable (e.g. `CAL_FAMILY`) on the
  `DailyPaper` environment themselves; you list the variable names in `events` or `countdowns`.
- **Classifieds** (`[classifieds]`): offers from their Gmail Promotions tab. If they want it, set
  `enabled = true` and remember to attach the Gmail connector in step 6.

Commit these changes and push them to the main branch.

## 6. The web page and the schedule

1. **The web page.** Run `cloud/py web/make_web.py out`. With no issues yet it makes a page that says the
   first edition is on its way. Publish `out/index.html` as a new artifact, with `files`
   `{"papers.json": "out/papers.json"}`, a title like their paper's name and `icon` "news". Put its link in
   `[web] artifact_url`, then commit and push.
2. **The routines.** Create two routines (with the `/schedule` skill if you have it; otherwise give them
   these settings to enter at claude.ai/code/routines):
   - Names "Daily paper (morning)" and "Daily paper (evening)", at their two times, converted to UTC
     cron (say the conversion back to them).
   - Environment `DailyPaper`; sources: this repository, plus their stats repository if they made one
     (README step 9).
   - Model: the strongest available, since editing is judgement work.
   - Connectors: Gmail only if classifieds are on; otherwise none.
   - Prompts: *"Make this morning's paper: this is the morning run. Open cloud/CLOUD.md in the paper
     repository and follow it step by step, exactly as written, without asking questions. Finish with the
     report it describes."*, and the same with "evening" for the evening routine.
   - Suggest turning notifications off, unless they'd like a message each time. Either way, add
     `PushNotification` to the routine's disallowed tools, so the run itself doesn't send a push.
3. **The first issue.** Run the morning routine now, then check its report (and the page) with them.

## 7. Wrap up

Tell them their page's link (suggest adding it to their phone's home screen), when the paper arrives,
and that they can come back any time and say "add a source", "less of X", or "change my morning time".
For a Kindle with KOReader, point them to README step 9.
