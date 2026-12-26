import csv
import io
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from planner import schedule


class ScheduleExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "fictional study.sqlite3"
        self.start = date(2027, 1, 9)

    def run_cli(self, *args, check=True):
        entry = Path(__file__).resolve().parents[1] / "planner.py"
        return subprocess.run([sys.executable, str(entry), "--db", str(self.db), *args],
                              capture_output=True, text=True, check=check)

    def add(self, course, title, due, minutes):
        self.run_cli("add", "--course", course, "--title", title,
                     "--due", due, "--minutes", str(minutes))

    def read_csv(self, *options):
        result = self.run_cli("schedule", "--today", self.start.isoformat(),
                              "--days", "2", "--csv", *options)
        self.assertEqual(result.stderr, "")
        return list(csv.DictReader(io.StringIO(result.stdout)))

    def test_early_strategy_uses_first_available_days_and_preserves_default(self):
        tasks = [dict(id=1, due="2027-01-10", minutes=90, done=0),
                 dict(id=2, due="2027-01-10", minutes=45, done=0)]
        _, late, late_shortfall = schedule(tasks, self.start, 2, 120)
        _, early, early_shortfall = schedule(tasks, self.start, 2, 120, strategy="early")
        self.assertEqual([sum(m for _, m in work) for _, _, work in late], [15, 120])
        self.assertEqual([sum(m for _, m in work) for _, _, work in early], [120, 15])
        self.assertEqual(early_shortfall, late_shortfall)
        self.assertEqual(early[0][2][0], (tasks[0], 90))
        with self.assertRaisesRegex(ValueError, "strategy"):
            schedule(tasks, self.start, 2, 120, strategy="unknown")

    def test_early_and_late_prioritize_identical_minutes_across_random_windows(self):
        rng = random.Random(27)
        for _ in range(50):
            tasks = [dict(id=i, due=(self.start + timedelta(days=rng.randrange(5))).isoformat(),
                          minutes=rng.randint(1, 180), done=0) for i in range(15)]
            caps = {self.start + timedelta(days=i): rng.randint(0, 180) for i in range(5)}
            _, late, late_shortfall = schedule(tasks, self.start, 5, 100, caps)
            _, early, early_shortfall = schedule(tasks, self.start, 5, 100, caps, strategy="early")
            self.assertEqual(late_shortfall, early_shortfall)
            allocated = {task["id"]: remaining for task, remaining in early_shortfall}
            for day, capacity, work in early:
                self.assertEqual(capacity, caps[day])
                self.assertLessEqual(sum(minutes for _, minutes in work), capacity)
                for task, minutes in work:
                    self.assertGreater(minutes, 0)
                    self.assertLessEqual(day.isoformat(), task["due"])
                    allocated[task["id"]] = allocated.get(task["id"], 0) + minutes
            self.assertEqual(allocated, {task["id"]: task["minutes"] for task in tasks})

    def test_csv_capacity_shortfall_overdue_and_formula_literals(self):
        self.add("+OS", '=SUM(1,2)', "2027-01-10", 135)
        self.add("DSA", "Old task", "2027-01-08", 30)
        self.add("Math", 'Review, "sets" — Δ', "2027-01-10", 10)
        self.add("OS", "future", "2027-01-11", 45)
        self.add("OS", "completed", "2027-01-10", 50)
        self.run_cli("done", "5")
        original = self.db.read_bytes()
        rows = self.read_csv("--weekday", "SAT=0", "--strategy", "early")
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual([r["status"] for r in rows],
                         ["capacity", "capacity", "scheduled", "unscheduled", "unscheduled", "overdue"])
        days = [r for r in rows if r["status"] == "capacity"]
        self.assertEqual([(r["day"], r["capacity_minutes"], r["minutes"]) for r in days],
                         [("2027-01-09", "0", ""), ("2027-01-10", "120", "")])
        work = [r for r in rows if r["status"] != "capacity"]
        self.assertEqual(sum(int(r["minutes"]) for r in work), 175)
        self.assertEqual((work[0]["day"], work[0]["task_id"], work[0]["minutes"]),
                         ("2027-01-10", "1", "120"))
        self.assertEqual(work[0]["course"], "'+OS")
        self.assertEqual(work[0]["title"], "'=SUM(1,2)")
        self.assertEqual(work[1]["minutes"], "15")
        self.assertEqual(work[2]["title"], 'Review, "sets" — Δ')
        self.assertEqual(work[3]["status"], "overdue")
        self.assertEqual(work[3]["minutes"], "30")
        self.assertTrue(all(row["capacity_minutes"] == "" for row in work))
        self.assertTrue(all(row["day"] == "" for row in work[1:]))

    def test_csv_respects_strategy_and_date_overrides(self):
        self.add("OS", "Quiz", "2027-01-10", 45)
        early = self.read_csv("--strategy", "early", "--weekday", "SAT=0",
                              "--on", "2027-01-09=60")
        self.assertEqual([r["day"] for r in early if r["status"] == "scheduled"],
                         ["2027-01-09"])
        late = self.read_csv()
        self.assertEqual([r["day"] for r in late if r["status"] == "scheduled"],
                         ["2027-01-10"])

    def test_empty_csv_has_every_capacity_day_without_creating_database(self):
        rows = self.read_csv("--capacity", "0", "--on", "2027-01-10=60")
        self.assertFalse(self.db.exists())
        self.assertEqual([(r["status"], r["day"], r["capacity_minutes"]) for r in rows],
                         [("capacity", "2027-01-09", "0"), ("capacity", "2027-01-10", "60")])

    def test_invalid_strategy_fails_before_creating_database(self):
        result = self.run_cli("schedule", "--strategy", "unknown", "--csv", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.db.exists())

    def test_demo_shows_both_strategies_and_keeps_blocked_day_scenario(self):
        text = self.run_cli("demo").stdout
        self.assertIn("2027-01-09  15/120 min", text)
        self.assertIn("Start early", text)
        self.assertIn("2027-01-09  120/120 min", text)
        self.assertIn("Unscheduled before deadlines: 15 min", text)
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
