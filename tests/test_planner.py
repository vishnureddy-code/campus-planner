import argparse
import csv
import io
import random
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from datetime import date, timedelta
from pathlib import Path

import planner


class PlannerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        self.db = planner.open_db(self.path)
        self.addCleanup(self.db.close)

    def add(self, course, title, due, minutes):
        return planner.add_task(self.db, course, title, date.fromisoformat(due), minutes)

    def test_backup_preserves_wal_tasks_and_is_independent(self):
        self.assertEqual(self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        ident = self.add("OS", "Ύλη", "2027-01-10", 50)
        self.assertTrue(planner.complete(self.db, ident, True))
        snapshot = self.path.with_name("copy with spaces.db")
        self.assertEqual(planner.backup_database(self.path, snapshot), snapshot)
        self.add("DB", "Later", "2027-01-11", 40)
        with closing(planner.open_db(snapshot)) as backup:
            saved = planner.rows(backup, include_done=True)
            self.assertEqual(
                [tuple(row) for row in saved],
                [(ident, "OS", "Ύλη", "2027-01-10", 50, 1)],
            )

    def test_backup_refuses_to_replace_existing_paths(self):
        target = self.path.with_name("existing")
        target.write_bytes(b"untouched")
        for output in (self.path, target):
            with self.subTest(output=output):
                with self.assertRaises(FileExistsError):
                    planner.backup_database(self.path, output)
        self.assertEqual(target.read_bytes(), b"untouched")

    def test_backup_missing_source_does_not_create_files(self):
        missing = self.path.with_name("missing")
        target = self.path.with_name("output")
        with self.assertRaises(sqlite3.Error):
            planner.backup_database(missing, target)
        self.assertFalse(missing.exists())
        self.assertFalse(target.exists())

    def test_backup_refuses_unrelated_database(self):
        other = self.path.with_name("other")
        with closing(sqlite3.connect(other)) as db:
            db.execute("CREATE TABLE unrelated (id INTEGER)")
        target = self.path.with_name("output")
        with self.assertRaises(sqlite3.Error):
            planner.backup_database(other, target)
        self.assertFalse(target.exists())

    def test_persistence_and_stable_order(self):
        expected = [
            self.add("OS", "Lab", "2027-01-11", 50),
            self.add("OS", "Quiz", "2027-01-10", 25),
            self.add("DSA", "Practice", "2027-01-10", 70),
        ]
        with closing(planner.open_db(self.path)) as reloaded:
            self.assertEqual([r["id"] for r in planner.rows(reloaded)], [expected[1], expected[2], expected[0]])

    def test_completion_and_reopen(self):
        task = self.add("OS", "Lab", "2027-01-10", 50)
        self.assertTrue(planner.complete(self.db, task, True))
        self.assertFalse(planner.rows(self.db))
        self.assertEqual(len(planner.rows(self.db, include_done=True)), 1)
        self.assertFalse(planner.complete(self.db, 1000, True))
        self.assertTrue(planner.complete(self.db, task, False))
        self.assertEqual(len(planner.rows(self.db, course="os")), 1)

    def test_plan_overdue_capacity_and_end_boundary(self):
        late = self.add("OS", "Old lab", "2027-01-09", 30)
        self.add("OS", "New lab", "2027-01-10", 90)
        self.add("DSA", "Practice", "2027-01-10", 45)
        completed = self.add("DSA", "Old quiz", "2027-01-09", 60)
        self.add("OS", "Later", "2027-01-12", 15)
        planner.complete(self.db, completed, True)
        overdue, plan = planner.plan(planner.rows(self.db), date(2027, 1, 10), 2, 120)
        self.assertEqual([r["id"] for r in overdue], [late])
        self.assertEqual([(total, over) for _, _, total, over in plan], [(135, 15), (0, 0)])

    def test_export_quotes_and_neutralizes_formula_prefix(self):
        self.add("Notes", '=HYPERLINK("example","text")', "2027-01-10", 15)
        output = io.StringIO()
        planner.export_csv(planner.rows(self.db), output)
        record = list(csv.DictReader(io.StringIO(output.getvalue())))[0]
        self.assertEqual(record["title"], '\'=HYPERLINK("example","text")')
        self.assertEqual(record["minutes"], "15")

    def test_date_validation(self):
        self.assertEqual(planner.iso_date("2028-02-29"), date(2028, 2, 29))
        for invalid in ("2027-02-29", "20270101", "2027-1-01"):
            with self.assertRaises(argparse.ArgumentTypeError):
                planner.iso_date(invalid)

    def test_cli_reports_missing_task(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(planner.main(["--db", str(self.path), "done", "123"]), 1)
        self.assertIn("No task #123", err.getvalue())

    def test_schedule_splits_without_exceeding_daily_capacity(self):
        first = self.add("OS", "Paging", "2027-01-10", 90)
        second = self.add("DSA", "Arrays", "2027-01-10", 45)
        overdue, days, unplaced = planner.schedule(planner.rows(self.db), date(2027, 1, 9), 2, 120)
        self.assertEqual(overdue, [])
        self.assertEqual(unplaced, [])
        self.assertEqual([[(row["id"], m) for row, m in work] for _, _, work in days],
                         [[(second, 15)], [(first, 90), (second, 30)]])

    def test_blocked_day_reports_shortfall_without_spilling_after_deadline(self):
        start = date(2027, 1, 9)
        task = self.add("OS", "Paging", "2027-01-10", 135)
        _, days, unplaced = planner.schedule(planner.rows(self.db), start, 3, 120, {start: 0})
        self.assertEqual([sum(m for _, m in work) for _, _, work in days], [0, 120, 0])
        self.assertEqual([(row["id"], m) for row, m in unplaced], [(task, 15)])

    def test_schedule_excludes_closed_and_future_work_and_flags_overdue(self):
        late = self.add("OS", "Late", "2027-01-08", 30)
        closed = self.add("OS", "Closed", "2027-01-09", 70)
        self.add("OS", "Future", "2027-01-11", 60)
        planner.complete(self.db, closed, True)
        overdue, daily, unplaced = planner.schedule(
            planner.rows(self.db, include_done=True), date(2027, 1, 9), 2, 0)
        self.assertEqual([task["id"] for task in overdue], [late])
        self.assertTrue(all(not work for _, _, work in daily))
        self.assertFalse(unplaced)

    def test_schedule_prioritizes_earlier_deadlines_even_for_reversed_input(self):
        later = self.add("Lab", "Later", "2027-01-10", 100)
        earlier = self.add("Lab", "Earlier", "2027-01-09", 60)
        _, daily, unplaced = planner.schedule(
            list(reversed(planner.rows(self.db))), date(2027, 1, 9), 2, 60)
        self.assertEqual([(work[0][0]["id"], work[0][1]) for _, _, work in daily],
                         [(earlier, 60), (later, 60)])
        self.assertEqual([(row["id"], m) for row, m in unplaced], [(later, 40)])

    def test_schedule_matches_capacity_and_allocated_minutes_in_random_windows(self):
        rng = random.Random(63)
        start = date(2027, 1, 9)
        for _ in range(50):
            tasks = [dict(id=i, due=(start + timedelta(days=rng.randrange(5))).isoformat(),
                          minutes=rng.randint(1, 150), done=0) for i in range(20)]
            caps = {start + timedelta(days=i): rng.randint(0, 180) for i in range(5)}
            _, daily, unplaced = planner.schedule(tasks, start, 5, 100, caps)
            accounted = {row["id"]: minutes for row, minutes in unplaced}
            for day, capacity, work in daily:
                self.assertEqual(capacity, caps[day])
                self.assertLessEqual(sum(minutes for _, minutes in work), capacity)
                for row, minutes in work:
                    self.assertLessEqual(day.isoformat(), row["due"])
                    self.assertGreater(minutes, 0)
                    accounted[row["id"]] = accounted.get(row["id"], 0) + minutes
            self.assertEqual(accounted, {row["id"]: row["minutes"] for row in tasks})

    def test_demo_does_not_create_supplied_database_and_shows_both_cases(self):
        path = self.path.with_name("never-created.sqlite3")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(planner.main(["--db", str(path), "demo"]), 0)
        self.assertFalse(path.exists())
        self.assertIn("2027-01-09  15/120 min", output.getvalue())
        self.assertIn("Unscheduled before deadlines: 15 min", output.getvalue())

    def test_bad_overrides_and_dates_fail_without_creating_database(self):
        path = self.path.with_name("invalid.sqlite3")
        for opts in (["--on", "2027-01-08=40"], ["--on", "2027-01-09=20", "--on", "2027-01-09=30"],
                     ["--on", "2027-01-09=-1"], ["--today", "9999-12-31"]):
            with self.subTest(opts=opts), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                planner.main(["--db", str(path), "schedule", "--today", "2027-01-09", *opts])
            self.assertEqual(exc.exception.code, 2)
        self.assertFalse(path.exists())

    def test_cli_reads_existing_tasks_without_changing_their_status(self):
        task = self.add("OS", "Paging", "2027-01-10", 135)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(planner.main(["--db", str(self.path), "schedule",
                "--today", "2027-01-09", "--days", "2", "--on", "2027-01-09=0"]), 0)
        self.assertIn("Unscheduled before deadlines: 15 min", output.getvalue())
        self.assertEqual([row["id"] for row in planner.rows(self.db)], [task])

    def test_edit_changes_only_selected_fields(self):
        task = self.add("OS", "Paging", "2027-01-10", 135)
        other = self.add("DSA", "Arrays", "2027-01-10", 45)
        planner.complete(self.db, task, True)
        self.assertTrue(planner.edit_task(self.db, task, course="CS", title="Lab #2", minutes=70))
        with closing(planner.open_db(self.path)) as fresh:
            stored = {row["id"]: dict(row) for row in planner.rows(fresh, include_done=True)}
        self.assertEqual(stored[task], dict(id=task, course="CS", title="Lab #2",
                                          due="2027-01-10", minutes=70, done=1))
        self.assertEqual(stored[other]["minutes"], 45)
        self.assertEqual(stored[other]["course"], "DSA")

    def test_edited_deadline_reflows_schedule(self):
        task = self.add("OS", "Paging", "2027-01-10", 135)
        params = ["--db", str(self.path)]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(planner.main([*params, "edit", str(task), "--due", "2027-01-11"]), 0)
            self.assertEqual(planner.main([*params, "schedule", "--today", "2027-01-10",
                                           "--days", "2"]), 0)
        self.assertIn("2027-01-10  15/120 min", out.getvalue())
        self.assertIn("No capacity shortfall", out.getvalue())
        self.assertNotIn("Unscheduled before deadlines", out.getvalue())

    def test_invalid_edit_does_not_create_database(self):
        path = self.path.with_name("bad-edit.sqlite3")
        for extra in ([], ["--minutes", "0"], ["--due", "2027-02-29"], ["--title", " "]):
            with self.subTest(extra=extra), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                planner.main(["--db", str(path), "edit", "1", *extra])
        self.assertFalse(path.exists())

    def test_edit_unknown_id_does_not_add_a_task(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(planner.main(["--db", str(self.path), "edit", "88", "--minutes", "10"]), 1)
        self.assertIn("No task #88", err.getvalue())
        self.assertEqual(planner.rows(self.db, include_done=True), [])


if __name__ == "__main__":
    unittest.main()
