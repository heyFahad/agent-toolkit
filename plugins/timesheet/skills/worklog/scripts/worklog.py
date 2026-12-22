#!/usr/bin/env python3
"""Work log helper: time math, validation, dedup and CSV export for the portal."""
import contextlib
import csv
import io
import json
import os
import shutil
import sys
import re
from datetime import date as Date, timedelta
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
PAGE = SKILL_DIR / "assets" / "review.html"
STARTER = SKILL_DIR / "assets" / "starter"
LEDGER_FIELDS = ["Date", "Hours", "Tag", "Description", "Team", "ExportedAt"]  # whatever the portal uses
ROW_TO_CSV = {"date": "Date", "hours": "Hours", "tag": "Tag",
              "description": "Description", "team": "Team"}


# ---------- data ----------

class DataError(Exception):
    """A data file that can't be used. `problems` has one sentence per thing to fix."""

    def __init__(self, problems):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


def data_root(arg=None):
    """The folder with this person's data: --root, else $WORKLOG_HOME, else ~/.worklog."""
    folder = arg or os.environ.get("WORKLOG_HOME") or "~/.worklog"
    return Path(os.path.abspath(Path(folder).expanduser()))


def read_json(path):
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise DataError(f"{path.name} line {e.lineno}: {e.msg}")
    except UnicodeDecodeError:
        raise DataError(f"{path.name} isn't UTF-8 text")
    except OSError as e:
        raise DataError(f"can't read {path}: {e.strerror}")


def replace_whole(path, write):
    """Write a file through `write(f)` into a temporary file of its own, then rename it into place.

    A write that fails or is killed partway leaves the last good copy, and two programs
    writing the same file never share a temporary file.
    """
    import tempfile
    path = Path(path)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            write(f)
        try:  # mkstemp makes it private: keep the old file's mode, or the usual one for a new file
            mode = path.stat().st_mode & 0o777
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def write_json(path, data):
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    replace_whole(path, lambda f: f.write(text))


FIELDS = ("date", "hours", "description", "team", "tag")
REQUIRED_FIELDS = ("date", "hours", "description")
HOUR_FORMATS = ("HH:MM", "decimal")
LIMITS = ("description_chars", "row_minutes_min", "row_minutes_max")


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _full_date(fmt):
    """True when a date written with `fmt` still says its day, month and year.

    Two years of dates, and the first and last day of each year this century, must all come
    out different: a weekday name in place of the day would give dates a week apart the same
    text, and in place of the year, dates some years apart.
    """
    if not isinstance(fmt, str):
        return False
    days = [Date(2025, 1, 1) + timedelta(n) for n in range(730)]
    days += [Date(y, m, d) for y in range(2000, 2100) if y not in (2025, 2026) for m, d in ((1, 1), (12, 31))]
    return len({d.strftime(fmt) for d in days}) == len(days)


def _column_problems(columns):
    if not isinstance(columns, list) or not columns or not all(isinstance(c, dict) for c in columns):
        return ["columns must be a list with one entry per CSV column"]
    problems, headers, fields = [], [], []
    for n, c in enumerate(columns, 1):
        header = c.get("header")
        if not isinstance(header, str) or not header.strip():
            problems.append(f"column {n} needs a header")
            continue
        if header in headers:
            problems.append(f"more than one column is headed '{header}'")
        headers.append(header)
        if ("field" in c) == ("value" in c):
            problems.append(f"column '{header}' needs either field or value, not both")
            continue
        if "value" in c:
            if not isinstance(c["value"], str):
                problems.append(f"column '{header}': value must be text")
            continue
        field = c["field"]
        if field not in FIELDS:
            problems.append(f"column '{header}': unknown field '{field}' (use {', '.join(FIELDS)})")
            continue
        fields.append(field)
        if field == "hours" and c.get("format", "HH:MM") not in HOUR_FORMATS:
            problems.append(f"column '{header}': hours format must be HH:MM or decimal")
        if field == "date" and not _full_date(c.get("format", "%Y-%m-%d")):
            problems.append(f"column '{header}': the date format must show the day, month and year")
    return problems + [f"no column holds the {f}" for f in REQUIRED_FIELDS if f not in fields]


def profile_problems(data):
    """What is wrong with a profile, one sentence each; empty when it can be used."""
    if not isinstance(data, dict):
        return ["the profile must be a JSON object"]
    problems = [f"unknown setting '{k}'" for k in data if k not in (
        "version", "columns", "limits", "day_hours", "ticket_prefixes", "personal_folders", "downloads")]
    if data.get("version") != 1:
        problems.append("version must be 1")
    problems += _column_problems(data.get("columns"))

    limits = data.get("limits", {})
    if not isinstance(limits, dict):
        problems.append("limits must be an object")
    else:
        problems += [f"unknown limit '{k}'" for k in limits if k not in LIMITS]
        bad = [k for k in LIMITS if limits.get(k) is not None and not _whole(limits[k])]
        problems += [f"{k} must be a whole number above 0, or null" for k in bad]
        low, high = limits.get("row_minutes_min"), limits.get("row_minutes_max")
        if not bad and low and high and low > high:
            problems.append(f"row_minutes_min ({low}) is larger than row_minutes_max ({high})")

    if "day_hours" in data:
        d = data["day_hours"]
        hours = [d.get(k) for k in ("low", "target", "high")] if isinstance(d, dict) else []
        if not hours or not all(isinstance(h, (int, float)) and not isinstance(h, bool) for h in hours) \
                or not 0 < hours[0] <= hours[1] <= hours[2] <= 24:
            problems.append("day_hours needs low, target and high, in that order")

    prefixes = data.get("ticket_prefixes", {})
    if not isinstance(prefixes, dict) or not all(isinstance(v, str) for v in prefixes.values()):
        problems.append("ticket_prefixes must map each prefix to a team")
    folders = data.get("personal_folders", [])
    if not isinstance(folders, list) or not all(isinstance(f, str) for f in folders):
        problems.append("personal_folders must be a list of folder paths")
    if not isinstance(data.get("downloads", ""), (str, type(None))):
        problems.append("downloads must be a folder path, or null")
    return problems


def load_profile(path):
    """The profile, with the skill's defaults for every setting left out."""
    path = Path(path)
    if not path.exists():
        raise DataError(f"no {path.name} in {path.parent}: run `worklog.py init` to set it up")
    data = read_json(path)
    problems = profile_problems(data)
    if not problems:
        starter = read_json(STARTER / "profile.json")
        data = {**starter, **data, "limits": {**starter["limits"], **data.get("limits", {})}}
        problems = profile_problems(data)  # again: a limit can clash with another one's default
    if problems:
        raise DataError([f"{path.name}: {p}" for p in problems])
    return data


def mapped(profile):
    """The fields that have a column in the portal's CSV."""
    return {c["field"] for c in profile["columns"] if "field" in c}


def teams_problems(data):
    if not isinstance(data, dict) or not isinstance(data.get("tag_lists"), dict) \
            or not isinstance(data.get("teams"), dict):
        return ["needs tag_lists and teams, each an object"]
    lists, teams, colors = data["tag_lists"], data["teams"], data.get("colors", {})
    problems = [f"the tag list '{name}' must be a list of tags" for name, tags in lists.items()
                if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)]
    names = [*teams, *(t for tags in lists.values() if isinstance(tags, list) for t in tags if isinstance(t, str))]
    problems += [f"'{n}' is blank or has a space at the start or end" for n in dict.fromkeys(names)
                 if n != n.strip() or not n]
    problems += [f"team '{team}' uses the tag list '{name}', which isn't there"
                 for team, name in teams.items() if not isinstance(name, str) or name not in lists]
    if not isinstance(colors, dict):
        return problems + ["colors must map each team to a light and a dark colour"]
    for team, c in colors.items():
        if team not in teams:
            problems.append(f"there is a colour for '{team}', which isn't a team")
        elif not isinstance(c, dict) or not all(
                re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get(k))) for k in ("light", "dark")):
            problems.append(f"the colour for '{team}' needs light and dark as #rrggbb")
    return problems


def load_teams(path):
    """Return {team name: [allowed tags]}, in the file's order."""
    path = Path(path)
    data = read_json(path)
    problems = teams_problems(data)
    if problems:
        raise DataError([f"{path.name}: {p}" for p in problems])
    return {team: data["tag_lists"][key] for team, key in data["teams"].items()}


def offered_tags(path, profile):
    """The tags a row with no team may have. Without a team column, that is every tag listed."""
    if "team" in mapped(profile):
        return all_tags(load_teams(path))
    return all_tags(read_json(path)["tag_lists"])


def load_colors(path):
    """Return {team name: {"light": "#rrggbb", "dark": "#rrggbb"}} for teams with their own colour."""
    return read_json(path).get("colors", {})


def rules_problems(rules):
    if not isinstance(rules, list):
        return ["must be a list of rules"]
    problems = []
    for n, rule in enumerate(rules, 1):
        try:
            re.compile(rule["pattern"])
        except (re.error, KeyError, TypeError):
            problems.append(f"rule {n} has a pattern that can't be read")
            continue
        problems += [f"rule {n}: {k} must be text" for k in ("team", "tag", "description")
                     if not isinstance(rule.get(k, ""), str)]
    return problems


def load_rules(path):
    """Saved rules: [{pattern, team?, tag?, description?}], pattern a case-insensitive regex."""
    path = Path(path)
    if not path.exists():
        return []
    rules = read_json(path)
    problems = rules_problems(rules)
    if problems:
        raise DataError([f"{path.name}: {p}" for p in problems])
    return rules


def apply_rules(desc, rules):
    """First rule whose pattern matches the description (extra spaces aside), or {}."""
    text = " ".join(desc.split())
    for rule in rules:
        if re.search(rule["pattern"], text, re.IGNORECASE):
            return rule
    return {}


def remember_rules(path, rows):
    """Save a rule for each row marked remember: its original text → its final team, tag
    and (if it was renamed) description. A rule for the same text is replaced. It goes first,
    so an earlier, broader rule doesn't hide it."""
    keep = [r for r in rows if r.get("remember")
            and ((r.get("original") or r.get("description") or "").strip())]
    if not keep:
        return
    rules = load_rules(path)
    for r in keep:
        original = (r.get("original") or r.get("description")).strip()  # rows added on the page
        rule = {"pattern": "^" + re.escape(" ".join(original.lower().split())) + "$"}
        for k in ("team", "tag"):
            if (r.get(k) or "").strip():
                rule[k] = r[k].strip()
        desc = (r.get("description") or "").strip()
        if desc and desc != original:
            rule["description"] = desc
        rules = [rule] + [x for x in rules if x["pattern"] != rule["pattern"]]
    write_json(path, rules)


def load_ledger(path):
    """The rows exported so far. Raises DataError when the file was damaged.

    A spreadsheet that saves this file rewrites its dates, hours or separators, and then no row
    would match it: everything would be exported again.
    """
    path = Path(path)
    if not path.exists():
        return []
    try:
        with path.open(newline="", encoding="utf-8-sig") as f:
            text = f.read()
    except UnicodeDecodeError:
        raise DataError(f"{path.name} isn't UTF-8 text")
    except OSError as e:
        raise DataError(f"can't read {path}: {e.strerror}")
    if not text:
        raise DataError(f"{path.name} is empty: what was exported before is gone")
    reader = csv.reader(io.StringIO(text, newline=""))
    rows, problems = [], []
    try:
        if next(reader, None) != LEDGER_FIELDS:
            raise DataError(f"{path.name}: the header must be {','.join(LEDGER_FIELDS)}")
        for cells in reader:
            if not cells:
                continue
            at = f"{path.name} line {reader.line_num}"
            if len(cells) != len(LEDGER_FIELDS):
                problems.append(f"{at} has {len(cells)} values instead of {len(LEDGER_FIELDS)}")
                continue
            row = dict(zip(LEDGER_FIELDS, cells))
            if not _iso_date(row["Date"]):
                problems.append(f"{at}: the date '{row['Date']}' isn't YYYY-MM-DD")
            if not re.fullmatch(r"\d{2}:[0-5]\d", row["Hours"]):
                problems.append(f"{at}: the hours '{row['Hours']}' aren't HH:MM")
            if not row["Description"].strip():
                problems.append(f"{at}: the description is empty")
            rows.append(row)
    except csv.Error as e:
        raise DataError(f"{path.name} line {reader.line_num}: {e}")
    if problems:
        more = [f"{path.name}: {len(problems) - 3} more problems like these"] if len(problems) > 3 else []
        raise DataError(problems[:3] + more)
    return rows


def _iso_date(text):
    try:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)) and bool(Date.fromisoformat(text))
    except ValueError:
        return False


def backup_ledger(path):
    """Copy the ledger to exported.backup.csv, before anything changes it."""
    path = Path(path)
    if path.exists():
        shutil.copyfile(path, path.with_name("exported.backup.csv"))


@contextlib.contextmanager
def ledger_lock(root):
    """One program at a time reads the ledger and changes it: two reviews can be open at once."""
    import fcntl
    fd = os.open(root, os.O_RDONLY)  # the folder itself, so no lock file is left behind
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def forget(path, date, description):
    """Take a row out of the ledger, so it can be exported again. Returns the rows removed."""
    path = Path(path)
    with ledger_lock(path.parent):
        # An export that started after this program did is finished or undone first, so the
        # record rewritten below holds only rows that were really exported.
        recovered = recover_export(path.parent / "out", path)
        if recovered:
            print(recovered, file=sys.stderr)
        return _forget(path, date, description)


def _forget(path, date, description):
    rows = load_ledger(path)
    key = row_key({"date": date, "description": description})
    gone = [r for r in rows if row_key(r) == key]
    if gone:
        backup_ledger(path)

        def write(f):
            w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS)
            w.writeheader()
            w.writerows(r for r in rows if row_key(r) != key)
        replace_whole(path, write)
    return gone


# ---------- setup ----------

SHARED_FILES = ("profile.json", "teams.json", "logging-rules.md")  # all that a shared folder passes on


def init(root, source):
    """Create the data folder from the starter files, or from a shared profile folder.

    Only SHARED_FILES are copied, never someone's contacts, saved choices or exports, and a
    file that exists is left alone. Returns one CREATED or KEPT line per file.
    """
    root = Path(root)
    if source is not None:
        source = Path(source).expanduser()
        if not (source / "profile.json").exists():
            raise DataError(f"{source} has no profile.json, so it isn't a shared profile folder")
        load_profile(source / "profile.json")
        if (source / "teams.json").exists():
            load_teams(source / "teams.json")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)  # it will hold other people's emails
    (root / "out").mkdir(exist_ok=True)
    lines = []
    for name in SHARED_FILES:
        dest = root / name
        if dest.exists():
            lines.append(f"KEPT {dest}")
            continue
        shared = source / name if source is not None else None
        shutil.copyfile(shared if shared and shared.exists() else STARTER / name, dest)
        lines.append(f"CREATED {dest}")
    return lines


def _problems_in(load, path):
    try:
        return load(path), []
    except DataError as e:
        return None, e.problems


def inspect_data(root):
    """(errors, warnings) in the data files. Errors would break a draft or an export."""
    root = Path(root)
    profile, errors = _problems_in(load_profile, root / "profile.json")
    if not (root / "profile.json").exists():
        return errors, []  # a first run: nothing else is there yet either
    data, found = _problems_in(read_json, root / "teams.json")
    if not found:
        found = [f"teams.json: {p}" for p in teams_problems(data)]
    errors += found
    # The names alone, so a mistake elsewhere in the file doesn't hide what uses them.
    teams = data["teams"] if isinstance(data, dict) and isinstance(data.get("teams"), dict) else None
    rules, found = _problems_in(read_json, root / "rules.json") if (root / "rules.json").exists() else ([], [])
    errors += found or [f"rules.json: {p}" for p in rules_problems(rules)]
    errors += _problems_in(load_ledger, root / "exported.csv")[1]
    warnings = []
    if profile and teams is not None:
        lists = data.get("tag_lists")
        if "team" in mapped(profile) and not teams:
            warnings.append("teams.json: there are no teams yet, and your CSV has a team column")
        if "tag" in mapped(profile) and isinstance(lists, dict) and not any(lists.values()):
            warnings.append("teams.json: there are no tags yet, and your CSV has a tag column")
    if profile and "team" not in mapped(profile):
        teams = None  # the portal has no team column, so no name can be wrong
    if profile and teams is not None:
        warnings += [f"profile.json: the prefix '{p}' uses the team '{team}', which isn't in teams.json"
                     for p, team in profile["ticket_prefixes"].items() if team not in teams]
    for n, rule in enumerate(rules if isinstance(rules, list) else [], 1):
        team = rule.get("team") if isinstance(rule, dict) else None
        if teams is not None and team and isinstance(team, str) and team not in teams:
            warnings.append(f"rules.json: rule {n} uses the team '{team}', which isn't in teams.json")
    if (root / "people.json").exists():
        people, found = _problems_in(read_json, root / "people.json")
        warnings += found
        if people is not None and not isinstance(people, dict):
            warnings.append("people.json: must map each name to an email")
            people = None
        warnings += [f"people.json: '{name}' needs an email or ambiguous" for name, p in (people or {}).items()
                     if not isinstance(p, dict) or not (p.get("email") or p.get("ambiguous"))]
    return errors, warnings


def sample_problems(profile, sample):
    """How a CSV that the portal accepts differs from the profile's columns."""
    sample = Path(sample)
    try:
        data = sample.read_bytes()
    except OSError as e:
        raise DataError(f"can't read {sample}: {e.strerror}")
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # how Excel on Windows saves a plain CSV
    theirs = [h.strip() for h in next(csv.reader(io.StringIO(text, newline="")), [])]
    if not any(theirs):
        return [f"{sample.name} has no header row"]
    ours = [c["header"].strip() for c in profile["columns"]]
    problems = [f"'{h}' has no column in profile.json" for h in theirs if h not in ours]
    problems += [f"'{h}' isn't in the sample" for h in ours if h not in theirs]
    if not problems and theirs != ours:
        problems.append(f"the columns are in another order: the sample has {', '.join(theirs)}")
    return problems


def check(root, sample):
    """Everything to fix in the data folder, and in how it matches a sample CSV."""
    errors, warnings = inspect_data(root)
    problems = errors + warnings
    if sample is not None and not errors:
        problems += sample_problems(load_profile(Path(root) / "profile.json"), sample)
    return problems


def require_usable(root):
    """Stop before a draft or export that the data files would break; print lesser problems."""
    errors, warnings = inspect_data(root)
    if errors:
        raise DataError(errors)
    for w in warnings:
        print(w, file=sys.stderr)


# ---------- time math ----------

DAY = 24 * 60
_TIME = re.compile(r"^(\d{1,2}):([0-5]\d)\s*(am|pm)?\s*(\+1)?$", re.I)


def to_minutes(hhmm):
    """Minutes since the day's midnight for a time as the notes or a draft write it.

    Bare 12-hour times follow the notes: 10:xx and 11:xx are morning, 12:xx is noon,
    1:00-9:59 are afternoon/evening. "am"/"pm" make a time exact ("11:30pm", "9:15am"),
    13-23 o'clock is read as 24-hour, and 24:xx or later is past midnight. "+1" puts a
    time on the next day ("12:45am+1"): past midnight on a workday that started the day
    before. Past-midnight times come out at 1440 or more.
    """
    m = _TIME.match(hhmm.strip())
    if not m:
        raise ValueError(f"can't read the time '{hhmm.strip()}'")
    h, mins, ampm, next_day = int(m[1]), int(m[2]), (m[3] or "").lower(), m[4]
    if ampm:
        if not 1 <= h <= 12:
            raise ValueError(f"'{hhmm.strip()}' isn't a 12-hour time")
        h = h % 12 + (12 if ampm == "pm" else 0)
    elif 1 <= h <= 9:
        h += 12
    return h * 60 + mins + (DAY if next_day else 0)


def _exact(text):
    """True when a time says exactly when it is: am/pm, 24-hour (0 or 13+), or +1."""
    m = _TIME.match(text.strip())
    return bool(m and (m[3] or m[4] or int(m[1]) == 0 or int(m[1]) >= 13))


def parse_range(text):
    parts = re.split(r"\s*[-–]\s*", text.strip())
    if len(parts) != 2:
        raise ValueError(f"can't read the time range '{text}'")
    start, end = (to_minutes(p) for p in parts)
    if end < start and _exact(parts[1]):
        end += DAY  # "11:30pm-12:45am", "23:30-0:45": runs past midnight
    if end < start and parts[1].split(":")[0].strip() in ("10", "11") and end + 12 * 60 >= start:
        end += 12 * 60  # "9:30-10:15": an evening start, so the 10 o'clock end is evening too
    if end < start:
        raise ValueError(f"time range '{text}' ends before it starts")
    return start, end


def _overlap(a, b):
    return max(0, min(a[1], b[1]) - max(a[0], b[0]))


def _merge(spans):
    out = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def fmt_hours(minutes):
    minutes = int(5 * round(minutes / 5))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def fmt_clock(minutes):
    """A time the way the notes write it, and that to_minutes reads back the same.

    10am to 9:59pm is bare 12-hour ("10:30", "1:15"), as in the notes. Times the notes'
    reading would get wrong carry am/pm ("9:15am", "11:30pm"), and past midnight on the
    row's day adds "+1" ("12:45am+1").
    """
    minutes = int(minutes)
    day, rest = divmod(minutes, DAY)
    h, m = divmod(rest, 60)
    text = f"{(h - 1) % 12 + 1}:{m:02d}"
    if day or not 10 * 60 <= rest < 22 * 60:
        text += "am" if h < 12 else "pm"
    return text + ("+1" if day else "")


def fmt_span(spans):
    return ", ".join(f"{fmt_clock(s)}–{fmt_clock(e)}" for s, e in spans)


def _duration(minutes):
    """120 -> "2 hours", 60 -> "1 hour", 45 -> "45 minutes"."""
    if minutes % 60:
        return f"{minutes} minutes"
    return f"{minutes // 60} hour{'s' if minutes > 60 else ''}"


def load_tasks(path):
    """The tasks that compute reads, checked for shape. Times are checked row by row later."""
    path = Path(path)
    tasks = read_json(path)
    if not isinstance(tasks, list):
        raise DataError(f"{path.name}: must be a list of tasks")
    problems, clean = [], []
    for n, t in enumerate(tasks, 1):
        if not isinstance(t, dict):
            problems.append(f"task {n} must be an object")
            continue
        t = {k: v for k, v in t.items() if v is not None}
        problems += [f"task {n} needs a {k}" for k in ("date", "description")
                     if not isinstance(t.get(k), str) or not t[k].strip()]
        problems += [f"task {n}: {k} must be text" for k in ("team", "tag") if not isinstance(t.get(k, ""), str)]
        ranges = t.get("ranges", [])
        if not isinstance(ranges, list) or not all(isinstance(r, str) for r in ranges):
            problems.append(f'task {n}: ranges must be a list like ["2:00-3:00"]')
        clean.append(t)
    if problems:
        raise DataError([f"{path.name}: {p}" for p in problems])
    return clean


def compute(tasks, rules, profile):
    """Turn structured tasks into portal rows.

    Each task: {date, description, team, tag, ranges: ["11:25-1:00", ...], break: bool}.
    Breaks are dropped and subtracted from any task time they overlap on the same date.
    Overlapping tasks keep their full time (multitasking) but get a warning.
    A task longer than the profile's row_minutes_max is warned unless it has
    "calendar": true; one shorter than row_minutes_min is warned so it gets merged.
    The first matching rule (see load_rules) replaces team, tag and description.
    """
    low, high = profile["limits"]["row_minutes_min"], profile["limits"]["row_minutes_max"]
    spans, bad = {}, {}
    for i, t in enumerate(tasks):
        try:
            spans[i] = _merge(parse_range(r) for r in t.get("ranges") or [])
        except ValueError as e:
            spans[i], bad[i] = [], str(e)
    rows = []
    for i, t in enumerate(tasks):
        if t.get("break"):
            continue
        warnings = []
        mine = spans[i]
        warnings += [f"break '{o['description']}' was ignored: {bad[j]}"
                     for j, o in enumerate(tasks)
                     if j in bad and o.get("break") and o.get("date") == t.get("date")]
        if i in bad:
            hours = ""
            warnings.append(bad[i])
        elif not mine:
            hours = ""
            warnings.append("no time recorded")
        else:
            breaks = _merge(s for j, o in enumerate(tasks)
                            if o.get("break") and o["date"] == t["date"] for s in spans[j])
            total = sum(e - s for s, e in mine)
            total -= sum(_overlap(a, b) for a in mine for b in breaks)
            hours = fmt_hours(max(total, 0))
            if high and total > high and not t.get("calendar"):
                warnings.append(f"over {_duration(high)}: split it into smaller tasks")
            if low and 0 < total < low:
                warnings.append(f"under {_duration(low)}: merge it into a related row")
            for j, o in enumerate(tasks):
                if j != i and not o.get("break") and o["date"] == t["date"] and \
                        any(_overlap(a, b) for a in mine for b in spans[j]):
                    warnings.append(f"overlaps {o['description']}")
        rule = apply_rules(t["description"], rules)
        row = {"date": t["date"], "hours": hours,
               "team": rule.get("team", t.get("team", "")),
               "tag": rule.get("tag", t.get("tag", "")),
               "description": rule.get("description", t["description"]),
               "original": t["description"], "warnings": warnings}
        if mine:
            row["span"] = fmt_span(mine)
        if t.get("calendar"):
            row["calendar"] = True
        rows.append(row)
    return rows


# ---------- dedup + validation ----------

def row_key(row):
    """Identity of a row, from a draft row (lowercase keys) or a CSV row."""
    g = lambda k: (row.get(k) if k in row else row.get(ROW_TO_CSV[k], "")) or ""  # noqa: E731
    # Team and tag are left out on purpose: they're often filled in or changed on the review page.
    return (g("date").strip(), " ".join(g("description").lower().split()))


def filter_new(rows, ledger):
    done = {row_key(r) for r in ledger}
    return [r for r in rows if row_key(r) not in done]


def all_tags(teams):
    """Every team's tags once each, in the order they are listed."""
    return list(dict.fromkeys(tag for tags in teams.values() for tag in tags))


def validate(rows, teams, profile, tags=None):
    """What stops these rows from being exported. Fields without a column aren't checked.

    `tags` are the ones allowed when there is no team column (default: the teams' own).
    """
    tags = all_tags(teams) if tags is None else tags
    fields, limit = mapped(profile), profile["limits"]["description_chars"]
    errors = []
    for n, r in enumerate(rows):
        problems = []
        if not _iso_date(r.get("date") or ""):
            problems.append(f"date '{r.get('date', '')}' is not YYYY-MM-DD")
        hours = r.get("hours", "")
        if not re.fullmatch(r"\d{2}:[0-5]\d", hours or "") or hours == "00:00":
            problems.append("hours must be HH:MM and more than 00:00")
        team, tag = r.get("team", ""), r.get("tag", "")
        if "team" in fields and team not in teams:
            problems.append(f"unknown team '{team}'")
        elif "tag" in fields and not tag:
            problems.append("tag is empty")
        elif "tag" in fields and "team" in fields and tag not in teams[team]:
            problems.append(f"tag '{tag}' is not allowed for {team}")
        elif "tag" in fields and tag not in tags:
            problems.append(f"tag '{tag}' is not in teams.json")
        desc = (r.get("description") or "").strip()
        if not desc:
            problems.append("description is empty")
        elif limit and len(desc) > limit:
            problems.append(f"description is {len(desc)} characters; your portal allows {limit}")
        if "\n" in desc or "\r" in desc:
            problems.append("description has a line break; keep it on one line")
        errors += [f"row {n + 1}: {p}" for p in problems]
    return errors


# ---------- export ----------

def _decimal_hours(hhmm):
    h, m = hhmm.split(":")
    return f"{(int(h) * 60 + int(m)) / 60:.2f}".rstrip("0").rstrip(".")


def csv_row(row, profile):
    """One CSV row in the portal's columns, order and formats."""
    out = {}
    for c in profile["columns"]:
        if "value" in c:
            out[c["header"]] = c["value"]
            continue
        value = (row.get(c["field"]) or "").strip()
        if c["field"] == "date" and value:
            value = Date.fromisoformat(value).strftime(c.get("format", "%Y-%m-%d"))
        elif c["field"] == "hours" and value and c.get("format") == "decimal":
            value = _decimal_hours(value)
        out[c["header"]] = value
    return out


def write_export(rows, out_dir, ledger_path, now, profile):
    """Write the CSV the portal imports, and add the rows to the ledger.

    The ledger keeps its own columns whatever the portal's are, so duplicate checks survive
    a change of format. It is copied to exported.backup.csv first.

    Both are written or neither: the CSV only gets its name once the ledger has the rows, and
    recover_export undoes an export that didn't get that far, even one whose process was killed.
    """
    ledger_path = Path(ledger_path)
    backup_ledger(ledger_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dates = sorted(r["date"] for r in rows)
    base = f"{dates[0]}_to_{dates[-1]}"
    path, n = out_dir / f"{base}.csv", 1
    while path.exists():
        n += 1
        path = out_dir / f"{base}-{n}.csv"
    unfinished = out_dir / f".{path.name}.tmp"
    size = ledger_path.stat().st_size if ledger_path.exists() else None
    try:
        write_json(out_dir / UNFINISHED_EXPORT, {"csv": path.name, "ledger_size": size})
        with unfinished.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=[c["header"] for c in profile["columns"]])
            w.writeheader()
            w.writerows(csv_row(r, profile) for r in rows)
        _append_to_ledger(ledger_path, rows, now)
        os.replace(unfinished, path)
        (out_dir / UNFINISHED_EXPORT).unlink()
    except BaseException:
        recover_export(out_dir, ledger_path)
        raise
    return path


UNFINISHED_EXPORT = ".export.json"  # in out/ only while an export runs


def recover_export(out_dir, ledger_path):
    """Finish or undo an export that stopped partway. Returns what happened, or None.

    The CSV's rename is the point of no return: before it, the rows come out of the ledger
    again; after it, both files are complete.
    """
    note, ledger_path = Path(out_dir) / UNFINISHED_EXPORT, Path(ledger_path)
    if not note.exists():
        return None
    try:
        started = read_json(note)
        path, size = note.with_name(started["csv"]), started["ledger_size"]
    except (DataError, KeyError, TypeError):  # stopped while writing the note: nothing else had begun
        note.unlink()
        return None
    if path.exists():
        note.unlink()
        return f"an earlier export was interrupted, but it is complete: {path}"
    if size is None:
        ledger_path.unlink(missing_ok=True)
    elif ledger_path.exists() and ledger_path.stat().st_size > size:
        os.truncate(ledger_path, size)
    path.with_name(f".{path.name}.tmp").unlink(missing_ok=True)
    note.unlink()
    return "an earlier export was interrupted and has been undone: finalize its draft again"


def _append_to_ledger(path, rows, now):
    new_file = not path.exists() or path.stat().st_size == 0
    needs_newline = not new_file and path.read_bytes()[-1:] not in (b"\n", b"\r")
    stamp = now.isoformat(timespec="seconds")
    with path.open("a", newline="", encoding="utf-8") as f:
        if needs_newline:
            f.write("\n")
        w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS)
        if new_file:
            w.writeheader()
        w.writerows({**{ROW_TO_CSV[k]: (r.get(k) or "").strip() for k in ROW_TO_CSV}, "ExportedAt": stamp}
                    for r in rows)


# ---------- Claude Code sessions ----------

def _local(ts):
    from datetime import datetime
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()


def _local_date(ts):
    return _local(ts).date().isoformat()


def _local_time(ts):
    """'YYYY-MM-DD HH:MM' in local time, 24-hour."""
    return _local(ts).strftime("%Y-%m-%d %H:%M")


def _prompt_text(message):
    content = (message or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def sessions(start, end, root=None, exclude=(), max_prompts=15):
    """Claude Code sessions with a human prompt whose local date is in [start, end].

    Times are local 'YYYY-MM-DD HH:MM'; each prompt carries its own time, so a long
    task can be split where the work in a session changed topic.
    """
    root = Path(root or Path.home() / ".claude" / "projects").expanduser()
    found = []
    for f in sorted(root.glob("*/*.jsonl")):
        title, info, prompts, stamps = "", {}, [], []
        with f.open(encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if d.get("type") in ("custom-title", "ai-title"):
                    title = d.get("customTitle") or d.get("aiTitle") or title
                if d.get("type") != "user" or (d.get("origin") or {}).get("kind") != "human":
                    continue
                ts = d.get("timestamp")
                if not ts or not (start <= _local_date(ts) <= end):
                    continue
                text = _prompt_text(d.get("message")).strip()
                if not text:
                    continue
                if any(x in d.get("cwd", "") for x in exclude):
                    break
                info = info or {"session_id": d.get("sessionId", f.stem),
                                "cwd": d.get("cwd", ""), "branch": d.get("gitBranch", "")}
                prompts.append({"at": _local_time(ts), "text": text[:300]})
                stamps.append(ts)
        if prompts:
            found.append({**info, "title": title, "first": _local_time(min(stamps)),
                          "last": _local_time(max(stamps)), "prompt_count": len(prompts),
                          "prompts": prompts[:max_prompts]})
    return sorted(found, key=lambda s: s["first"])



# ---------- review page ----------

def _sum_hours(values):
    total = 0
    for v in values:
        if re.fullmatch(r"\d{2}:\d{2}", v or ""):
            h, m = v.split(":")
            total += int(h) * 60 + int(m)
    return f"{total // 60:02d}:{total % 60:02d}"


def clean_rows(rows):
    """The page's rows with only the fields a draft keeps."""
    clean = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        c = {k: str(r.get(k) or "").strip() for k in list(ROW_TO_CSV) + ["note", "original", "span"]}
        c["warnings"] = [str(w) for w in r.get("warnings") or []]
        for flag in ("calendar", "remember"):
            if r.get(flag):
                c[flag] = True
        # Set by the page once a row's hours change: the notes' time, to go back to.
        for key in ("notesSpan", "notesHours"):
            if r.get(key):
                c[key] = str(r[key]).strip()
        clean.append(c)
    return clean


def load_draft(path):
    """The draft, checked for shape: Claude edits it by hand after a send-back."""
    path = Path(path)
    draft = read_json(path)
    if not isinstance(draft, dict) or not isinstance(draft.get("rows"), list) \
            or not all(isinstance(r, dict) for r in draft["rows"]):
        raise DataError(f"{path.name}: must be an object with a list of rows")
    return draft


def save_draft(draft_path, rows, feedback=""):
    """Write the page's rows (and any general feedback for Claude) back to the draft.

    "saved" marks it as holding the person's edits, so `compute` won't replace it unasked.
    """
    clean = clean_rows(rows)
    draft = {"saved": True, "rows": clean}
    if str(feedback or "").strip():
        draft["feedback"] = str(feedback).strip()
    write_json(draft_path, draft)
    return clean


def clear_drafts(draft_path, out_dir, rows):
    """After an export, delete the working files it came from: the draft, and the tasks file of
    the same name (draft-nov.json and tasks-nov.json). Other drafts in out/ stay.

    The finalized rows stay in out/last-export.json (replaced each time), for corrections:
    they hold what the CSV drops, such as clock times. That file is written first, so a
    failure never loses them. A draft kept outside out/ is someone else's: nothing is cleared.
    """
    out_dir = Path(out_dir)
    if Path(draft_path).resolve().parent != out_dir.resolve():
        return
    write_json(out_dir / "last-export.json", {"rows": clean_rows(rows)})
    name = Path(draft_path).name
    (out_dir / name).unlink(missing_ok=True)
    if name.startswith("draft"):
        (out_dir / name.replace("draft", "tasks", 1)).unlink(missing_ok=True)


DOWNLOAD_NAME = "work-logs.csv"


def copy_to_downloads(csv_path, downloads):
    """Replace <downloads>/work-logs.csv with the export, for dragging into the portal.

    Only this one file name is ever written, so nothing else in the folder is touched.
    Returns the copy's path, or None when the folder doesn't exist.
    """
    folder = Path(downloads).expanduser()
    if not folder.is_dir():
        return None
    dest = folder / DOWNLOAD_NAME
    tmp = folder / f".{DOWNLOAD_NAME}.tmp"
    shutil.copyfile(csv_path, tmp)
    # Delete the old copy first, so the new one is a new file: Finder then gives it a fresh
    # "Date Added" and lists it first. The rename means Finder never sees a half-written file.
    dest.unlink(missing_ok=True)
    os.replace(tmp, dest)
    return dest


def make_server(draft_path, root, port=0, downloads=None):
    """Local review server.

    /api/save rewrites the draft and keeps the review open. server.result is set once
    the user finalizes, cancels, or sends the draft back to Claude with notes.
    """
    import socket
    from datetime import datetime
    from http.server import BaseHTTPRequestHandler, HTTPServer

    root = Path(root)
    profile = load_profile(root / "profile.json")
    teams, colors = load_teams(root / "teams.json"), load_colors(root / "teams.json")
    tags = offered_tags(root / "teams.json", profile)
    fields = mapped(profile)

    def remember(rows):
        """Save the ticked choices. They matter less than the save or export they came with."""
        try:
            remember_rules(root / "rules.json", rows)
        except (DataError, OSError) as e:
            print(f"could not save what to remember: {e}", file=sys.stderr)

    class Handler(BaseHTTPRequestHandler):
        timeout = 1  # seconds; browsers open spare connections, and requests are served one by one

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _answer(self, handle):
            # Another site can point its own name at this address, but not change the Host header.
            hosts = [f"{name}:{server.server_address[1]}" for name in ("127.0.0.1", "localhost")]
            if self.headers.get("Host") not in hosts:
                return self._send(403, {"errors": ["bad host"]})
            origin = self.headers.get("Origin")
            if origin and origin not in [f"http://{h}" for h in hosts]:
                return self._send(403, {"errors": ["bad origin"]})
            try:
                handle()
            except DataError as e:
                self._send(500, {"errors": e.problems})
            except (ConnectionError, socket.timeout):
                raise  # the browser is gone; there is no one to answer
            except OSError as e:
                self._send(500, {"errors": [str(e)]})

        def do_GET(self):
            self._answer(self._get)

        def do_POST(self):
            self._answer(self._post)

        def _get(self):
            if self.path == "/":
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if self.path == "/api/state":
                ledger = load_ledger(root / "exported.csv")
                by_date = {}
                for r in ledger:
                    by_date.setdefault(r["Date"], []).append(r["Hours"])
                draft = load_draft(draft_path)
                return self._send(200, {
                    "rows": draft["rows"],
                    "feedback": draft.get("feedback", ""),
                    "teams": teams,
                    "tags": tags,
                    "colors": colors,
                    "limits": profile["limits"],
                    "day_hours": profile["day_hours"],
                    "fields": {"team": "team" in fields, "tag": "tag" in fields},
                    "downloads": bool(downloads),
                    "exported_dates": {k: _sum_hours(v) for k, v in sorted(by_date.items())},
                    "done": server.result is not None})
            self._send(404, {"error": "not found"})

        def _post(self):
            if server.result is not None:
                return self._send(409, {"errors": ["this review is already closed"]})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(min(length, 2_000_000)) or b"{}")
            except ValueError:
                return self._send(400, {"errors": ["invalid JSON"]})
            if self.path == "/api/cancel":
                server.result = ("CANCELLED",)
                return self._send(200, {"ok": True})
            if self.path in ("/api/save", "/api/send-back"):
                feedback = str(body.get("feedback") or "").strip()
                if self.path == "/api/send-back" and not feedback and not any(
                        isinstance(r, dict) and str(r.get("note") or "").strip()
                        for r in body.get("rows") or []):
                    return self._send(400, {"errors": ["write a row note or general feedback first"]})
                rows = save_draft(draft_path, body.get("rows") or [], feedback)
                remember(rows)
                if self.path == "/api/send-back":
                    server.result = ("REVISE", str(draft_path),
                                     sum(1 for r in rows if r["note"])) + (("feedback",) if feedback else ())
                return self._send(200, {"ok": True, "path": str(draft_path)})
            if self.path != "/api/finalize":
                return self._send(404, {"errors": ["not found"]})
            rows = [{k: str(r.get(k, "")).strip() for k in ROW_TO_CSV}
                    for r in body.get("rows") or []]
            if not rows:
                return self._send(400, {"errors": ["no rows to export"]})
            with ledger_lock(root):
                refused = self._export(rows)
            if refused:
                return self._send(*refused)
            path = server.result[1]
            remember(body["rows"])
            try:
                clear_drafts(draft_path, root / "out", body["rows"])
            except OSError as e:  # the export itself is done; only the tidying up failed
                print(f"could not clear the old drafts: {e}", file=sys.stderr)
            copy = None
            if downloads:
                try:
                    copy = copy_to_downloads(path, downloads)
                except OSError as e:  # the export itself is done; only the convenience copy failed
                    print(f"could not copy the CSV to {downloads}: {e}", file=sys.stderr)
            server.copy = copy
            self._send(200, {"path": str(path), "count": len(rows),
                             "copy": str(copy) if copy else None})

        def _export(self, rows):
            """Check the rows and export them. Returns an error answer, or None when it is done."""
            recovered = recover_export(root / "out", root / "exported.csv")
            if recovered:
                print(recovered, file=sys.stderr)
            errors = validate(rows, teams, profile, tags)
            done = {row_key(r) for r in load_ledger(root / "exported.csv")}
            errors += [f"row {n + 1}: already exported" for n, r in enumerate(rows)
                       if row_key(r) in done]
            keys = [row_key(r) for r in rows]
            errors += [f"row {n + 1}: duplicate of an earlier row" for n, k in enumerate(keys)
                       if k in keys[:n]]
            if errors:
                return 400, {"errors": errors}
            server.exporting = True  # a newer review waits for this one to finish
            try:
                path = write_export(rows, root / "out", root / "exported.csv", datetime.now(), profile)
                server.result = ("EXPORTED", str(path), len(rows))
            except OSError as e:
                return 500, {"errors": [f"nothing was exported: {e}"]}
            finally:
                server.exporting = False

    # Single-threaded on purpose: requests run one at a time (ledger_lock covers other reviews),
    # and handle_request() returns only after the response is sent.
    server = HTTPServer(("127.0.0.1", port), Handler)
    server.result = None
    server.copy = None
    server.exporting = server.replaced = False
    return server


REVIEW_PORT = 8765  # one address for the review page, so the tab and its settings carry over
PORT_TRIES = 20  # ports tried after REVIEW_PORT, one by one, before giving up


def _run(cmd):
    import subprocess
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _review_record(root):
    return Path(root) / "out" / "review.json"


def stale_review(root):
    """(pid, port) of an earlier review of this data folder that is still open, else None.

    Each review records itself in out/review.json, so it is found even after a plugin update
    moved the script. A record can outlive its process, whose pid may now be another
    program's: lsof must show that pid listening on that port, and ps that it is a review.
    """
    try:
        record = read_json(_review_record(root))
        pid, port = int(record["pid"]), int(record["port"])
    except (DataError, KeyError, TypeError, ValueError):
        return None
    if pid == os.getpid():
        return None
    if str(pid) not in _run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"]).split():
        return None
    command = _run(["ps", "-o", "command=", "-p", str(pid)])
    return (pid, port) if "worklog.py" in command and " review" in command else None


def _stop(pid, port):
    """Ask a stale review to exit, and wait up to 5 s for its port to free up."""
    import signal
    import socket
    import time
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return
            except OSError:
                time.sleep(0.1)


def open_review_server(draft_path, root, port=REVIEW_PORT, downloads=None):
    """The review server on `port`.

    An earlier review of the same folder is stopped first, whichever port it is on.
    If another program holds it, the next ports are tried in order (port + 1, port + 2, ...).
    """
    if not port:
        return make_server(draft_path, root, 0, downloads)
    stale = stale_review(root)
    if stale:
        print(f"stopping the earlier review (pid {stale[0]}, port {stale[1]})", file=sys.stderr)
        _stop(*stale)
    for p in range(port, port + PORT_TRIES + 1):
        try:
            server = make_server(draft_path, root, p, downloads)
        except OSError:
            continue
        if p != port:
            print(f"port {port} is busy with another program; using {p}", file=sys.stderr)
        return server
    raise OSError(f"ports {port}-{port + PORT_TRIES} are all busy")


def cmd_review(args):
    import signal
    require_usable(args.root)
    load_draft(args.draft)
    downloads = args.downloads
    if downloads is None:
        downloads = load_profile(args.root / "profile.json")["downloads"]
    server = open_review_server(args.draft, args.root, args.port, downloads or None)

    def replaced(*_):  # a newer review of this folder took over the port
        server.replaced = True
        if not server.exporting and server.result is None:  # never cut an export short
            raise SystemExit

    signal.signal(signal.SIGTERM, replaced)
    record = _review_record(args.root)
    record.parent.mkdir(exist_ok=True)
    write_json(record, {"pid": os.getpid(), "port": server.server_address[1]})
    print(f"REVIEW_URL http://127.0.0.1:{server.server_address[1]}/", flush=True)
    try:
        while server.result is None and not server.replaced:
            server.handle_request()
    except SystemExit:
        pass
    finally:
        server.server_close()
        try:
            if read_json(record).get("pid") == os.getpid():
                record.unlink()
        except (DataError, OSError, AttributeError):
            pass  # already gone, or a newer review's
    server.result = server.result or ("CANCELLED", "replaced by a newer review")
    print(" ".join(str(x) for x in server.result), flush=True)
    if server.copy:
        print(f"COPIED {server.copy}", flush=True)
    return 0 if server.result[0] in ("EXPORTED", "REVISE") else 1


# ---------- pull request reviews ----------

REVIEWS_QUERY = """
query($q: String!, $login: String!, $after: String) {
  search(query: $q, type: ISSUE, first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { number title url author { login } repository { nameWithOwner }
      id reviews(last: 100, author: $login) { ...Reviews } } }
  }
}
fragment Reviews on PullRequestReviewConnection {
  pageInfo { hasPreviousPage startCursor } nodes { submittedAt state }
}"""

EARLIER_REVIEWS_QUERY = """
query($id: ID!, $login: String!, $before: String!) {
  node(id: $id) { ... on PullRequest { reviews(last: 100, before: $before, author: $login) { ...Reviews } } }
}
fragment Reviews on PullRequestReviewConnection {
  pageInfo { hasPreviousPage startCursor } nodes { submittedAt state }
}"""


def _gh(args):
    """Run the GitHub CLI and return what it printed, read as JSON."""
    import subprocess
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise DataError("the GitHub CLI (gh) isn't installed: skip pull request reviews")
    except subprocess.TimeoutExpired:
        raise DataError("GitHub didn't answer within a minute: try again, or skip pull request reviews")
    if r.returncode:
        said = (r.stderr or r.stdout).strip().splitlines()
        raise DataError(f"gh failed: {said[-1] if said else f'exit code {r.returncode}'} "
                        "(`gh auth login` signs in)")
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        raise DataError("gh answered with something that isn't JSON")


def pr_reviews(start, end, gh=_gh):
    """Other people's pull requests the user reviewed from START to END, by local day.

    One item per day and pull request, with the local times of each review submitted that day.
    Reviews of the user's own pull requests (replies to comments, say) are left out.
    """
    from datetime import datetime, timezone
    first, last = Date.fromisoformat(start), Date.fromisoformat(end)
    begin = datetime(first.year, first.month, first.day).astimezone()
    stop = datetime.combine(last + timedelta(1), datetime.min.time()).astimezone()
    login = gh(["api", "user"])["login"]
    # A review in the range means the pull request was updated then or later.
    query = f"is:pr reviewed-by:{login} -author:{login} updated:>={begin.astimezone(timezone.utc).date()}"
    found, after = {}, None
    while True:
        args = ["api", "graphql", "-f", f"query={REVIEWS_QUERY}", "-f", f"q={query}", "-f", f"login={login}"]
        if after:
            args += ["-f", f"after={after}"]
        page = gh(args)["data"]["search"]
        for p in page["nodes"]:
            if not p:
                continue
            # Reviews come newest last, a hundred at a time: read back until the range starts.
            batch, submitted = p["reviews"], []
            while True:
                submitted = batch["nodes"] + submitted
                times = [r["submittedAt"] for r in batch["nodes"] if r.get("submittedAt")]
                if not batch["pageInfo"]["hasPreviousPage"] or (times and _local(min(times)) < begin):
                    break
                batch = gh(["api", "graphql", "-f", f"query={EARLIER_REVIEWS_QUERY}", "-f", f"id={p['id']}",
                            "-f", f"login={login}", "-f", f"before={batch['pageInfo']['startCursor']}"]
                           )["data"]["node"]["reviews"]
            for review in submitted:
                if not review.get("submittedAt"):
                    continue  # still pending
                at = _local(review["submittedAt"])
                if not begin <= at < stop:
                    continue
                day = at.date().isoformat()
                item = found.setdefault((day, p["url"]), {
                    "date": day, "at": [], "pr": f"{p['repository']['nameWithOwner']}#{p['number']}",
                    "title": p["title"], "url": p["url"], "author": (p.get("author") or {}).get("login"),
                    "states": []})
                item["at"].append(at.strftime("%H:%M"))
                item["states"].append(review["state"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    for item in found.values():
        pairs = sorted(zip(item["at"], item["states"]))
        item["at"], item["states"] = [a for a, _ in pairs], [s for _, s in pairs]
    return sorted(found.values(), key=lambda x: (x["date"], x["at"][0]))


# ---------- CLI ----------

def _print_rows(rows):
    for r in rows:
        warn = f"  ⚠ {'; '.join(r['warnings'])}" if r.get("warnings") else ""
        print(f"{r['date']}  {r['hours'] or '--:--'}  {r['team']} / {r['tag']}  {r['description']}{warn}")


def cmd_compute(args):
    root = args.root
    # Under the lock, an export that started after main() looked is finished or undone first,
    # so the record read below matches what was really exported.
    with ledger_lock(root) if root.is_dir() else contextlib.nullcontext():
        recovered = recover_export(root / "out", root / "exported.csv")
        if recovered:
            print(recovered, file=sys.stderr)
        _compute(args, root)


def _compute(args, root):
    require_usable(root)
    if not args.force and Path(args.output).exists() and load_draft(args.output).get("saved"):
        raise DataError(f"{args.output} holds edits saved on the review page: reopen it with `review`, "
                        "or replace it with --force")
    profile = load_profile(root / "profile.json")
    teams = load_teams(root / "teams.json")
    rows = compute(load_tasks(args.tasks), load_rules(root / "rules.json"), profile)
    ledger = load_ledger(root / "exported.csv")
    new = filter_new(rows, ledger)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, {"rows": new})
    _print_rows(new)
    for e in validate(new, teams, profile, offered_tags(root / "teams.json", profile)):
        if "hours must be" not in e:  # blank hours already show as "no time recorded"
            print(f"  needs fixing on the page: {e}")
    print(f"{len(new)} rows drafted, {len(rows) - len(new)} already exported → {args.output}")
    # A row reworded on the page before its export doesn't match its notes any more.
    dates, drafted = {r["date"] for r in new}, {row_key(r) for r in rows}
    others = [r for r in ledger if r["Date"] in dates and row_key(r) not in drafted]
    if others:
        print("Already exported on these dates, worded differently; none of them may be drafted again:")
        _print_ledger(others)


def _print_ledger(rows):
    for r in rows:
        print(f"  {r['Date']}  {r['Hours']}  {r['Team']} / {r['Tag']}  {r['Description']}")


def cmd_forget(args):
    ledger = args.root / "exported.csv"
    try:
        gone = forget(ledger, args.date, args.description)
    except OSError as e:
        raise DataError(f"can't change {ledger}: {e.strerror}")
    if gone:
        print("Removed from exported.csv (the version before is in exported.backup.csv):")
        _print_ledger(gone)
        return 0
    print(f"No exported row on {args.date} has that description. That day has:")
    _print_ledger(r for r in load_ledger(ledger) if r["Date"] == args.date)
    return 1


def cmd_init(args):
    print("\n".join(init(args.root, args.source)))


def cmd_check(args):
    problems = check(args.root, args.sample)
    print("\n".join(problems) or "OK")
    return 1 if problems else 0


def cmd_reviews(args):
    for day in (args.start, args.end):
        if not _iso_date(day):
            raise DataError(f"'{day}' isn't a date: use YYYY-MM-DD")
    print(json.dumps(pr_reviews(args.start, args.end), indent=2, ensure_ascii=False))


def cmd_sessions(args):
    print(json.dumps(sessions(args.start, args.end, args.projects, args.exclude,
                              args.max_prompts), indent=2))


def main(argv=None):
    import argparse
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a terminal that can't show a character
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", help="your data folder (default: $WORKLOG_HOME, else ~/.worklog)")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init", help="create your data folder; never overwrites a file")
    i.add_argument("--from", dest="source", metavar="FOLDER", help="start from a shared profile folder")
    i.set_defaults(func=cmd_init)
    k = sub.add_parser("check", help="say what to fix in your data files")
    k.add_argument("--sample", metavar="FILE", help="also compare the columns with a CSV your portal accepts")
    k.set_defaults(func=cmd_check)
    c = sub.add_parser("compute", help="tasks JSON → draft rows")
    c.add_argument("tasks")
    c.add_argument("-o", "--output", help="default: out/draft.json in your data folder")
    c.add_argument("--force", action="store_true", help="replace a draft that holds saved edits")
    c.set_defaults(func=cmd_compute)
    f = sub.add_parser("forget", help="take a row out of exported.csv, so it can be exported again")
    f.add_argument("date", help="YYYY-MM-DD")
    f.add_argument("description", help="the row's full description")
    f.set_defaults(func=cmd_forget)
    s = sub.add_parser("sessions", help="list Claude Code sessions between two dates")
    s.add_argument("start")
    s.add_argument("end")
    s.add_argument("--projects", default=None, help="transcripts folder (default ~/.claude/projects)")
    s.add_argument("--exclude", action="append", default=[],
                   help="skip sessions whose folder contains this text (repeatable)")
    s.add_argument("--max-prompts", type=int, default=15)
    s.set_defaults(func=cmd_sessions)
    v = sub.add_parser("reviews", help="list other people's pull requests you reviewed between two dates")
    v.add_argument("start")
    v.add_argument("end")
    v.set_defaults(func=cmd_reviews)
    r = sub.add_parser("review", help="open the review page for a draft")
    r.add_argument("draft", nargs="?", help="default: out/draft.json in your data folder")
    r.add_argument("--port", type=int, default=REVIEW_PORT,
                   help=f"default {REVIEW_PORT}; replaces an earlier review of this folder there, "
                        "else tries the next ports")
    r.add_argument("--downloads",
                   help=f"also put the export here as {DOWNLOAD_NAME}, replacing the last one "
                        "(default: the profile's downloads; '' to skip)")
    r.set_defaults(func=cmd_review)
    args = p.parse_args(argv)
    args.root = data_root(args.root)
    for name in ("output", "draft"):
        if getattr(args, name, "") is None:
            setattr(args, name, str(args.root / "out" / "draft.json"))
    try:
        if (args.root / "out" / UNFINISHED_EXPORT).exists():
            with ledger_lock(args.root):  # waits for an export that is still running
                recovered = recover_export(args.root / "out", args.root / "exported.csv")
            if recovered:
                print(recovered, file=sys.stderr)
        return args.func(args)
    except DataError as e:
        for problem in e.problems:
            print(problem, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
