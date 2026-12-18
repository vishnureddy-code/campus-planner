import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from planner import workload_summary


class WorkloadSummaryTests(unittest.TestCase):
    def test_only_open_work_inside_inclusive_window(self):
        tasks = [
            dict(course=course, due=due, minutes=minutes, done=done)
            for course, due, minutes, done in [
                ("OS", "2027-01-10", 35, False),
                ("OS", "2027-01-09", 55, False),
                ("DSA", "2027-01-10", 45, False),
                ("OS", "2027-01-11", 500, False),
                ("DSA", "2027-01-08", 25, False),
                ("DSA", "2027-01-10", 900, True),
                ("OS", "2027-01-08", 900, True),
            ]
        ]
        self.assertEqual(
            workload_summary(tasks, date(2027, 1, 9), date(2027, 1, 10)),
            ((1, 25), (3, 135), [
                ("OS", (2, 90, date(2027, 1, 9))),
                ("DSA", (1, 45, date(2027, 1, 10))),
            ]),
        )

    def test_empty_summary_does_not_create_db(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "new.sqlite3"
            result = self.run_cli(db, "summary", "--today", "2027-01-10", "--days", "1")
            self.assertIn("2027-01-10 through 2027-01-10: 0 task(s), 0 min", result.stdout)
            self.assertIn("No unfinished deadlines", result.stdout)
            self.assertFalse(db.exists())

    def test_existing_summary_preserves_db_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "fictional #?.sqlite3"
            self.run_cli(db, "add", "--course", "OS", "--title", "Lab", "--due",
                         "2027-01-10", "--minutes", "90")
            before = db.read_bytes()
            result = self.run_cli(db, "summary", "--today", "2027-01-10", "--days", "1")
            self.assertIn("OS: 1 task(s), 90 min | next due 2027-01-10", result.stdout)
            self.assertEqual(db.read_bytes(), before)

    def test_out_of_range_window_fails_without_creating_db(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "new.sqlite3"
            result = self.run_cli(db, "summary", "--today", "9999-12-31", "--days", "2", check=False)
            self.assertEqual(result.returncode, 2)
            self.assertIn("planning window extends past", result.stderr)
            self.assertFalse(db.exists())

    def test_demo_shows_summary_and_retains_shortfall(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "new.sqlite3"
            result = self.run_cli(db, "demo")
            self.assertIn("2 task(s), 135 min", result.stdout)
            self.assertIn("Unscheduled before deadlines: 15 min", result.stdout)
            self.assertFalse(db.exists())

    @staticmethod
    def run_cli(db, *args, check=True):
        entry = Path(__file__).resolve().parents[1] / "planner.py"
        return subprocess.run([sys.executable, str(entry), "--db", str(db), *args],
                              check=check, capture_output=True, text=True)
