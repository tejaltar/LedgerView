import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from static.finance import deduplicate_transactions, export_csv, reporting_snapshot
from utils.ledger_store import LedgerConflict, load_ledger, save_ledger
from utils.llm_agent import ChatResult
from utils.statement_import import read_ledger_export, sample_ledger, sample_statements

ROOT = Path(__file__).resolve().parents[1]


class StreamlitMigrationTests(unittest.TestCase):
    def test_export_restores_account_types_signs_and_reporting(self):
        demo = sample_ledger(sample_statements())
        result = read_ledger_export(export_csv(demo["transactions"]))
        self.assertFalse(result["issues"])
        self.assertEqual(len(result["transactions"]), 567)
        restored = deduplicate_transactions(result["transactions"])["transactions"]
        before = reporting_snapshot(demo["transactions"], "2026-12-13")
        after = reporting_snapshot(restored, "2026-12-13")
        self.assertEqual(before["selected"], after["selected"])
        self.assertEqual(before["year_to_date"], after["year_to_date"])

    def test_sqlite_rejects_an_outdated_revision(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            self.assertEqual(load_ledger(path)["revision"], 0)
            save_ledger(path, [{"id": "first"}], [], 0)
            with self.assertRaises(LedgerConflict):
                save_ledger(path, [{"id": "second"}], [], 0)
            self.assertEqual(load_ledger(path)["transactions"], [{"id": "first"}])

    def test_upload_preview_confirm_and_dashboard_totals(self):
        fixture = (ROOT / "tests" / "fixtures" / "test-bank-statement.csv").read_bytes()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            with patch(
                "utils.ledger_store.load_ledger", side_effect=lambda _: load_ledger(path)
            ), patch(
                "utils.ledger_store.save_ledger", side_effect=lambda _, *args: save_ledger(path, *args)
            ):
                app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.radio[0].value, "Data upload")
                self.assertEqual(len(app.dataframe[0].value), 567)
                app.file_uploader[0].upload("test-bank-statement.csv", fixture, "text/csv").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.dataframe[0].value), 10)
                self.assertFalse(path.exists())

                next(button for button in app.button if button.label == "Confirm import").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(len(load_ledger(path)["transactions"]), 10)
                self.assertNotIn("test-bank-statement.csv", path.read_bytes().decode(errors="ignore"))
                app.radio[0].set_value("Monthly overview").run()
                self.assertEqual([metric.label for metric in app.metric],
                                 ["Income", "Total spend", "Savings", "Total transactions"])
                self.assertEqual([metric.value for metric in app.metric[:3]], ["$2,850.00", "$208.25", "$2,641.75"])

    def test_chat_keeps_raw_transactions_out_of_the_groq_request(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "test"}), patch(
            "utils.llm_agent.GroqClient.answer", return_value=ChatResult(answer="Sample response."),
        ) as answer, patch("utils.ledger_store.load_ledger", return_value={"transactions": [], "coverage": [], "revision": 0}):
            app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run()
            app.radio[0].set_value("Spending chat").run()
            app.chat_input[0].set_value("How much did I spend?").run()
            self.assertFalse(app.exception)
            question, metrics, history = answer.call_args.args
            self.assertEqual(question, "How much did I spend?")
            self.assertEqual(history, [])
            self.assertEqual(set(metrics["account_labels"]), {"Account 1", "Account 2", "Account 3"})
            self.assertNotIn("transactions", metrics)
            self.assertTrue(any(message.value == "Sample response." for message in app.text))
