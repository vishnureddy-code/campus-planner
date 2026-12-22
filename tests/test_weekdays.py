import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from planner import schedule


class WeekdayTests(unittest.TestCase):
    def test_weekday_capacity_repeats_and_date_takes_precedence(self):
        start = date(2027, 1, 9)
        tasks = [dict(id=1, due="2027-01-17", minutes=300, done=0)]
        _, days, shortfall = schedule(
            tasks, start, 9, 30, {date(2027, 1, 16): 45},
            {5: 100, 6: 0},
        )
        self.assertEqual([capacity for _, capacity, _ in days],
                         [100, 0, 30, 30, 30, 30, 30, 45, 0])
        self.assertEqual(sum(m for _, _, work in days for _, m in work), 295)
        self.assertEqual([(task["id"], m) for task, m in shortfall], [(1, 5)])

    def test_missing_database_stays_missing_and_zero_blocks_days(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "new.sqlite3"
            result = self.run_cli(db, "schedule", "--today", "2027-01-09",
                                  "--days", "2", "--weekday", "sat=0")
            self.assertIn("2027-01-09  0/0 min", result.stdout)
            self.assertIn("2027-01-10  0/120 min", result.stdout)
            self.assertFalse(db.exists())

    def test_existing_database_bytes_unchanged_and_schedule_respects_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "fictional #?.sqlite3"
            self.run_cli(db, "add", "--course", "OS", "--title", "Lab",
                         "--due", "2027-01-10", "--minutes", "135")
            before = db.read_bytes()
            result = self.run_cli(db, "schedule", "--today", "2027-01-09", "--days", "2",
                                  "--weekday", "SAT=0", "--weekday", "SUN=60",
                                  "--on", "2027-01-10=120")
            self.assertIn("2027-01-09  0/0 min", result.stdout)
            self.assertIn("2027-01-10  120/120 min", result.stdout)
            self.assertIn("Unscheduled before deadlines: 15 min", result.stdout)
            self.assertEqual(db.read_bytes(), before)

    def test_invalid_or_duplicate_weekdays_rejected_before_database_access(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "new.sqlite3"
            for args in (["--weekday", "SAT=-1"], ["--weekday", "SAT=1441"],
                         ["--weekday", "FUNDAY=60"], ["--weekday", "MON"],
                         ["--weekday", "MON=60", "--weekday", "mon=90"]):
                with self.subTest(args=args):
                    result = self.run_cli(db, "schedule", *args, check=False)
                    self.assertEqual(result.returncode, 2)
                    self.assertFalse(db.exists())

    @staticmethod
    def run_cli(db, *args, check=True):
        entry = Path(__file__).resolve().parents[1] / "planner.py"
        return subprocess.run([sys.executable, str(entry), "--db", str(db), *args],
                              check=check, capture_output=True, text=True)
