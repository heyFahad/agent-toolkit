# Setting up and changing the data

Everything personal lives in the data folder (`DATA`): `$WORKLOG_HOME`, or `~/.worklog`. The
script is `scripts/worklog.py` in this skill. Run `check` after every change, and tell the user
what you changed in a line.

## First run

Keep it short: the goal is a first CSV, and everything can be changed later.

1. **Ask for one of these:** a profile folder someone shared with them, a sample CSV their portal
   accepts (or its import page's column list), or neither.
2. **Create the folder:** `worklog.py init`, or `worklog.py init --from FOLDER` for a shared
   profile. It never overwrites a file. A shared folder brings the columns, teams and company
   rules, so skip to step 4, asking only which teams are theirs.
3. **Set the columns** in `profile.json` from the sample's header, in the same order. Match each
   header to a field below. Ask only about headers you can't match, and about a date that reads two
   ways (`02/03/2026`): day or month first? With no sample, keep the
   starter's Date, Hours, Description, Team, Tag.
4. **Ask for their teams** (clients or projects), the tags each allows, and the portal's limit on
   a description's length, if there is one. With no team column, put the tags in one list under
   `tag_lists` and leave `teams` empty. With no tag column, give each team an empty list.
   Ticket prefixes, personal folders and company rules can wait until they come up.
5. **Check it:** `worklog.py check --sample FILE` with the sample, or `worklog.py check`.
6. **Show two example rows** as their CSV will have them, then go on with what they asked for.

## `profile.json`

```json
{
  "version": 1,
  "columns": [
    {"header": "Employee", "value": "E42"},
    {"header": "Day", "field": "date", "format": "%d/%m/%Y"},
    {"header": "Time", "field": "hours", "format": "decimal"},
    {"header": "Details", "field": "description"},
    {"header": "Project", "field": "team"},
    {"header": "Activity", "field": "tag"}
  ],
  "limits": {"description_chars": 500, "row_minutes_min": 5, "row_minutes_max": 120},
  "day_hours": {"low": 6, "target": 8, "high": 10},
  "ticket_prefixes": {"ABC-": "Acme - Development"},
  "personal_folders": ["/projects/hobby/"],
  "downloads": "~/Downloads"
}
```

- **`columns`** is the CSV: its headers, their order and formats. Each has a `field` (`date`,
  `hours`, `description`, `team` or `tag`), or a fixed `value` that is the same on every row.
  `date`, `hours` and `description` are required. Without a `team` or `tag` column, the review
  page leaves that field out.
- **Formats:** dates use Python's `strftime` codes (`%Y-%m-%d` by default). Hours are `HH:MM`
  (default) or `decimal` (`1.5`).
- **`limits`:** `null` turns one off. A setting left out takes the skill's default.
- **`day_hours`:** the page marks days outside `low` to `high` for a second look.
- **`personal_folders`:** text to look for in a session's folder path.
- **`downloads`:** where Finalize also puts a copy named `work-logs.csv`; `null` for none.

A portal that needs something this can't express (two fields in one column, another separator):
say so, and don't force it into a near match.

## `teams.json`

```json
{
  "tag_lists": {"client": ["Coding", "Meeting"], "internal": ["Meeting", "Training"]},
  "teams": {"Acme - Development": "client", "Internal": "internal"},
  "colors": {"Internal": {"light": "#d9709f", "dark": "#bf4f7f"}}
}
```

Teams share a tag list by name. Spell teams and tags exactly as the portal does. `colors` is
optional: without it, teams take the page's palette in this file's order.

## Later requests

| The user says | Change |
|---|---|
| "Add a client", "a new project" | `teams.json`, under `teams`, with the tag list it uses. Offer its ticket prefix for `profile.json`. |
| "Add a tag" | The tag list in `teams.json` |
| "The team was renamed" | `teams.json`, then the same name in `profile.json` prefixes and `rules.json` |
| "Sam's email is…" | `people.json`: `{"Sam": {"email": "sam@example.com"}}`. Two people with one name: `{"Sam": {"ambiguous": ["…", "…"]}}` |
| "The portal's columns changed" | `columns` in `profile.json`, then `check --sample` with a new sample |
| "Log standups under Acme from now on" | `rules.json`: `[{"pattern": "^daily standup$", "team": "…", "tag": "…", "description": "…"}]`, a case-insensitive regular expression; all but `pattern` optional |
| "Breaks include…", "1:1s go under…", any other rule | `logging-rules.md`, in plain words |
| "Share my setup" | A folder with only `profile.json`, `teams.json` and `logging-rules.md`, after removing what is personal. Never `people.json`, `rules.json` or `exported.csv`. |
| "Export a row again", "that row was wrong" | Follow "Changes asked for after exporting" in SKILL.md |

## A damaged `exported.csv`

This file is how the skill knows what was exported, so nothing is drafted or exported while `check`
finds a problem in it. The usual cause is opening and saving it in a spreadsheet, which rewrites the
dates, hours or separators. Never repair it by guess, and never delete it: every row would be
exported again.

1. Compare it with `exported.backup.csv`, the version before the last export or `forget`. Rows added
   since are the only ones the backup lacks; the last CSV in `out/` has them too.
2. Show the user what you would restore, and do it once they agree, keeping the damaged file under
   another name.
