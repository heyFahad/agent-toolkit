# Timesheet: design

Why the `worklog` skill works the way it does. [design-guidelines.md](design-guidelines.md) has the
review page's rules.

## Purpose

Many time-tracking portals accept a CSV, import every row of it, and never skip rows they already
have. The skill turns rough notes into a correct file with little manual work: the right columns,
only rows not imported before, and nothing written until the person has reviewed it.

Out of scope: uploading to a portal, and syncing data between machines.

It must never write a CSV or record a row as exported without the person's approval, or invent hours
for work that has no recorded time.

## Code and data are separate

- The plugin holds the process, the script, the page and the general rules. Everything about one
  person or company is in a data folder: `--root`, `$WORKLOG_HOME`, or `~/.worklog`.
- It isn't `${CLAUDE_PLUGIN_DATA}`, which is deleted by default when the plugin is uninstalled: the
  export record has to outlive the plugin.
- `init` makes the folder readable only by its owner, since `people.json` holds other people's
  emails. `init --from` copies the profile, teams and rules of a shared setup, and nothing else.
- `check` validates every file. `compute` and `review` run the same checks and stop on anything that
  would break a draft or an export. Lesser problems (a saved choice for a renamed team) only warn.

## The CSV

- `columns` in `profile.json` is the template: headers, order, formats and fixed values.
- `exported.csv`, the ledger, keeps its own fixed columns, so a portal changing its format never
  breaks the duplicate check. The previous version is kept in `exported.backup.csv`, written before
  each export; if that fails, nothing is exported.
- A row was already exported when its date and description match the ledger, ignoring case and
  spacing. Team and tag are left out because they are often changed on the page.
- A finalized CSV is also copied to the downloads folder under one fixed name, replacing the last
  copy, so it's easy to drag into a portal. The old copy is deleted first, so the new one sorts as
  recent.

## Time

- Bare 12-hour times: 10 and 11 are morning, 12 is noon, 1 to 9 are afternoon or evening. A range
  ending at 10 or 11 that would end before it starts ends in the evening. `am`, `pm`, 24-hour times
  and `+1` (past midnight, same workday) are exact. Any other backwards range is flagged, not
  guessed.
- Several ranges for one entry are one task; the gaps were other work. Breaks are subtracted from
  the tasks they overlap. Overlapping tasks are multitasking: each keeps its time, with a warning.
- Hours are rounded to 5 minutes.

## Review

- A local page served by the script. Finalize validates, writes the CSV and the ledger in one step,
  so the two can't drift apart.
- The script clears the drafts after an export, not a hook: Finalize happens in the browser, where no
  hook runs. `last-export.json` keeps what the CSV drops, such as clock times.
- **Send back to Claude** closes the page and prints `REVISE`. The draft is then edited directly,
  since computing it again would lose the person's edits.
- The page keeps one address, port 8765, or the next free one. Each review records its process and
  port in `out/review.json`, so a newer review of the same data can replace it even after an update
  moved the script. `lsof` and `ps` confirm the process first, so a reused process ID is never
  stopped by mistake.

## Calendar

Creating an event emails its guests, so the skill asks which ones to create on every run. The hook in
its frontmatter also asks before each write. It lives in the skill, not the plugin, so it only runs
in conversations that used the skill.
