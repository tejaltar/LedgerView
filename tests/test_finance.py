import csv
import io
import unittest
from pathlib import Path

from static.finance import (
    categorize_transactions,
    clear_sample_transactions,
    deduplicate_transactions,
    detect_recurring_charges,
    duplicate_accounts,
    export_csv,
    is_test_fixture_ledger,
    matching_statement_accounts,
    merge_duplicate_accounts,
    parse_statement,
    reporting_snapshot,
)

ROOT = Path(__file__).resolve().parents[1]


def statement(account, kind, text):
    return categorize_transactions(parse_statement(text, account, kind)["transactions"])


class FinanceTests(unittest.TestCase):
    def test_startup_recognizes_only_the_exact_test_fixture(self):
        test_csv = (ROOT / "tests" / "fixtures" / "test-bank-statement.csv").read_text()
        fixture = statement("Renamed Checking", "bank", test_csv)
        ordinary = statement("Other Checking", "bank", "Date,Description,Amount\n2026-12-12,Pharmacy,-10")
        self.assertTrue(is_test_fixture_ledger(fixture))
        self.assertFalse(is_test_fixture_ledger(fixture[:-1]))
        self.assertFalse(is_test_fixture_ledger(fixture + ordinary))
        self.assertFalse(is_test_fixture_ledger(ordinary))

    def test_purchase_and_refund_count_once_when_card_is_paid(self):
        bank = statement("Checking", "bank", """Date,Description,Amount
2026-05-12,Credit card payment,-85
2026-05-16,Transfer to savings,-200
""")
        savings = statement("Savings", "bank", """Date,Description,Amount
2026-05-17,Transfer from checking,200
""")
        card = statement("Explorer", "credit_card", """Date,Merchant,Description,Amount
2026-05-09,Whole Foods,Grocery purchase,85
2026-05-13,Explorer,Online payment,-85
2026-05-17,Whole Foods,Merchant refund,-20
""")
        processed = deduplicate_transactions(bank + savings + card)
        self.assertEqual(processed["matched"], 2)
        self.assertEqual(deduplicate_transactions(card, processed["transactions"])["duplicates"], 3)
        report = reporting_snapshot(processed["transactions"], "2026-05-31")
        self.assertEqual(report["selected"]["total_cents"], 6500)
        self.assertEqual(report["selected"]["expense_count"], 1)
        self.assertEqual(report["selected"]["categories"], {"groceries": 6500})

    def test_equal_expenses_and_ambiguous_transfer_keep_separate_rows(self):
        bank = statement("Checking", "bank", """Date,Description,Amount
2026-05-01,Coffee,-5
2026-05-01,Coffee,-5
2026-05-02,Transfer,-200
""")
        savings_a = statement("Savings A", "bank", "Date,Description,Amount\n2026-05-02,Transfer,200")
        savings_b = statement("Savings B", "bank", "Date,Description,Amount\n2026-05-02,Transfer,200")
        result = deduplicate_transactions(bank + savings_a + savings_b)
        self.assertEqual(len(result["transactions"]), 5)
        self.assertEqual(len(result["ambiguous"]), 3)
        self.assertEqual(result["matched"], 0)
        self.assertEqual(deduplicate_transactions(bank, result["transactions"])["duplicates"], 3)

    def test_csv_variants_and_export(self):
        result = parse_statement(
            "Posting Date;Description;Debit;Credit\n13/05/2026;=Store;10.50;\n14/05/2026;Deposit;;1,200\nbad;Store;9;",
            "Checking", "bank", day_first=True,
        )
        self.assertEqual([row["amount_cents"] for row in result["transactions"]], [1050, -120000])
        self.assertEqual(len(result["issues"]), 1)
        exported = list(csv.DictReader(io.StringIO(export_csv(categorize_transactions(result["transactions"])))))
        self.assertEqual(exported[0]["description"], "'=Store")
        self.assertEqual(exported[0]["amount"], "10.50")

    def test_recurring_series_ignores_unrelated_amount_and_refund(self):
        card = statement("Explorer", "credit_card", """Date,Merchant,Description,Amount
2026-01-10,Spotify,Subscription,12.99
2026-02-08,Spotify,Subscription,13.09
2026-02-10,Spotify,Subscription,73.10
2026-03-08,Spotify,Merchant refund,-13.09
2026-03-10,Spotify,Subscription,13.49
""")
        self.assertEqual(detect_recurring_charges(card), [{
            "merchant": "Spotify", "amount_cents": 1349, "last_charged": "2026-03-10", "occurrences": 3,
        }])

    def test_coverage_merges_adjacent_ranges_and_does_not_assume_missing_months(self):
        bank = statement("Checking", "bank", """Date,Merchant,Description,Amount
2026-01-15,Trader Joes Market,Grocery,-100
2026-02-13,Juniper Bistro,Restaurant,-70
2026-03-09,Juniper Bistro,Restaurant,-50
""")
        account = bank[0]["account_id"]
        coverage = [{"account_id": account, "start": start, "end": end} for start, end in (
            ("2026-01-01", "2026-01-10"), ("2026-01-11", "2026-02-28"),
        )]
        report = reporting_snapshot(bank, "2026-04-15", coverage=coverage)
        self.assertEqual(report["six_month_averages"]["included_months"], ["2026-01", "2026-02", "2026-03"])
        self.assertEqual(report["six_month_averages"]["unverified_months_with_activity"], ["2026-03"])
        self.assertEqual(report["six_month_averages"]["average_cents"]["groceries_and_dining"], 7333)
        self.assertEqual(report["month_to_date"]["prior"]["total_cents"], 5000)
        self.assertFalse(report["month_to_date"]["current_coverage_verified"])
        self.assertFalse(report["month_to_date"]["prior_coverage_verified"])

        report = reporting_snapshot(bank, "2026-02-15", coverage=coverage)
        self.assertTrue(report["month_to_date"]["current_coverage_verified"])
        self.assertTrue(report["month_to_date"]["prior_coverage_verified"])

    def test_sample_statements_exercise_all_dashboard_metrics(self):
        rows, coverage = [], []
        for file in (ROOT / "static" / "sample").glob("*.csv"):
            kind = "credit_card" if file.stem.startswith("credit") else "bank"
            account = "credit" if kind == "credit_card" else "checking" if file.stem == "housing-and-salary" else file.stem
            parsed = parse_statement(file.read_text(), account, kind)
            self.assertEqual(parsed["issues"], [])
            rows.extend(categorize_transactions(parsed["transactions"]))
            coverage.append({
                "account_id": parsed["transactions"][0]["account_id"],
                "start": "2025-01-01", "end": "2026-12-13",
            })
        combined = deduplicate_transactions(rows)
        self.assertGreater(combined["duplicates"], 0)
        self.assertEqual(combined["matched"], 47)
        self.assertEqual(combined["ambiguous"], [])
        report = reporting_snapshot(combined["transactions"], "2026-12-13", coverage=coverage)
        self.assertEqual(len(report["account_labels"]), 3)
        self.assertEqual(set(report["yearly"]), {"2025", "2026"})
        self.assertEqual(len(report["six_month_averages"]["included_months"]), 6)
        self.assertGreater(report["category_shares_pct"]["groceries"], 0)
        self.assertEqual(report["selected"]["categories"]["housing"], 155000)
        self.assertEqual(report["selected"]["income_cents"], 500000)
        self.assertEqual(report["previous"]["income_cents"], 475000)
        self.assertEqual(report["selected"]["savings_cents"], 500000 - report["selected"]["total_cents"])
        self.assertTrue(report["recurring"])

    def test_income_and_savings_compare_month_and_same_elapsed_year(self):
        checking = statement("Checking", "bank", """Date,Description,Amount
2025-03-05,Salary deposit,1500
2025-03-07,Housing rent,-900
2025-04-25,Salary deposit,500
2026-02-05,Salary deposit,1600
2026-02-07,Housing rent,-950
2026-03-05,Salary deposit,1800
2026-03-07,Housing rent,-1000
2026-03-08,Merchant refund,50
2026-03-09,Transfer to savings,-200
2026-03-10,Credit card payment,-250
""")
        report = reporting_snapshot(checking, "2026-03-15")
        self.assertEqual((report["selected"]["income_cents"], report["selected"]["savings_cents"]),
                         (180000, 85000))
        self.assertEqual((report["previous"]["income_cents"], report["previous"]["savings_cents"]),
                         (160000, 65000))
        self.assertEqual(report["year_to_date"]["current"]["savings_cents"], 150000)
        self.assertEqual(report["year_to_date"]["prior"]["savings_cents"], 60000)
        self.assertEqual(report["yearly"]["2025"]["savings_cents"], 110000)

    def test_recover_duplicate_sample_accounts_under_new_names(self):
        original, renamed = [], []
        for name, replacement, kind in (
            ("checking", "Chase checking", "bank"),
            ("credit", "Chase credit", "credit_card"),
            ("savings", "SoFi Savings", "bank"),
        ):
            csv_text = (ROOT / "static" / "sample" / f"{name}.csv").read_text()
            original.extend(statement(name, kind, csv_text))
            renamed.extend(statement(replacement, kind, csv_text))
        first = deduplicate_transactions(original)["transactions"]
        doubled = deduplicate_transactions(renamed, first)["transactions"]
        self.assertEqual(len(doubled), 1082)
        groups = duplicate_accounts(doubled)
        self.assertEqual(len(groups), 3)
        coverage = [{"account_id": "bank:checking", "start": "2025-01-01", "end": "2026-12-13"}]
        for group in groups:
            ids = [row["id"] for row in group["accounts"]]
            keep = next(row["id"] for row in group["accounts"] if " " in row["name"])
            result = merge_duplicate_accounts(doubled, coverage, ids, keep)
            doubled, coverage = result["transactions"], result["coverage"]
        self.assertEqual(len(doubled), 541)
        self.assertEqual({row["account"] for row in doubled}, {"Chase checking", "Chase credit", "SoFi Savings"})
        self.assertEqual(coverage[0]["account_id"], "bank:chase checking")
        self.assertTrue(all(row.get("transfer_pair") for row in doubled if row["type"] == "transfer"))
        self.assertEqual(reporting_snapshot(doubled, "2026-12-13")["selected"]["total_cents"],
                         reporting_snapshot(first, "2026-12-13")["selected"]["total_cents"])
        old_credit = [row for row in original if row["account"] == "credit"]
        self.assertEqual(matching_statement_accounts(old_credit[-10:], doubled),
                         [{"id": "credit_card:chase credit", "name": "Chase credit"}])
        self.assertEqual(deduplicate_transactions(renamed, doubled)["duplicates"], 541)

    def test_shared_charges_are_not_enough_to_merge_different_account_histories(self):
        csv_text = "Date,Description,Amount\n2026-05-01,Cafe,10\n2026-05-02,Store,20\n"
        first = statement("Card A", "credit_card", csv_text + "2026-05-03,Store,5\n")
        second = statement("Card B", "credit_card", csv_text + "2026-05-03,Store,6\n")
        self.assertEqual(duplicate_accounts(first + second), [])
        self.assertEqual(matching_statement_accounts(second[:2], first), [
            {"id": "credit_card:card a", "name": "Card A"},
        ])
        with self.assertRaises(ValueError):
            merge_duplicate_accounts(first + second, (), ["credit_card:card a", "credit_card:card b"], "credit_card:card a")

    def test_upload_clears_saved_sample_copies_and_preserves_other_transactions(self):
        originals, saved = [], []
        for name, kind in (("checking", "bank"), ("credit", "credit_card"), ("savings", "bank"),
                           ("credit-overlap", "credit_card")):
            csv_text = (ROOT / "static" / "sample" / f"{name}.csv").read_text()
            originals.append(statement(name, kind, csv_text))
            saved.extend(statement(f"Renamed {name}", kind, csv_text))
        test_csv = (ROOT / "tests" / "fixtures" / "test-bank-statement.csv").read_text()
        saved.extend(statement("Renamed checking", "bank", test_csv))
        real = statement("My card", "credit_card", "Date,Merchant,Description,Amount\n2026-12-12,Netflix,Subscription,17.99")
        saved.extend(real)
        saved = deduplicate_transactions(saved)["transactions"]
        coverage = [
            {"account_id": "bank:renamed checking", "start": "2026-11-01", "end": "2026-12-12"},
            {"account_id": "bank:renamed savings", "start": "2025-01-01", "end": "2026-12-13"},
        ]
        cleaned = clear_sample_transactions(saved, coverage, originals)
        self.assertEqual(cleaned["removed"], sum(map(len, originals)))
        self.assertEqual(len(cleaned["transactions"]), 11)
        self.assertIn(real[0]["id"], {row["id"] for row in cleaned["transactions"]})
        self.assertEqual(cleaned["coverage"], coverage[:1])
        self.assertEqual(clear_sample_transactions(cleaned["transactions"], cleaned["coverage"], originals)["removed"], 0)


if __name__ == "__main__":
    unittest.main()
