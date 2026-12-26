"""Personal deadline and workload planner. Uses only Python's standard library."""
import argparse
import csv
import os
import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    course TEXT NOT NULL CHECK(length(course) BETWEEN 1 AND 80),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),
    due TEXT NOT NULL,
    minutes INTEGER NOT NULL CHECK(minutes BETWEEN 1 AND 10080),
    done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0, 1))
);
CREATE INDEX IF NOT EXISTS tasks_done_due ON tasks(done, due, id);
"""

def open_db(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA)
    except sqlite3.Error:
        db.close()
        raise
    return db

def bounded_text(maximum):
    def clean(value):
        text = " ".join(value.split())
        if not 1 <= len(text) <= maximum:
            raise argparse.ArgumentTypeError(f"must be 1–{maximum} characters")
        return text
    return clean

def iso_date(value):
    try:
        if not len(value) == 10 or value[4] != "-" or value[7] != "-":
            raise ValueError()
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use a real date in YYYY-MM-DD format") from exc

def positive_int(maximum):
    def number(value):
        try:
            result = int(value)
            if 1 <= result <= maximum:
                return result
        except ValueError:
            pass
        raise argparse.ArgumentTypeError(f"must be an integer from 1 to {maximum}")
    return number

def add_task(db, course, title, due, minutes):
    with db:
        row = db.execute(
            "INSERT INTO tasks(course, title, due, minutes) VALUES (?, ?, ?, ?)",
            (course, title, due.isoformat(), minutes),
        )
    return row.lastrowid

def edit_task(db, task_id, *, course=None, title=None, due=None, minutes=None):
    """Update only the supplied fields without changing ID or completion."""
    if all(value is None for value in (course, title, due, minutes)):
        raise ValueError("provide at least one field to edit")
    with db:
        result = db.execute(
            """UPDATE tasks SET course=COALESCE(?, course), title=COALESCE(?, title),
               due=COALESCE(?, due), minutes=COALESCE(?, minutes) WHERE id=?""",
            (course, title, due.isoformat() if due is not None else None, minutes, task_id),
        )
        return result.rowcount == 1


def complete(db, task_id, done):
    with db:
        return db.execute("UPDATE tasks SET done=? WHERE id=?", (int(done), task_id)).rowcount == 1

def rows(db, include_done=False, course=None):
    filters, values = [], []
    if not include_done:
        filters.append("done=0")
    if course:
        filters.append("lower(course)=lower(?)")
        values.append(course)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    return db.execute("SELECT * FROM tasks" + where + " ORDER BY due, id", values).fetchall()

def plan(tasks, today, days, daily_capacity):
    """Return overdue tasks and a days-long workload, without hiding empty days."""
    by_day = {today + timedelta(days=offset): [] for offset in range(days)}
    overdue = []
    for task in tasks:
        due = date.fromisoformat(task["due"])
        if due < today:
            overdue.append(task)
        elif due in by_day:
            by_day[due].append(task)
    buckets = []
    for day, work in by_day.items():
        total = sum(task["minutes"] for task in work)
        buckets.append((day, work, total, max(0, total - daily_capacity)))
    return overdue, buckets


def workload_summary(tasks, start, end):
    """Summarize unfinished estimates due in an inclusive date range."""
    overdue = (0, 0)
    upcoming = (0, 0)
    courses = {}
    for task in tasks:
        if task["done"]:
            continue
        due = date.fromisoformat(task["due"])
        minutes = task["minutes"]
        if due < start:
            overdue = overdue[0] + 1, overdue[1] + minutes
        elif due <= end:
            upcoming = upcoming[0] + 1, upcoming[1] + minutes
            course = task["course"]
            count, total, next_due = courses.get(course, (0, 0, due))
            courses[course] = count + 1, total + minutes, min(due, next_due)
    ranked = sorted(courses.items(), key=lambda item: (-item[1][1], item[0].casefold(), item[0]))
    return overdue, upcoming, ranked


def show_summary(tasks, start, end):
    overdue, upcoming, ranked = workload_summary(tasks, start, end)
    print(f"Work due {start} through {end}: {upcoming[0]} task(s), {upcoming[1]} min")
    print(f"Already overdue: {overdue[0]} task(s), {overdue[1]} min (not included above)")
    if not ranked:
        print("No unfinished deadlines in this window.")
    for course, (count, total, next_due) in ranked:
        print(f"  {course}: {count} task(s), {total} min | next due {next_due}")


def read_window_tasks(path, end):
    """Read existing deadlines without creating or updating the database."""
    path = path.expanduser().resolve()
    if not path.exists():
        return []
    uri = path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        return db.execute(
            "SELECT id, course, title, due, minutes, done FROM tasks WHERE done=0 AND due<=?",
            (end.isoformat(),),
        ).fetchall()


def schedule(tasks, today, days, capacity, overrides=None, weekdays=None, strategy='late'):
    """Suggest work within capacity and on or before each deadline.

    Earlier deadlines get priority; ties use task ID. The default fills
    later days first; the early strategy fills earlier days first to leave
    more time for revision before a deadline.
    Date-specific capacity overrides take precedence over weekday settings,
    which take precedence over the default daily capacity. No database changes.
    """
    if strategy not in ("late", "early"):
        raise ValueError("strategy must be late or early")
    if days < 1 or capacity < 0:
        raise ValueError("use at least one day and non-negative capacity")
    if days - 1 > (date.max - today).days:
        raise ValueError("planning window extends past 9999-12-31")
    dates = [today + timedelta(days=i) for i in range(days)]
    overrides = overrides or {}
    if any(day < dates[0] or day > dates[-1] or minutes < 0
           for day, minutes in overrides.items()):
        raise ValueError("capacity overrides must be within the planning window")
    weekdays = weekdays or {}
    if any(type(day) is not int or not 0 <= day < 7 or minutes < 0
           for day, minutes in weekdays.items()):
        raise ValueError("weekday capacities require weekday indices 0–6 and non-negative minutes")
    limits = [overrides.get(day, weekdays.get(day.weekday(), capacity)) for day in dates]
    remaining = limits.copy()
    allocations = [[] for _ in dates]
    overdue, unplaced = [], []
    work = sorted((task for task in tasks if not task["done"]),
                  key=lambda task: (task["due"], task["id"]))
    for task in work:
        due = date.fromisoformat(task["due"])
        if due < today:
            overdue.append(task)
            continue
        if due > dates[-1]:
            continue
        left = task["minutes"]
        last = (due - today).days
        indices = range(last + 1) if strategy == "early" else range(last, -1, -1)
        for i in indices:
            if not left:
                break
            amount = min(left, remaining[i])
            if amount:
                allocations[i].append((task, amount))
                remaining[i] -= amount
                left -= amount
        if left:
            unplaced.append((task, left))
    return overdue, list(zip(dates, limits, allocations)), unplaced


def minutes_available(value):
    if value == "0":
        return 0
    return positive_int(1440)(value)


def capacity_override(value):
    day, sep, minutes = value.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD=MINUTES")
    return iso_date(day), minutes_available(minutes)


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def weekday_override(value):
    name, sep, minutes = value.partition("=")
    if not sep or name.lower() not in WEEKDAYS:
        raise argparse.ArgumentTypeError("use MON=MINUTES through SUN=MINUTES")
    return WEEKDAYS.index(name.lower()), minutes_available(minutes)


def show_schedule(tasks, today, days, capacity, overrides=None, weekdays=None, strategy="late"):
    overdue, buckets, unplaced = schedule(tasks, today, days, capacity, overrides, weekdays, strategy)
    if overdue:
        print(f"Already overdue ({len(overdue)}):")
        for task in overdue:
            print("  " + describe(task))
    for day, capacity, work in buckets:
        used = sum(minutes for _, minutes in work)
        print(f"{day}  {used}/{capacity} min")
        for task, minutes in work:
            print(f"  {minutes:>4} min  [{task['course']}] {task['title']} (due {task['due']}, #{task['id']})")
    if unplaced:
        print(f"Unscheduled before deadlines: {sum(minutes for _, minutes in unplaced)} min")
        for task, minutes in unplaced:
            print(f"  {minutes:>4} min  [{task['course']}] {task['title']} (due {task['due']}, #{task['id']})")
    else:
        print("No capacity shortfall for open deadlines in this window.")


def export_schedule_csv(overdue, buckets, unplaced, output):
    """Export a schedule, including free/blocked days and unscheduled work.

    Capacity appears once per day in its own row. Task minutes appear only in
    allocation, overdue, or shortfall rows so totals are not counted twice.
    """
    writer = csv.writer(output)
    writer.writerow(("status", "day", "capacity_minutes", "task_id", "course",
                     "title", "due", "minutes"))

    def task_row(status, task, minutes, day=""):
        writer.writerow((status, day, "", task["id"], csv_cell(task["course"]),
                         csv_cell(task["title"]), task["due"], minutes))

    for day, capacity, work in buckets:
        writer.writerow(("capacity", day.isoformat(), capacity, "", "", "", "", ""))
        for task, minutes in work:
            task_row("scheduled", task, minutes, day.isoformat())
    for task, minutes in unplaced:
        task_row("unscheduled", task, minutes)
    for task in overdue:
        task_row("overdue", task, task["minutes"])


def demo():
    """Run a fictional example; never read or write the user's database."""
    with closing(open_db(":memory:")) as db:
        add_task(db, "OS", "Paging lab", date(2027, 1, 10), 90)
        add_task(db, "DSA", "Arrays practice", date(2027, 1, 10), 45)
        tasks = rows(db)
        start = date(2027, 1, 9)
        print("Campus Planner demo | fictional data\n")
        show_summary(tasks, start, start + timedelta(days=1))
        print("\nWith time on both days:")
        show_schedule(tasks, start, 2, 120)
        print("\nStart early, with time on both days:")
        show_schedule(tasks, start, 2, 120, strategy="early")
        print("\nWith Jan 9 blocked:")
        show_schedule(tasks, start, 2, 120, {start: 0})


def backup_database(source, destination):
    """Publish a consistent copy without replacing an existing path."""
    source = source.expanduser().resolve()
    destination = destination.expanduser().absolute()
    if os.path.lexists(destination):
        raise FileExistsError(f"backup already exists: {destination}")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        # Fail clearly on the wrong database before creating any output.
        db.execute("SELECT id, course, title, due, minutes, done FROM tasks LIMIT 0")
        with TemporaryDirectory(prefix=".campus-planner-", dir=destination.parent) as temp:
            snapshot = Path(temp) / "snapshot.sqlite3"
            # VACUUM INTO takes a consistent SQLite snapshot even in WAL mode.
            db.execute("VACUUM INTO ?", (str(snapshot),))
            snapshot.chmod(0o600)
            # Publish the complete file atomically and fail if the path was
            # created after the earlier check (including a dangling symlink).
            os.link(snapshot, destination)
    return destination


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value

def export_csv(tasks, output):
    writer = csv.writer(output)
    writer.writerow(("id", "course", "title", "due", "minutes", "done"))
    for task in tasks:
        writer.writerow(csv_cell(task[key]) for key in ("id", "course", "title", "due", "minutes", "done"))

def describe(task):
    mark = "done" if task["done"] else "open"
    return f'#{task["id"]:>3} {task["due"]}  [{task["course"]}] {task["title"]} ({task["minutes"]} min, {mark})'

def parser():
    top = argparse.ArgumentParser(description=__doc__)
    top.add_argument("--db", type=Path, default=Path.home()/".campus-planner.sqlite3",
                     help="database file (default: ~/.campus-planner.sqlite3)")
    commands = top.add_subparsers(dest="command", required=True)
    new = commands.add_parser("add", help="record a deadline and time estimate")
    new.add_argument("--course", type=bounded_text(80), required=True)
    new.add_argument("--title", type=bounded_text(200), required=True)
    new.add_argument("--due", type=iso_date, required=True)
    new.add_argument("--minutes", type=positive_int(10080), required=True)
    edit = commands.add_parser("edit", help="revise an existing task without changing its status")
    edit.add_argument("id", type=positive_int(2**63-1))
    edit.add_argument("--course", type=bounded_text(80))
    edit.add_argument("--title", type=bounded_text(200))
    edit.add_argument("--due", type=iso_date)
    edit.add_argument("--minutes", type=positive_int(10080))
    listing = commands.add_parser("list", help="show tasks sorted by due date")
    listing.add_argument("--all", action="store_true", help="include completed tasks")
    listing.add_argument("--course", type=bounded_text(80))
    for cmd in ["done", "reopen"]:
        update = commands.add_parser(cmd, help="change a task's completion status")
        update.add_argument("id", type=positive_int(2**63-1))
    week = commands.add_parser("plan", help="find overdue tasks and days over your study capacity")
    week.add_argument("--days", type=positive_int(90), default=7)
    week.add_argument("--capacity", type=positive_int(1440), default=120, help="available minutes per day")
    week.add_argument("--today", type=iso_date, default=date.today(), help="override today for reproducible examples")
    summary = commands.add_parser("summary", help="see upcoming and overdue workload by course")
    summary.add_argument("--days", type=positive_int(90), default=7)
    summary.add_argument("--today", type=iso_date, default=date.today(), help="first date in the planning window")
    study = commands.add_parser("schedule", help="suggest study blocks before deadlines")
    study.add_argument("--days", type=positive_int(90), default=7)
    study.add_argument("--capacity", type=minutes_available, default=120, help="available minutes per day")
    study.add_argument("--today", type=iso_date, default=date.today(), help="first date in the planning window")
    study.add_argument("--on", action="append", type=capacity_override, default=[],
                       metavar="YYYY-MM-DD=MINUTES", help="override one date's capacity; repeat as needed")
    study.add_argument("--weekday", action="append", type=weekday_override, default=[],
                       metavar="MON=MINUTES", help="set recurring weekday capacity; repeat as needed")
    study.add_argument("--strategy", choices=("late", "early"), default="late",
                       help="fill days closer to deadlines (late) or start early")
    study.add_argument("--csv", action="store_true", help="write the schedule as CSV to standard output")
    commands.add_parser("demo", help="try a fictional scenario without opening your database")
    commands.add_parser("export", help="write all tasks as CSV to standard output")
    backup = commands.add_parser("backup", help="save a separate SQLite snapshot")
    backup.add_argument("destination", type=Path, help="new backup file (must not already exist)")
    return top

def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.command == "demo":
        demo()
        return 0
    if args.command == "backup":
        try:
            snapshot = backup_database(args.db, args.destination)
        except (OSError, sqlite3.Error) as exc:
            print(f"Cannot back up the planner database: {exc}", file=sys.stderr)
            return 1
        print(f"Saved backup to {snapshot}.")
        return 0
    if args.command == "edit" and all(
        value is None for value in (args.course, args.title, args.due, args.minutes)
    ):
        cli.error("edit needs at least one of --course, --title, --due, or --minutes")
    if args.command in ("plan", "schedule", "summary") and args.days - 1 > (date.max - args.today).days:
        cli.error("planning window extends past 9999-12-31")
    if args.command == "schedule":
        weekdays = dict(args.weekday)
        if len(weekdays) != len(args.weekday):
            cli.error("--weekday may only appear once for each weekday")
        overrides = dict(args.on)
        if len(overrides) != len(args.on):
            cli.error("--on may only appear once for each date")
        if any(not 0 <= (day - args.today).days < args.days for day in overrides):
            cli.error("--on dates must be within the planning window")
    try:
        if args.command == "summary":
            end = args.today + timedelta(days=args.days - 1)
            show_summary(read_window_tasks(args.db, end), args.today, end)
            return 0
        if args.command == "schedule":
            end = args.today + timedelta(days=args.days - 1)
            tasks = read_window_tasks(args.db, end)
            if args.csv:
                export_schedule_csv(*schedule(tasks, args.today, args.days, args.capacity,
                                              overrides, weekdays, args.strategy), sys.stdout)
            else:
                show_schedule(tasks, args.today, args.days, args.capacity,
                              overrides, weekdays, args.strategy)
            return 0
        with closing(open_db(args.db)) as db:
            if args.command == "add":
                print(f"Added task #{add_task(db, args.course, args.title, args.due, args.minutes)}.")
            elif args.command == "list":
                tasks = rows(db, args.all, args.course)
                print("\n".join(map(describe, tasks)) if tasks else "No matching tasks.")
            elif args.command == "edit":
                if not edit_task(db, args.id, course=args.course, title=args.title,
                                 due=args.due, minutes=args.minutes):
                    print(f"No task #{args.id}.", file=sys.stderr)
                    return 1
                print(f"Updated task #{args.id}.")
            elif args.command in ("done", "reopen"):
                if not complete(db, args.id, args.command == "done"):
                    print(f"No task #{args.id}.", file=sys.stderr)
                    return 1
                print(f"Updated task #{args.id}.")
            elif args.command == "plan":
                overdue, buckets = plan(rows(db), args.today, args.days, args.capacity)
                if overdue:
                    print(f"Overdue: {len(overdue)} task(s), {sum(task['minutes'] for task in overdue)} min")
                    for task in overdue:
                        print("  " + describe(task))
                for day, work, total, over in buckets:
                    warning = f"  OVER BY {over} min" if over else ""
                    print(f"{day}  {total}/{args.capacity} min  ({len(work)} tasks){warning}")
                    for task in work:
                        print("  " + describe(task))
            else:
                export_csv(rows(db, include_done=True), sys.stdout)
    except sqlite3.Error as exc:
        print(f"Cannot use the planner database: {exc}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
