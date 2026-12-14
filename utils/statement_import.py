"""Statement input adapters for the Streamlit app."""

import csv
import io
from collections import defaultdict
from pathlib import Path

from static.finance import (
    CATEGORIES, EXPORT_FIELDS, categorize_transactions, deduplicate_transactions, parse_statement,
)

SAMPLE_DATE = "2026-12-13"
SAMPLE_FILES = (
    ("checking", "Everyday Checking", "bank"),
    ("housing-and-salary", "Everyday Checking", "bank"),
    ("savings", "Reserve Savings", "bank"),
    ("credit", "Explorer Credit", "credit_card"),
    ("credit-overlap", "Explorer Credit", "credit_card"),
)
TYPES = ("expense", "income", "refund", "transfer")


def sample_statements():
    directory = Path(__file__).resolve().parents[1] / "static" / "sample"
    return [
        parse_statement((directory / f"{name}.csv").read_text(encoding="utf-8"), account, kind)["transactions"]
        for name, account, kind in SAMPLE_FILES
    ]


def sample_ledger(statements):
    rows = [row for statement in statements for row in statement]
    transactions = deduplicate_transactions(categorize_transactions(rows))["transactions"]
    coverage = [
        {"account_id": account_id, "start": "2025-01-01", "end": SAMPLE_DATE}
        for account_id in sorted({row["account_id"] for row in rows})
    ]
    return {"transactions": transactions, "coverage": coverage}


def decode_statement(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def read_ledger_export(source):
    """Read a consolidated export with its original account assignments and signs."""
    reader = csv.DictReader(io.StringIO(source))
    if tuple(reader.fieldnames or ()) != EXPORT_FIELDS:
        return None

    accounts = defaultdict(list)
    issues = []
    for row in reader:
        if not any(row.values()):
            continue
        name = (row["account"] or "").strip()
        kind, transaction_type = row["account_type"], row["type"]
        if not name or kind not in {"bank", "credit_card"} or transaction_type not in TYPES:
            issues.append({"line": reader.line_num, "message": "Invalid account or transaction type"})
            continue
        accounts[(kind, name)].append((reader.line_num, row))

    transactions = []
    for (kind, name), records in accounts.items():
        buffer = io.StringIO()
        fields = ("date", "merchant", "description", "amount", "category", "notes")
        writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore", lineterminator="\r\n")
        writer.writeheader()
        for _, row in records:
            writer.writerow(row)
        source = buffer.getvalue()
        parsed = parse_statement(source, name, kind, reverse_sign=kind == "bank")
        reread = csv.DictReader(io.StringIO(source))
        line_map = {
            reread.line_num: record
            for record, _ in zip(records, reread)
        }
        skipped = {item["line"] for item in parsed["issues"]}
        issues.extend(
            {"line": line_map[item["line"]][0], "message": item["message"]}
            for item in parsed["issues"]
        )
        originals = (row for end, (_, row) in line_map.items() if end not in skipped)
        for transaction, original in zip(parsed["transactions"], originals):
            category = transaction["category"]
            transactions.append({
                **transaction, "type": original["type"],
                "category": category if category in CATEGORIES else "other",
                "type_reviewed": True,
            })
    return {"transactions": transactions, "issues": issues}
