# Campus Planner

**Turn crowded deadlines into a study plan you can actually fit into your week.** A local Python CLI. No accounts, network calls, or third-party packages.

## Try it without entering your data

Requires Python 3.10 or newer. In the repo directory:

```bash
python planner.py demo
```

The fictional demo schedules 135 minutes of work due Jan 10. With a 120-minute daily budget, it moves 15 minutes to Jan 9. Block Jan 9 and it reports a 15-minute shortfall instead of scheduling it after the deadline. The demo also shows the same work scheduled early. It never opens your personal database.

A sample day from the demo:

```text
2027-01-10  120/120 min
    90 min  [OS] Paging lab (due 2027-01-10, #1)
    30 min  [DSA] Arrays practice (due 2027-01-10, #2)
```

## Use your own deadlines

```bash
python planner.py add --course OS --title "Paging lab" --due 2027-01-10 --minutes 90
python planner.py add --course DSA --title "Arrays practice" --due 2027-01-10 --minutes 45
python planner.py summary --today 2027-01-09 --days 2
python planner.py schedule --today 2027-01-09 --days 2 --capacity 120
python planner.py schedule --today 2027-01-09 --days 2 --capacity 120 --on 2027-01-09=0
```

- **`summary`** shows unfinished workload by course, largest estimate first, with each course’s next due date. It covers today through the last day of the window (seven days by default). Overdue work is counted separately; completed tasks and later deadlines are excluded. It does not open the database for writing or create one if missing.
- **`schedule`** suggests minutes per task, not calendar appointments. Earlier deadlines get priority. Work is moved to earlier days only as needed, and can split across days. `--on DATE=MINUTES` overrides capacity for one date; repeat it for more dates. Use `--weekday MON=60` or `--weekday SUN=0` to repeat capacity every week within the planning window. Date-specific `--on` values override weekday settings, which override the default. Zero blocks a day. The defaults are seven days from today and 120 minutes/day.
- **`plan`** keeps the original deadline-load view. For the example above, `plan --today 2027-01-09 --days 2 --capacity 120` shows Jan 10 as 15 minutes over capacity.
- Already-overdue tasks stay on a separate list. The study schedule covers unfinished tasks **due within** its date range and never changes a deadline, marks a task done, or creates a missing database.

For example, set most days to 90 minutes, Saturdays to 180 minutes, Sundays to zero, and make Saturday Jan 16 an exception:

```bash
python planner.py schedule --today 2027-01-09 --days 14 --capacity 90 --weekday SAT=180 --weekday SUN=0 --on 2027-01-16=30
```

Weekday settings are per command, not stored in the database; week names are case-insensitive three-letter English abbreviations. Supply a setting only once per weekday.

### Start early or work closer to deadlines

The default `--strategy late` leaves early days free when possible. Choose `--strategy early` to fill available days from today, leaving later space for review. Both strategies prioritize earlier deadlines, preserve capacity limits and report work that cannot fit. Neither creates calendar appointments or reserves time automatically.

```bash
python planner.py schedule --today 2027-01-09 --days 2 --strategy early
python planner.py schedule --today 2027-01-09 --days 2 --strategy early --csv > study-plan.csv
```

Open the CSV in a spreadsheet to filter or sort your proposed study blocks. It has four row types in the `status` column:

- `capacity`: one row for each day, including empty or blocked days; `capacity_minutes` is the daily limit.
- `scheduled`: a suggested block on a particular day; `minutes` is the allocated time.
- `unscheduled`: minutes that could not fit before a task's deadline, without a planned day.
- `overdue`: the full estimate for an unfinished task that was already overdue, without a planned day.

Task minutes are counted once per block or remainder (capacity rows do not repeat them). Course and title cells beginning with spreadsheet formula markers are prefixed with an apostrophe. Keep exports private; they contain your task names. The shell controls overwriting when redirecting CSV output. These reports do not modify your database.

```bash
python planner.py list --course OS
python planner.py edit 1 --due 2027-01-11 --minutes 75
python planner.py done 1
python planner.py reopen 1
python planner.py export > tasks.csv
python -m unittest discover -s tests -v
```

Use the ID shown by `list` to edit a task when a due date or time estimate changes. Pass only the fields you want to change: `--course`, `--title`, `--due`, or `--minutes`. The ID and completion status stay the same. Run `schedule` again to recalculate the plan.

Records stay in `~/.campus-planner.sqlite3`. To use another file, put `--db PATH` before the command, e.g. `python planner.py --db class.sqlite3 list`. Don't commit personal databases or exported CSVs.

## Back up or move your tasks

```bash
python planner.py backup campus-backup.sqlite3
python planner.py --db campus-backup.sqlite3 list --all
```

The snapshot keeps task IDs, deadlines and completion status, without changing your current database or replacing an existing file. Copy it to your other computer and pass its path with `--db`. To keep the backup pristine, make a copy before editing tasks in it. Use a local folder on a filesystem that supports hard links; keep your backups private. The CSV export is for spreadsheets, not restoration.

See [CHANGELOG.md](CHANGELOG.md) for what's changed.
