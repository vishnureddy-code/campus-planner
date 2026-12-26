# Changelog

## 0.7.0 · 2026-12-27

- Choose early study blocks with `schedule --strategy early`; the default late strategy is unchanged.
- Export suggested study blocks, capacity, overdue tasks and shortfalls with `schedule --csv` without changing the database.
- Expanded the fictional demo to compare both strategies.

## 0.6.0 · 2026-12-23

- Added recurring weekday study capacity with date-specific exceptions to `schedule`.
- Scheduling now reads existing tasks without creating or modifying the database.

## 0.5.0 · 2026-12-19

- Added a read-only `summary` command with upcoming minutes, task counts, next deadlines by course, and a separate overdue total.
- The fictional demo now shows the workload summary before building its study schedule.

## 0.4.0 · 2026-12-16

- Added `backup FILE` for a portable SQLite snapshot that preserves task IDs and completion status.
- Snapshots include committed tasks even with SQLite WAL enabled. The command refuses to overwrite an existing path or create a missing source database.

## 0.3.0 · 2026-12-15

- Added `edit ID` for changes to due dates, time estimates, course labels, and titles.
- Edits preserve task identity and completion status; scheduling picks up the revised fields.
- Existing databases need no migration.

## 0.2.0 · 2026-12-13

- Added a deadline-aware `schedule` command with split work, per-date capacity, and explicit unscheduled minutes.
- Added a fictional in-memory `demo`.
- Kept the original deadline-load report, commands and SQLite format compatible.
