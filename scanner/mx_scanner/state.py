"""What was already scanned (/state/scanner.db), and the readable report (/state/report.tsv)."""

import csv
import fcntl
import json
import os
import re
import sqlite3

MAX_ATTEMPTS = 3

REPORT_COLUMNS = ["file", "outcome", "accepted", "suggested", "kept", "best_score", "best_start_s", "best_end_s",
                  "best_length_s", "top3_spread_ms", "tempo", "beats", "duration_s", "scan_s", "message"]


class AlreadyRunning(Exception):
    pass


def _key(path):
    """The path as text for the database: the bytes of a name that is not valid UTF-8 are written like \\udce9."""
    return path.encode("utf-8", "backslashreplace").decode()


class State:
    """One row per file and output mode, so that a dry run never hides a file from a real one."""

    def __init__(self, folder, output):
        self._folder = folder
        self._output = output
        self._lock = open(os.path.join(folder, "lock"), "w")  # released by the system when the process ends
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            self._lock.close()
            raise AlreadyRunning from e
        self._db = sqlite3.connect(os.path.join(folder, "scanner.db"))
        self._db.execute("""CREATE TABLE IF NOT EXISTS files (
            path TEXT, output TEXT, size INTEGER, mtime_ns INTEGER, settings TEXT, outcome TEXT, attempts INTEGER,
            has_sidecar INTEGER, row TEXT, scanned_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (path, output))""")

    def is_done(self, path, stat, settings, sidecar_exists):
        """True if the file was scanned with these settings and has not changed. Failures are tried 3 times."""
        found = self._db.execute(
            "SELECT size, mtime_ns, settings, outcome, attempts, has_sidecar FROM files WHERE path = ? AND output = ?",
            (_key(path), self._output)).fetchone()
        if not found or found[:3] != (stat.st_size, stat.st_mtime_ns, settings):
            return False
        outcome, attempts, has_sidecar = found[3:]
        if outcome in ("unreadable-loops", "shared-sidecar") or (has_sidecar and not sidecar_exists):
            return False
        return outcome != "failed" or attempts >= MAX_ATTEMPTS

    def record(self, path, stat, settings, has_sidecar, row):
        with self._db:
            self._db.execute(
                """INSERT INTO files (path, output, size, mtime_ns, settings, outcome, attempts, has_sidecar, row)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT (path, output) DO UPDATE SET
                    attempts = CASE WHEN (size, mtime_ns, settings, outcome)
                        = (excluded.size, excluded.mtime_ns, excluded.settings, excluded.outcome)
                        THEN attempts + 1 ELSE 1 END,
                    size = excluded.size, mtime_ns = excluded.mtime_ns, settings = excluded.settings,
                    outcome = excluded.outcome, has_sidecar = excluded.has_sidecar, row = excluded.row,
                    scanned_at = CURRENT_TIMESTAMP""",
                (_key(path), self._output, stat.st_size, stat.st_mtime_ns, settings, row["outcome"], has_sidecar, json.dumps(row)))

    def forget_missing(self, existing):
        existing = {_key(path) for path in existing}
        known = [p for p, in self._db.execute("SELECT path FROM files WHERE output = ?", (self._output,))]
        with self._db:
            self._db.executemany("DELETE FROM files WHERE path = ? AND output = ?",
                                 [(p, self._output) for p in known if p not in existing])

    def write_report(self):
        rows = self._db.execute("SELECT row FROM files WHERE output = ? ORDER BY path", (self._output,)).fetchall()
        path = os.path.join(self._folder, "report.tsv")
        with open(path + ".tmp", "w", encoding="utf-8", errors="backslashreplace", newline="") as f:
            writer = csv.DictWriter(f, REPORT_COLUMNS, delimiter="\t", restval="", lineterminator="\n",
                                    quoting=csv.QUOTE_NONE, quotechar=None, escapechar="\\")
            writer.writeheader()
            for row, in rows:
                # Only what would break the table: the file names must stay the real ones, double spaces included.
                writer.writerow({k: re.sub(r"[\t\r\n]+", " ", v) if isinstance(v, str) else v for k, v in json.loads(row).items()})
        os.replace(path + ".tmp", path)
        return path

    def close(self):
        self._db.close()
        self._lock.close()
