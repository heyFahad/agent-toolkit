# Logging rules

The general rules a row must meet. `DATA/logging-rules.md` adds the person's and their company's
own, and wins where the two disagree. Read both before drafting rows (step 3) and when reworking a
draft.

Logs are read by people who weren't there: an approver, a client, whoever works out costs. So log
only real work, at its real duration, in words they can follow.

## When to log

Log daily when possible: accuracy drops with every day that passes. Any date range works, so a run
at the end of each day fits best.

## What counts as time

- Log actual work only. Breaks (tea, lunch, prayers, team lunches and the like) aren't logged
  against any team, whatever the role and whether or not the work is billed. `compute` subtracts
  them.
- Keep the time close to what was actually spent.
- Flag personal work (personal CVs, side projects) for the user to decide; never count it
  silently.
- Catch-ups with colleagues and organized team or company events are usually logged. Some personal
  catch-ups won't be: draft them with an empty team and let the user keep or delete them on the
  page. Don't drop them on your own.

## Work past midnight

- **Which day:** a workday that runs past midnight stays one workday. Continuous work that starts
  before midnight (a release, a deadline push) counts on the day it started, as one row; don't
  split it at midnight. Work right after it, before any real break, counts on that day too. Only
  work after a real break (heading home, sleep) counts on the new date. Notes written under the
  earlier date are a strong hint.
- **Calendar events win:** a past-midnight piece with a calendar event counts on the event's own
  date, so the log matches the calendar. An event created for such a piece falls on its real date,
  and its row moves with it.
- **Learning or similar self-paced work** may split at midnight when that reads truer. Judge case
  by case and say so in the summary.
- When the order of the notes doesn't settle which day, or am or pm, a time is, keep the start day,
  add a warning, and ask.

## Row size

The limits are in `profile.json`, which sets them per person. The skill's defaults:

- **At least 5 minutes** (`row_minutes_min`). Merge a shorter row into a related one.
- **At most 2 hours** after breaks (`row_minutes_max`), calendar events excepted.
- **As small as the evidence allows.** Granular rows make a log accurate: split whenever the
  evidence shows separate pieces of work, even well under the maximum.
- A day is rarely one kind of work. Coding, review, coordination, documentation and testing each
  get their own rows, rather than one long row under one tag.

## Which team

- Project work goes under the project's team.
- Work not tied to a project (training, interviews, company-wide sessions, admin) goes under the
  person's team for internal work, when they have one. The person's own rules say what belongs there.

## What a row says

- A brief but clear description of the work done, on one line and at most 500 characters
  (`description_chars`).
- The ticket key whenever there is one, and a link to the pull request or document when the work
  was about one: `ABC-123: Resolve conflicts in backend PR #837`.
- A bare "R&D", "Meeting" or "Checking messages" is never enough: say what it was about.
- A standup's description covers the standup; nothing else needs logging for it.
- A meeting uses its calendar event's title.
- A recurring task keeps the same team, tag and name every time. `rules.json` does that.

## Style

Like a commit subject line, with the tag standing in for the commit type:

- **Work items:** `KEY: Command verb + what changed` ("Fix…", "Review…", "Debug…", "Back up…"),
  about 80 characters, no trailing period. Name the change, not the git mechanics: not "Make PR",
  "Committing code" or "Make initial commits".
- **Routine and recurring items:** one fixed noun phrase each, the same every time ("Time logging",
  "Daily standup", or the event's exact title). Not rewritten into verbs.
- **Discussions without an event:** `Huddle with <names>: <topic>`, or the user's own phrasing with
  names and topic. Always say what it was about.
- **Never** half-and-half forms ("Report finalizing", "Sharing the client appreciation") or past
  tense.

Grammar and punctuation pass, on every description:

- Add missing articles; fix spelling, agreement and capitalization, including product names as their
  makers write them (Node.js, Redis, GitHub, PM2).
- Plain punctuation: straight apostrophes and quotes, no trailing period, a colon only after the
  ticket key or a huddle's names.
- Change grammar only, never meaning: keep the user's words, facts, names and ticket key, and add
  nothing that isn't in the notes or the evidence.
- Calendar event titles stay exactly as the event has them.
- Wording you write yourself (a row found only in a session, a split's parts) is plain and specific.
  No filler ("various improvements", "worked on"), no inflated words ("comprehensive", "robust",
  "leverage", "streamline"), no claims about impact.

## Tags

- Pick by intent, from the team's list in `teams.json`. Where the list has them: standups, meetings
  and huddles → Meeting; releasing to staging or production → Deployment; hunting a bug →
  Debugging; building features → Coding; checking that a change works → Testing; classes and
  learning → Training/Learning; research → R&D.
- Code Review is for someone else's code. Opening, updating or merging your own pull request is
  Coding, or Deployment for a release.
- Telling someone about a status or blocker is Coordination, not Documentation.
