"""Single-user storage for confirmed normalized records."""

import json
import os
import sqlite3
from contextlib import closing


class LedgerConflict(ValueError):
    """The ledger changed after the caller read it."""


def empty_ledger():
    return {"transactions": [], "coverage": [], "revision": 0}


def load_ledger(path):
    if not path.is_file():
        return empty_ledger()
    with closing(sqlite3.connect(path)) as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ledger'"
        ).fetchone()
        row = db.execute("SELECT revision, payload FROM ledger WHERE id = 1").fetchone() if exists else None
    if row is None:
        return empty_ledger()
    revision, payload = row
    return {**json.loads(payload), "revision": revision}


def save_ledger(path, transactions, coverage, expected_revision):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    payload = {"transactions": transactions, "coverage": coverage}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS ledger "
            "(id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL, payload TEXT NOT NULL)"
        )
        current = db.execute("SELECT revision FROM ledger WHERE id = 1").fetchone()
        if (current[0] if current else 0) != expected_revision:
            raise LedgerConflict("Another session saved changes. Review the updated preview and confirm again.")
        db.execute(
            "INSERT INTO ledger (id, revision, payload) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET revision = excluded.revision, payload = excluded.payload",
            (expected_revision + 1, json.dumps(payload, ensure_ascii=False)),
        )
    return {**payload, "revision": expected_revision + 1}
