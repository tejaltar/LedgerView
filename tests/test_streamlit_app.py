import json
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
                self.assertEqual(app.session_state["workspace_tab"], "Data upload")
                self.assertEqual([tab.label for tab in app.tabs], [
                    "Data upload", "Monthly overview", "Yearly overview", "Recurring charges", "AI Assistant",
                ])
                self.assertFalse(app.sidebar.radio)
                self.assertEqual(len(app.dataframe[0].value), 567)
                self.assertEqual([button.proto.label for button in app.tabs[0].get("download_button")],
                                 ["Export Consolidated Transactions CSV"])
                app.file_uploader[0].upload("test-bank-statement.csv", fixture, "text/csv").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.dataframe[0].value), 10)
                self.assertFalse(path.exists())

                next(button for button in app.button if button.label == "Confirm import").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(len(load_ledger(path)["transactions"]), 10)
                self.assertNotIn("test-bank-statement.csv", path.read_bytes().decode(errors="ignore"))
                app.session_state["workspace_tab"] = "Monthly overview"
                app.run()
                self.assertFalse(app.get("download_button"))
                self.assertEqual([metric.label for metric in app.metric],
                                 ["Income", "Total spend", "Savings", "Total transactions"])
                self.assertEqual([metric.value for metric in app.metric[:3]], ["$2,850.00", "$208.25", "$2,641.75"])
                trend = json.loads(app.get("plotly_chart")[0].proto.spec)["data"]
                self.assertEqual(trend[1]["y"][-2:], [-118.38, 2641.75])
                self.assertIsNone(trend[1]["y"][0])

    def test_monthly_breakdown_uses_fixed_donut_and_bar_charts(self):
        with patch("utils.ledger_store.load_ledger", return_value={"transactions": [], "coverage": [], "revision": 0}):
            app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run()
            app.session_state["workspace_tab"] = "Monthly overview"
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual([heading.value for heading in app.subheader],
                             ["Spending and savings by month", "Spend by category", "Spend by account"])
            self.assertFalse(app.dataframe)

            self.assertEqual([box.label for box in app.selectbox], ["Month", "Account"])
            charts = [json.loads(chart.proto.spec)["data"] for chart in app.get("plotly_chart")]
            traces = [chart[0] for chart in charts]
            self.assertEqual([trace["type"] for trace in traces], ["bar", "pie", "bar"])
            self.assertEqual([trace["name"] for trace in charts[0]], ["Spending", "Savings"])
            self.assertEqual(charts[0][1]["type"], "scatter")
            self.assertEqual(charts[0][1]["y"][-2:], [1648.49, 2410.39])
            self.assertGreater(traces[1]["hole"], 0)
            self.assertIn("Housing", traces[1]["labels"])
            self.assertIn("Everyday Checking", traces[2]["y"])

            app.session_state["workspace_tab"] = "Yearly overview"
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual([heading.value for heading in app.subheader],
                             ["Monthly spending and savings comparison"])
            charts = app.get("plotly_chart")
            self.assertEqual(len(charts), 1)
            comparison = json.loads(charts[0].proto.spec)
            self.assertEqual(comparison["layout"]["barmode"], "group")
            self.assertEqual(comparison["layout"]["xaxis"]["matches"], "x2")
            self.assertEqual([label["text"] for label in comparison["layout"]["annotations"]],
                             ["Spending", "Savings"])
            traces = comparison["data"]
            self.assertEqual([trace["name"] for trace in traces], ["2025", "2026", "2025", "2026"])
            self.assertEqual([trace["showlegend"] for trace in traces], [True, True, False, False])
            self.assertEqual(traces[3]["y"][-1], 2410.39)

    def test_chat_keeps_raw_transactions_out_of_the_groq_request(self):
        reply = "**Summary**\n\n- Spending was $50.00."
        with patch.dict(os.environ, {"GROQ_API_KEY": "test"}), patch(
            "utils.llm_agent.GroqClient.answer", return_value=ChatResult(answer=reply),
        ) as answer, patch("utils.ledger_store.load_ledger", return_value={"transactions": [], "coverage": [], "revision": 0}):
            app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run()
            app.session_state["workspace_tab"] = "AI Assistant"
            app.run()
            app.chat_input[0].set_value("How much did I spend?").run()
            self.assertFalse(app.exception)
            question, metrics, history = answer.call_args.args
            self.assertEqual(question, "How much did I spend?")
            self.assertEqual(history, [])
            self.assertEqual(set(metrics["account_labels"]), {"Account 1", "Account 2", "Account 3"})
            self.assertNotIn("transactions", metrics)
            self.assertIn(r"**Summary**" + "\n\n" + r"- Spending was \$50.00.",
                          [message.value for message in app.markdown])

    def test_monthly_chat_shows_precomputed_figures_and_dates(self):
        with patch("utils.llm_agent.GroqClient.answer") as answer, patch(
            "utils.ledger_store.load_ledger", return_value={"transactions": [], "coverage": [], "revision": 0},
        ):
            app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run()
            app.session_state["workspace_tab"] = "AI Chat"
            app.run()
            self.assertEqual(app.session_state["workspace_tab"], "AI Assistant")
            next(button for button in app.button if button.label == "What changed this month?").click().run()
            self.assertFalse(app.exception)
            text = next(message.value for message in app.markdown if "**Month-to-date spending**" in message.value)
            self.assertIn("Dec 1–13, 2026 vs. Nov 1–13, 2026", text)
            self.assertIn(r"**\$513.74** (24.8%)", text)
            self.assertIn(r"from \$2,075.87 to \$2,589.61", text)
            self.assertNotIn("coverage is unverified", text)
            answer.assert_not_called()
