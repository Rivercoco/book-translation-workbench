from __future__ import annotations

import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .util import now_iso


class BudgetExceeded(RuntimeError):
    """A paid attempt cannot be started, or was reported above its reservation."""


def nonnegative(value: float | None, name: str) -> float | None:
    if value is not None and (not math.isfinite(value) or value < 0):
        raise ValueError(name + " must be finite and non-negative")
    return value


class BudgetLedger:
    """Account for all HTTP attempts in a project without storing prompts or credentials."""

    def __init__(self, project: Path, limit: float | None) -> None:
        self.path = project / "work" / "api-budget.sqlite3"
        if nonnegative(limit, "budget") is not None:
            with closing(self._connect()) as db, db:
                db.execute("INSERT OR REPLACE INTO settings (id, limit_usd) VALUES (1, ?)", (limit,))

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        # A pending row already counts against the budget. Process crashes and ambiguous
        # network failures therefore cannot accidentally release money that may be billed.
        db.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY, status TEXT NOT NULL, reserved_usd REAL,
            cost_usd REAL, input_tokens INTEGER, output_tokens INTEGER,
            started_at TEXT NOT NULL
        )""")
        db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, limit_usd REAL NOT NULL)")
        return db

    @staticmethod
    def _limit(db: sqlite3.Connection) -> float | None:
        chosen = db.execute("SELECT limit_usd FROM settings WHERE id=1").fetchone()
        return chosen[0] if chosen else None

    @property
    def limit(self) -> float | None:
        if not self.path.exists():
            return None
        with closing(self._connect()) as db:
            return self._limit(db)

    def reserve(self, amount: float | None) -> int:
        with closing(self._connect()) as db, db:
            # The total and reservation must use one write transaction across processes.
            db.execute("BEGIN IMMEDIATE")
            limit = self._limit(db)
            if limit is not None:
                if limit == 0:
                    raise BudgetExceeded("zero budget blocks remote requests")
                if amount is None:
                    raise BudgetExceeded("set both input and output unit prices before using --budget")
                total, unknown = db.execute("""SELECT
                    COALESCE(SUM(COALESCE(cost_usd, reserved_usd)), 0),
                    COUNT(*) - COUNT(COALESCE(cost_usd, reserved_usd))
                    FROM attempts""").fetchone()
                if unknown:
                    raise BudgetExceeded("prior requests have unknown cost in the project ledger")
                if total + amount > limit + 1e-12:
                    raise BudgetExceeded(
                        "project USD limit %.6f, accounted or reserved %.6f, next request needs %.6f"
                        % (limit, total, amount)
                    )
            cursor = db.execute(
                "INSERT INTO attempts (status, reserved_usd, started_at) VALUES ('pending', ?, ?)",
                (amount, now_iso()),
            )
            return int(cursor.lastrowid)

    def settle(self, attempt: int, cost: float | None, input_tokens: int, output_tokens: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE attempts SET status=?, cost_usd=?, input_tokens=?, output_tokens=?
                   WHERE id=?""",
                ("settled" if cost is not None else "unknown", cost, input_tokens, output_tokens, attempt),
            )

    def release(self, attempt: int) -> None:
        # Release only a server rejection known before generation.
        self.settle(attempt, 0.0, 0, 0)

    def summary(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"limit_usd": None, "reported_cost_usd": 0.0, "held_usd": 0.0, "uncertain_attempts": 0, "unpriced_attempts": 0}
        with closing(self._connect()) as db:
            limit = self._limit(db)
            cost, held, uncertain, unpriced = db.execute("""SELECT
                COALESCE(SUM(cost_usd), 0),
                COALESCE(SUM(CASE WHEN cost_usd IS NULL THEN reserved_usd END), 0),
                COUNT(*) - COUNT(cost_usd),
                COUNT(*) - COUNT(COALESCE(cost_usd, reserved_usd))
                FROM attempts""").fetchone()
        return {
            "limit_usd": limit,
            "reported_cost_usd": round(cost, 9),
            "held_usd": round(held, 9),
            "uncertain_attempts": uncertain,
            "unpriced_attempts": unpriced,
        }
