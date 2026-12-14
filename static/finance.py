"""Pure statement processing and reporting functions, shared by Python and the browser."""

import calendar
import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256

CATEGORIES = (
    "dining", "groceries", "transport", "travel", "shopping", "subscriptions",
    "utilities", "housing", "entertainment", "health", "income", "other",
)
EXPORT_FIELDS = (
    "date", "merchant", "description", "category", "amount",
    "account_type", "account", "type", "notes",
)
HEADERS = {
    "date": ("date", "postingdate", "postdate", "posteddate", "transactiondate", "transactionpostingdate"),
    "description": ("description", "transactiondescription", "payee", "name", "memo", "details"),
    "merchant": ("merchant", "merchantname"),
    "amount": ("amount", "transactionamount", "netamount"),
    "debit": ("debit", "debits", "debitamount", "withdrawal", "withdrawals", "moneyout"),
    "credit": ("credit", "credits", "creditamount", "deposit", "deposits", "moneyin"),
    "reference": ("reference", "referenceid", "transactionid", "id"),
    "category": ("category",),
    "notes": ("notes", "note"),
}
KEYWORDS = (
    ("housing", r"\b(?:housing|rent|mortgage)\b"),
    ("groceries", "market|grocery|groceries|whole foods|trader joe|safeway|aldi|kroger"),
    ("dining", "cafe|coffee|restaurant|pizza|doordash|grill|bistro|bakery|kitchen|taco"),
    ("subscriptions", "netflix|spotify|icloud|notion|adobe|hulu|subscription|disney"),
    ("transport", "uber|lyft|metro|transit|parking|shell|chevron|fuel"),
    ("travel", "airline|hotel|airbnb|booking|amtrak|united air|delta air"),
    ("utilities", "electric|internet|water bill|utility|utilities|energy|comcast"),
    ("entertainment", "cinema|theater|theatre|concert|museum|ticketmaster"),
    ("health", "pharmacy|medical|dental|clinic|walgreens|cvs|gym"),
    ("shopping", "amazon|target|store|apple|ikea|uniqlo|shop"),
)
TRANSFER = re.compile(
    r"\b(?:transfer|xfer|autopay|(?:credit |card )?payment (?:thank you|received)|"
    r"(?:credit card|card) payment|payment to (?:card|credit)|thank you for your payment)\b"
)
REFUND = re.compile(r"\b(?:refund|return(?:ed)?|reversal|merchant credit)\b")
CARD_PAYMENT = re.compile(r"^(?:online |scheduled |automatic |mobile |web )?payment$")


def _key(text):
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _merchant_key(text):
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _read_date(raw, day_first):
    value = raw.strip()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    short_formats = ("%d/%m/%Y", "%d/%m/%y") if day_first else ("%m/%d/%Y", "%m/%d/%y")
    formats = (*short_formats, *(fmt.replace("/", "-") for fmt in short_formats),
               "%Y/%m/%d", "%b %d, %Y", "%d %b %Y")
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Unrecognized date")


def _cents(raw):
    value = raw.strip().replace(",", "").replace("$", "").replace(" ", "").replace("−", "-")
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    if value.endswith("-"):
        value = "-" + value[:-1]
    try:
        amount = Decimal(value) * 100
        if not amount.is_finite() or amount != amount.to_integral_value() or abs(amount) > 10**12:
            raise ValueError
        return int(amount)
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid amount") from None


def parse_statement(csv_text, account, account_type, day_first=False, reverse_sign=False):
    """Parse one statement into normalized rows and report skipped rows."""
    if account_type not in {"bank", "credit_card"} or not account.strip():
        raise ValueError("Enter an account name and choose an account type.")
    source = re.sub(r"^\ufeff?sep=[,;\t]\r?\n", "", csv_text, flags=re.IGNORECASE).lstrip("\ufeff")
    try:
        dialect = csv.Sniffer().sniff(source[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(source), dialect=dialect)
    names = {_key(name): name for name in (reader.fieldnames or [])}
    columns = {
        field: next((names[alias] for alias in aliases if alias in names), None)
        for field, aliases in HEADERS.items()
    }
    if not columns["date"] or not (columns["amount"] or columns["debit"] or columns["credit"]):
        raise ValueError("CSV needs a Date column and an Amount or Debit/Credit column.")

    transactions, issues = [], []
    account_id = f"{account_type}:{account.strip().casefold()}"
    occurrences = Counter()
    for record in reader:
        if not any(value for key, value in record.items() if key is not None):
            continue
        fields = {name: (record.get(column) or "").strip() for name, column in columns.items()}
        try:
            posted = _read_date(fields["date"], day_first)
            if fields["amount"]:
                amount = _cents(fields["amount"]) * (1 if account_type == "credit_card" else -1)
                if reverse_sign:
                    amount = -amount
            else:
                if not (fields["debit"] or fields["credit"]):
                    raise ValueError("Missing amount")
                amount = abs(_cents(fields["debit"] or "0")) - abs(_cents(fields["credit"] or "0"))
        except ValueError as error:
            issues.append({"line": reader.line_num, "message": str(error)})
            continue
        description = fields["description"] or fields["merchant"]
        merchant = fields["merchant"] or re.sub(
            r"^(?:pos purchase|debit card purchase|purchase|refund from)\s*[-:*]?\s+",
            "", description, flags=re.IGNORECASE,
        ) or "Unknown merchant"
        if fields["reference"]:
            identity = [account_id, "reference", fields["reference"]]
        else:
            identity = [account_id, posted, amount, _merchant_key(description or merchant)]
        fingerprint = sha256(json.dumps(identity).encode()).hexdigest()[:24]
        occurrences[fingerprint] += 1
        transactions.append({
            "id": f"{fingerprint}:{1 if fields['reference'] else occurrences[fingerprint]}",
            "account_id": account_id, "account": account.strip(), "account_type": account_type,
            "date": posted, "merchant": merchant, "description": description,
            "amount_cents": amount, "category": fields["category"].casefold(), "notes": fields["notes"],
        })
    return {"transactions": transactions, "issues": issues}


def categorize_transactions(transactions):
    """Assign transaction types and categories without mutating the parsed rows."""
    result = []
    for row in transactions:
        text = _merchant_key(f"{row['merchant']} {row['description']}")
        amount = row["amount_cents"]
        category = row["category"] if row["category"] in CATEGORIES else next(
            (label for label, words in KEYWORDS if re.search(words, text)), "other"
        )
        card_payment = (
            row["account_type"] == "credit_card" and amount < 0
            and CARD_PAYMENT.fullmatch(_merchant_key(row["description"] or row["merchant"]))
        )
        if TRANSFER.search(text) or card_payment:
            kind = "transfer"
            category = "other"
        elif amount < 0 and (row["account_type"] == "credit_card" or REFUND.search(text)):
            kind = "refund"
        elif amount < 0:
            kind = "income"
            category = "income"
        else:
            kind = "expense"
        result.append({**row, "type": kind, "category": category})
    return result


def _can_match(left, right):
    if left["account_id"] == right["account_id"] or left["type"] == "refund" or right["type"] == "refund":
        return False
    if "transfer" not in (left["type"], right["type"]):
        return False
    if any(row.get("type_reviewed") and row["type"] != "transfer" for row in (left, right)):
        return False
    if left["account_type"] != right["account_type"]:
        return (left["account_type"] == "bank" and left["amount_cents"] > 0
                and right["account_type"] == "credit_card" and right["type"] == "transfer")
    return left["account_type"] == "bank"


def deduplicate_transactions(transactions, existing=()):
    """Skip duplicate rows and link unambiguous opposing transfers within five days."""
    combined = {row["id"]: dict(row) for row in existing}
    added = []
    duplicates = 0
    for row in transactions:
        if row["id"] in combined:
            duplicates += 1
            continue
        combined[row["id"]] = dict(row)
        added.append(row["id"])
    by_amount = defaultdict(list)
    for row in combined.values():
        if row["amount_cents"] and not row.get("transfer_pair"):
            by_amount[row["amount_cents"]].append(row)

    candidates = defaultdict(list)
    for amount, outflows in by_amount.items():
        if amount <= 0:
            continue
        for left in outflows:
            for right in by_amount.get(-amount, ()):
                days = abs((date.fromisoformat(left["date"]) - date.fromisoformat(right["date"])).days)
                if days <= 5 and _can_match(left, right):
                    rank = (left["type"] != right["type"], days)
                    candidates[left["id"]].append((rank, right["id"]))
                    candidates[right["id"]].append((rank, left["id"]))

    def unique_best(matches):
        matches = sorted(matches)
        if matches and (len(matches) == 1 or matches[0][0] != matches[1][0]):
            return matches[0][1]
        return None

    best = {row_id: unique_best(matches) for row_id, matches in candidates.items()}
    matched = 0
    for left, right in best.items():
        if right is not None and left < right and best.get(right) == left:
            for row_id, peer in ((left, right), (right, left)):
                combined[row_id].update(type="transfer", category="other", transfer_pair=peer)
            matched += 1

    categories = {}
    ordered = sorted(combined.values(), key=lambda row: (row["date"], row["id"]))
    for row in ordered:
        merchant = _merchant_key(row["merchant"])
        if row["type"] == "expense" and row["category"] != "other":
            categories[merchant] = row["category"]
        if row["type"] == "refund" and row["category"] == "other":
            row["category"] = categories.get(merchant, "other")
    return {
        "transactions": ordered, "added": added, "duplicates": duplicates, "matched": matched,
        "ambiguous": [
            row_id for row_id in candidates
            if not combined[row_id].get("transfer_pair") and not combined[row_id].get("type_reviewed")
        ],
    }


def _statement_signature(row):
    return (
        row["date"], row["amount_cents"],
        _merchant_key(row["merchant"]), _merchant_key(row["description"]),
    )


def _account_groups(transactions):
    groups = defaultdict(list)
    for row in transactions:
        groups[row["account_id"]].append(row)
    return groups


def is_test_fixture_ledger(transactions):
    """Recognize saved copies of tests/fixtures/test-bank-statement.csv by content."""
    fixture_signature = "a863b4b63b453611a460879308d632bd59c127a116298a6ea8ef898c58070e6d"
    if not transactions:
        return False
    for rows in _account_groups(transactions).values():
        if len(rows) != 10 or rows[0]["account_type"] != "bank":
            return False
        fields = sorted((row["date"], row["amount_cents"], row["merchant"], row["description"]) for row in rows)
        digest = sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
        if digest != fixture_signature:
            return False
    return True


def clear_sample_transactions(transactions, coverage, sample_statements):
    """Remove complete copies of bundled fixtures, even under renamed accounts."""
    def sample_key(row):
        return row["date"], row["amount_cents"], row["merchant"], row["description"]

    profiles = defaultdict(list)
    for statement in sample_statements:
        if statement:
            profile = Counter(map(sample_key, {row["id"]: row for row in statement}.values()))
            if len(profile) >= 2:
                profiles[statement[0]["account_type"]].append(profile)

    remove = set()
    emptied = set()
    for account_id, rows in _account_groups(transactions).items():
        present = Counter(map(sample_key, rows))
        sample_rows = Counter()
        for profile in profiles[rows[0]["account_type"]]:
            if not profile - present:
                sample_rows |= profile
        if not sample_rows:
            continue
        if sum(sample_rows.values()) == len(rows):
            emptied.add(account_id)
        for row in rows:
            key = sample_key(row)
            if sample_rows[key]:
                remove.add(row["id"])
                sample_rows[key] -= 1

    if not remove:
        return {"transactions": list(transactions), "coverage": list(coverage), "removed": 0}

    kept = []
    for row in transactions:
        if row["id"] not in remove:
            record = dict(row)
            if record.get("transfer_pair") in remove:
                record.pop("transfer_pair")
            kept.append(record)
    return {
        "transactions": deduplicate_transactions((), kept)["transactions"],
        "coverage": [span for span in coverage if span["account_id"] not in emptied],
        "removed": len(remove),
    }


def duplicate_accounts(transactions):
    """Find same-type accounts with identical groups of normalized statement rows."""
    profiles = defaultdict(list)
    for account_id, rows in _account_groups(transactions).items():
        profile = Counter(map(_statement_signature, rows))
        if len(profile) < 2:
            continue
        key = rows[0]["account_type"], tuple(sorted(profile.items()))
        profiles[key].append({"id": account_id, "name": rows[0]["account"]})
    return [
        {"accounts": accounts, "rows_per_account": sum(amount for _, amount in profile)}
        for (_, profile), accounts in profiles.items() if len(accounts) > 1
    ]


def matching_statement_accounts(transactions, existing):
    """Find other saved accounts that already contain a statement's normalized rows."""
    if not transactions:
        return []
    profile = Counter(map(_statement_signature, {row["id"]: row for row in transactions}.values()))
    if len(profile) < 2:
        return []
    account_id, account_type = transactions[0]["account_id"], transactions[0]["account_type"]
    groups = _account_groups(row for row in existing if row["account_type"] == account_type)
    if not profile - Counter(map(_statement_signature, groups.get(account_id, ()))):
        return []
    return [
        {"id": existing_id, "name": rows[0]["account"]}
        for existing_id, rows in groups.items()
        if existing_id != account_id and not profile - Counter(map(_statement_signature, rows))
    ]


def merge_duplicate_accounts(transactions, coverage, account_ids, keep_account_id):
    """Merge explicitly selected, identical account histories and preserve transfer links."""
    selected = set(account_ids)
    if len(selected) < 2 or keep_account_id not in selected or not any(
        selected <= {account["id"] for account in group["accounts"]}
        for group in duplicate_accounts(transactions)
    ):
        raise ValueError("These accounts no longer have identical transactions.")

    groups = _account_groups(transactions)
    target = defaultdict(list)
    for row in groups[keep_account_id]:
        target[_statement_signature(row)].append(dict(row))
    survivors = {row["id"]: row for rows in target.values() for row in rows}
    redirects = {}
    for account_id in sorted(selected - {keep_account_id}):
        positions = Counter()
        for row in groups[account_id]:
            signature = _statement_signature(row)
            kept = target[signature][positions[signature]]
            positions[signature] += 1
            redirects[row["id"]] = kept["id"]
            if row["notes"] and row["notes"] != kept["notes"]:
                kept["notes"] = " / ".join(dict.fromkeys(filter(None, (kept["notes"], row["notes"]))))
            if row.get("type_reviewed") and not kept.get("type_reviewed"):
                kept.update(type=row["type"], category=row["category"], type_reviewed=True)
            if row.get("transfer_pair") and not kept.get("transfer_pair"):
                kept["transfer_pair"] = row["transfer_pair"]

    survivors.update((row["id"], dict(row)) for row in transactions if row["account_id"] not in selected)
    for row in survivors.values():
        peer = row.get("transfer_pair")
        if peer in redirects:
            row["transfer_pair"] = redirects[peer]
    links = {row_id: row.get("transfer_pair") for row_id, row in survivors.items()}
    for row_id, row in survivors.items():
        peer = links[row_id]
        if peer and (links.get(peer) != row_id or survivors[peer]["account_id"] == row["account_id"]):
            row.pop("transfer_pair", None)
    relinked = deduplicate_transactions((), survivors.values())["transactions"]

    spans = {}
    for span in coverage:
        mapped = {**span, "account_id": keep_account_id} if span["account_id"] in selected else dict(span)
        spans[json.dumps(mapped, sort_keys=True)] = mapped
    return {"transactions": relinked, "coverage": list(spans.values()), "removed": len(redirects)}


def detect_recurring_charges(transactions):
    """Find series of similarly priced expenses spaced 25–35 days apart."""
    merchants = defaultdict(list)
    for row in sorted(transactions, key=lambda row: row["date"]):
        if row["type"] == "expense" and row["amount_cents"] > 0 and row["merchant"] != "Unknown merchant":
            merchants[_merchant_key(row["merchant"])].append(row)
    result = []
    for charges in merchants.values():
        chains = []
        for charge in charges:
            for chain in reversed(chains):
                previous = chain[-1]
                days = (date.fromisoformat(charge["date"]) - date.fromisoformat(previous["date"])).days
                tolerance = max(100, abs(chain[0]["amount_cents"]) * 0.05)
                if 25 <= days <= 35 and abs(charge["amount_cents"] - chain[0]["amount_cents"]) <= tolerance:
                    chain.append(charge)
                    break
            else:
                chains.append([charge])
        for chain in chains:
            if len(chain) >= 2:
                latest = chain[-1]
                result.append({
                    "merchant": latest["merchant"], "amount_cents": latest["amount_cents"],
                    "last_charged": latest["date"], "occurrences": len(chain),
                })
    return sorted(result, key=lambda charge: (charge["last_charged"], charge["amount_cents"]), reverse=True)


def export_csv(transactions):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=EXPORT_FIELDS)
    writer.writeheader()
    for row in transactions:
        record = {key: row[key] for key in EXPORT_FIELDS if key != "amount"}
        for field in ("merchant", "description", "account", "notes"):
            if record[field].lstrip().startswith(("=", "+", "-", "@")):
                record[field] = "'" + record[field]
        record["amount"] = f"{Decimal(row['amount_cents']) / 100:.2f}"
        writer.writerow(record)
    return output.getvalue()


def _month_shift(value, difference):
    year, month = divmod(value.year * 12 + value.month - 1 + difference, 12)
    return date(year, month + 1, 1)


def _summary(rows):
    categories, accounts = defaultdict(int), defaultdict(int)
    count = refunds = income = transaction_count = 0
    for row in rows:
        transaction_count += 1
        if row["type"] == "income":
            income -= row["amount_cents"]
        if row["type"] in {"expense", "refund"}:
            categories[row["category"]] += row["amount_cents"]
            accounts[row["account_id"]] += row["amount_cents"]
            count += row["type"] == "expense"
            if row["type"] == "refund":
                refunds -= row["amount_cents"]
    total = sum(categories.values())
    return {"total_cents": total, "expense_count": count, "transaction_count": transaction_count,
            "income_cents": income, "savings_cents": income - total, "refunds_cents": refunds,
            "categories": dict(categories), "accounts": dict(accounts)}


def _merge_coverage(spans):
    by_account = defaultdict(list)
    for span in spans:
        start, end = date.fromisoformat(span["start"]), date.fromisoformat(span["end"])
        by_account[span["account_id"]].append((start, end))
    for account, ranges in by_account.items():
        merged = []
        for start, end in sorted(ranges):
            if merged and (start - merged[-1][1]).days <= 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        for start, end in merged:
            yield account, start, end


def reporting_snapshot(transactions, today, month=None, account_ids=(), coverage=()):
    """Build dashboard metrics and precomputed chat comparisons in cents."""
    current = date.fromisoformat(today)
    active = date.fromisoformat((month or today[:7]) + "-01")
    filtered = [row for row in transactions if not account_ids or row["account_id"] in account_ids]
    account_names = {row["account_id"]: {"name": row["account"], "type": row["account_type"]}
                     for row in filtered}
    by_month = defaultdict(list)
    for row in filtered:
        by_month[row["date"][:7]].append(row)
    coverage_by_month = defaultdict(set)
    merged_coverage = list(_merge_coverage(coverage))
    for account, start, end in merged_coverage:
        if account_ids and account not in account_ids:
            continue
        pointer = start.replace(day=1)
        while pointer <= end:
            if start <= pointer and end >= _month_shift(pointer, 1) - timedelta(days=1):
                coverage_by_month[pointer.isoformat()[:7]].add(account)
            pointer = _month_shift(pointer, 1)

    monthly = {key: _summary(rows) for key, rows in sorted(by_month.items())}
    selected = monthly.get(active.isoformat()[:7], _summary(()))
    previous = monthly.get(_month_shift(active, -1).isoformat()[:7], _summary(()))
    month_before = _month_shift(current, -1)
    prev_day = min(current.day, calendar.monthrange(month_before.year, month_before.month)[1])
    prior_end = month_before.replace(day=prev_day)
    this_start = current.replace(day=1)

    def coverage_verified(start, end):
        covered = {account for account, lo, hi in merged_coverage if lo <= start and end <= hi}
        return bool(account_names) and set(account_names) <= covered

    same_period = {
        "current_start": this_start.isoformat(), "current_end": current.isoformat(),
        "prior_start": month_before.isoformat(), "prior_end": prior_end.isoformat(),
        "current_coverage_verified": coverage_verified(this_start, current),
        "prior_coverage_verified": coverage_verified(month_before, prior_end),
        "current": _summary(row for row in filtered if this_start.isoformat() <= row["date"] <= current.isoformat()),
        "prior": _summary(row for row in filtered if month_before.isoformat() <= row["date"] <= prior_end.isoformat()),
    }
    change = same_period["current"]["total_cents"] - same_period["prior"]["total_cents"]
    prior_total = same_period["prior"]["total_cents"]
    same_period["change_cents"] = change
    same_period["change_percent"] = round(change / prior_total * 100, 2) if prior_total > 0 else None
    same_period["category_changes_cents"] = {
        key: same_period["current"]["categories"].get(key, 0) - same_period["prior"]["categories"].get(key, 0)
        for key in CATEGORIES
    }
    recent_months = [_month_shift(current, offset).isoformat()[:7] for offset in range(-6, 0)]
    verified = [key for key in recent_months
                if account_names and set(account_names) <= coverage_by_month[key]]
    observed = [
        key for key in recent_months if key not in verified
        and account_names and set(account_names) <= {row["account_id"] for row in by_month[key]}
    ]
    included = sorted(verified + observed)
    recent_averages = {
        key: round(sum(monthly.get(period, {}).get("categories", {}).get(key, 0)
                       for period in included) / len(included))
        for key in CATEGORIES
    } if included else {}
    if recent_averages:
        combined = sum(monthly.get(period, {}).get("categories", {}).get(key, 0)
                       for period in included for key in ("dining", "groceries"))
        recent_averages["groceries_and_dining"] = round(combined / len(included))
    years = {key[:4] for key in monthly}
    years.update({str(active.year), str(active.year - 1)})
    yearly = {year: _summary(row for row in filtered if row["date"].startswith(year)) for year in sorted(years)}
    end_day = min(current.day, calendar.monthrange(current.year - 1, current.month)[1])
    prior_year_end = current.replace(year=current.year - 1, day=end_day)
    year_comparison = {
        "current_end": current.isoformat(), "prior_end": prior_year_end.isoformat(),
        "current": _summary(row for row in filtered if f"{current.year}-01-01" <= row["date"] <= current.isoformat()),
        "prior": _summary(row for row in filtered if f"{current.year - 1}-01-01" <= row["date"] <= prior_year_end.isoformat()),
    }
    positive = sum(value for value in selected["categories"].values() if value > 0)
    shares = {category: round(value / positive * 100, 2) for category, value in selected["categories"].items()
              if value > 0 and positive}
    return {
        "currency": "USD", "as_of": today, "selected_month": active.isoformat()[:7],
        "selected": selected, "previous": previous, "monthly": monthly, "yearly": yearly,
        "year_to_date": year_comparison, "account_labels": account_names, "category_shares_pct": shares,
        "recurring": detect_recurring_charges(filtered), "month_to_date": same_period,
        "statement_coverage": [
            {key: value for key, value in span.items() if key in {"account_id", "start", "end"}}
            for span in coverage if not account_ids or span["account_id"] in account_ids
        ],
        "months_with_full_coverage": {key: sorted(values) for key, values in coverage_by_month.items() if values},
        "six_month_averages": {"requested_months": recent_months, "included_months": included,
                               "unverified_months_with_activity": observed, "average_cents": recent_averages},
    }
