"""LedgerView's Streamlit interface."""

import calendar
import sqlite3
from datetime import date
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from static.finance import (
    categorize_transactions, clear_sample_transactions, deduplicate_transactions,
    duplicate_accounts, export_csv, is_test_fixture_ledger, matching_statement_accounts,
    merge_duplicate_accounts, parse_statement, reporting_snapshot,
)
from utils.ledger_store import LedgerConflict, empty_ledger, load_ledger, save_ledger
from utils.llm_agent import GroqClient
from utils.statement_import import (
    SAMPLE_DATE, TYPES, decode_statement, read_ledger_export, sample_ledger, sample_statements,
)

PAGES = (
    "Data upload", "Monthly overview", "Spend by category", "Spend by account",
    "Recurring charges", "Yearly overview", "Spending chat",
)
STORE = Path(__file__).resolve().parent / ".ledgerview" / "ledger.sqlite3"
COLORS = ("#684bd5", "#9679e5", "#4e9e91", "#df955d", "#5482ce", "#c86c9c", "#8779a8", "#d0aa52")
LOOPBACK_ADDRESSES = {"127.0.0.1", "::1", "localhost"}
MAX_FILE_BYTES = 15 * 1024 * 1024


@st.cache_data(show_spinner=False)
def demo_inputs():
    # Only bundled, fictional statements are cached across sessions.
    return sample_statements()


def money(cents):
    return f"{'-' if cents < 0 else ''}${abs(cents) / 100:,.2f}"


def account_type(kind):
    return "Credit card" if kind == "credit_card" else "Bank account"


def local_storage():
    return st.get_option("server.address") in LOOPBACK_ADDRESSES


def initialize():
    state = st.session_state
    if "session_ledger" not in state:
        state.session_ledger = empty_ledger()
    try:
        saved = load_ledger(STORE) if local_storage() else state.session_ledger
    except (sqlite3.Error, OSError, ValueError):
        st.error("The saved LedgerView ledger could not be opened.")
        st.stop()
    if "show_sample" not in state:
        state.show_sample = not saved["transactions"] or is_test_fixture_ledger(saved["transactions"])
        state.queue = {}
        state.visible_upload_ids = set()
        state.upload_version = 0
        state.chat = []
    return saved


def commit(saved, transactions, coverage):
    if local_storage():
        return save_ledger(STORE, transactions, coverage, saved["revision"])
    st.session_state.session_ledger = {
        "transactions": transactions, "coverage": coverage, "revision": saved["revision"] + 1,
    }
    return st.session_state.session_ledger


def reset_queue(show_sample):
    state = st.session_state
    state.queue = {}
    state.visible_upload_ids = set()
    state.upload_version += 1
    if state.show_sample != show_sample:
        state.chat = []
    state.show_sample = show_sample


def new_files(uploader_key):
    state = st.session_state
    current = {file.file_id: file for file in state[uploader_key] if file.size <= MAX_FILE_BYTES}
    for file_id in state.visible_upload_ids - current.keys():
        state.queue.pop(file_id, None)
    state.queue.update(current)
    state.visible_upload_ids = set(current)
    if state.queue and state.show_sample:
        state.show_sample = False
        state.chat = []


def clear_saved_sample(saved):
    if not saved["transactions"]:
        return saved
    result = clear_sample_transactions(saved["transactions"], saved["coverage"], demo_inputs())
    if not result["removed"]:
        return saved
    cleaned = commit(saved, result["transactions"], result["coverage"])
    st.toast(f"Cleared {result['removed']:,} saved sample transactions.")
    return cleaned


def display_transactions(transactions, empty_message):
    if not transactions:
        st.info(empty_message)
        return
    st.dataframe([
        {
            "Date": row["date"], "Merchant": row["merchant"], "Description": row["description"],
            "Category": row["category"].title(), "Amount": row["amount_cents"] / 100,
            "Account type": account_type(row["account_type"]), "Account": row["account"],
            "Type": row["type"].title(), "Notes": row["notes"],
        }
        for row in reversed(transactions)
    ], hide_index=True, column_config={"Amount": st.column_config.NumberColumn(format="dollar")})


def configure_statement(source, key, name):
    consolidated = read_ledger_export(source)
    if consolidated is not None:
        st.caption("LedgerView export. The file’s accounts, amount signs, and transaction types will be used.")
        return consolidated, []

    left, right = st.columns(2)
    account_key = f"account_{key}"
    account = left.text_input("Account name", value=Path(name).stem, key=account_key)
    card_name = any(word in name.casefold() for word in ("credit", "card"))
    kind = right.selectbox("Statement type", ("bank", "credit_card"), index=int(card_name),
                           format_func=account_type, key=f"kind_{key}")
    left, right = st.columns(2)
    date_order = left.selectbox("Date order", ("Month / day", "Day / month"), key=f"date_order_{key}")
    reverse_sign = right.checkbox("Reverse amount signs", key=f"reverse_{key}")
    dates = st.date_input("Statement coverage (optional)", value=(), key=f"coverage_{key}",
                          help="Enter the full period shown on the statement to verify spending averages.")
    if len(dates) == 1:
        raise ValueError("Choose both the start and end of the statement period.")
    parsed = parse_statement(source, account, kind, day_first=date_order == "Day / month", reverse_sign=reverse_sign)
    coverage = []
    if len(dates) == 2 and parsed["transactions"]:
        coverage.append({
            "account_id": parsed["transactions"][0]["account_id"], "start": dates[0].isoformat(),
            "end": dates[1].isoformat(),
        })
    parsed["transactions"] = categorize_transactions(parsed["transactions"])
    return parsed, coverage


def choose_existing_account(key, name):
    st.session_state[f"account_{key}"] = name


def gather_uploads(saved):
    parsed, coverage = [], []
    blocked = False
    for key, file in st.session_state.queue.items():
        with st.expander(file.name, expanded=True):
            try:
                source = decode_statement(file.getvalue())
                statement, spans = configure_statement(source, key, file.name)
            except (UnicodeError, ValueError) as error:
                st.error(str(error))
                blocked = True
                continue

            rows = statement["transactions"]
            if f"account_{key}" in st.session_state:
                matches = matching_statement_accounts(rows, [*saved["transactions"], *parsed])
                if matches:
                    st.warning("This statement matches transactions under a different account name.")
                    for index, match in enumerate(matches):
                        st.button(f"Use {match['name']}", key=f"choose_{key}_{index}",
                                  on_click=choose_existing_account, args=(key, match["name"]))
                    if not st.checkbox("Keep the entered account for these rows", key=f"separate_{key}"):
                        blocked = True
                        continue
            if statement["issues"]:
                issue = statement["issues"][0]
                st.warning(f"Skipped {len(statement['issues']):,} row(s). Line {issue['line']}: {issue['message']}.")
            if not rows:
                st.warning("This file has no usable transactions.")
            parsed.extend(rows)
            coverage.extend(spans)
    return parsed, coverage, blocked


def resolve_transfers(result):
    ambiguous = set(result["ambiguous"])
    adjusted = []
    resolved = True
    if ambiguous:
        st.subheader("Review possible transfers")
    for row in result["transactions"]:
        if row["id"] not in ambiguous:
            adjusted.append(row)
            continue
        label = f"{row['date']} · {row['merchant']} · {row['account']} · {money(row['amount_cents'])}"
        choice = st.selectbox(label, ("", *TYPES), format_func=lambda value: value.title() or "Choose type",
                              key=f"review_{st.session_state.upload_version}_{row['id']}")
        if not choice:
            adjusted.append(row)
            resolved = False
            continue
        category = row["category"]
        if choice == "income":
            category = "income"
        elif choice == "transfer" or category == "income":
            category = "other"
        adjusted.append({**row, "type": choice, "category": category, "type_reviewed": True})
    return adjusted, resolved


def merge_accounts(saved):
    groups = duplicate_accounts(saved["transactions"])
    if not groups:
        return
    st.subheader("Matching saved accounts")
    for index, group in enumerate(groups):
        names = {account["id"]: account["name"] for account in group["accounts"]}
        st.caption(f"{group['rows_per_account']:,} identical transactions per account")
        keep = st.selectbox("Account name to keep", list(names), index=None, format_func=names.get,
                            key=f"keep_{saved['revision']}_{index}")
        if st.button("Merge duplicates", disabled=keep is None, key=f"merge_{index}"):
            try:
                merged = merge_duplicate_accounts(saved["transactions"], saved["coverage"], names, keep)
                commit(saved, merged["transactions"], merged["coverage"])
            except (LedgerConflict, sqlite3.Error, OSError, ValueError) as error:
                st.error(str(error))
                return
            st.session_state.chat = []
            st.session_state.notice = f"Removed {merged['removed']:,} duplicate rows."
            st.rerun()


def upload_page(saved, active):
    state = st.session_state
    st.title("Data upload")
    left, right = st.columns((2, 1))
    with right:
        st.subheader("Before you upload")
        st.markdown(
            "- Add bank or credit card CSV exports up to 15 MB each.\n"
            "- Include a date and either an amount or debit and credit columns.\n"
            "- Bank purchases are usually negative and card purchases positive. "
            "Use **Reverse amount signs** if your statement uses the opposite format.\n"
            "- Reuse the same account name and type for repeated imports. "
            "LedgerView consolidated exports can also be reopened here."
        )
    with left:
        key = f"files_{state.upload_version}"
        st.file_uploader("Statement files", type="csv", accept_multiple_files=True,
                         on_change=new_files, args=(key,), key=key)
        st.button("Use sample data", on_click=reset_queue, args=(True,))
        st.button("Clear files", on_click=reset_queue, args=(False,))

        if state.queue:
            try:
                saved = clear_saved_sample(saved)
            except (LedgerConflict, sqlite3.Error, OSError, ValueError) as error:
                st.error(str(error))
                return
            parsed, spans, blocked = gather_uploads(saved)
        else:
            parsed, spans, blocked = [], [], False

    if not state.show_sample:
        merge_accounts(saved)

    st.subheader("Consolidated transactions")
    if not state.queue:
        st.caption("Sample data" if state.show_sample else "Saved uploads")
        display_transactions(active["transactions"], "Add a CSV to see consolidated transactions here.")
        return

    result = deduplicate_transactions(parsed, saved["transactions"])
    preview, resolved = resolve_transfers(result)
    st.caption(
        f"Import preview · {len(result['added']):,} new · {result['duplicates']:,} duplicates skipped · "
        f"{result['matched']:,} transfer pairs linked"
    )
    can_save = bool(result["added"] or spans or result["matched"] or result["ambiguous"])
    if st.button("Confirm import", type="primary", disabled=blocked or not resolved or not can_save):
        coverage = [dict(items) for items in dict.fromkeys(
            tuple(sorted(span.items())) for span in [*saved["coverage"], *spans]
        )]
        try:
            commit(saved, preview, coverage)
        except (LedgerConflict, sqlite3.Error, OSError) as error:
            st.error(str(error))
            return
        reset_queue(False)
        state.chat = []
        state.notice = f"Saved {len(result['added']):,} new transactions."
        st.rerun()
    display_transactions(preview, "No usable transactions in this preview.")


def report_scope(page, ledger, as_of):
    rows = ledger["transactions"]
    accounts = {row["account_id"]: row["account"] for row in rows}
    current_month = as_of[:7]
    months = {row["date"][:7] for row in rows}
    years = sorted({month[:4] for month in months} | {as_of[:4]}, reverse=True)
    period, account = st.columns(2)
    if page == "Yearly overview":
        year = period.selectbox("Year", years)
        month = f"{year}-01"
    elif page in ("Monthly overview", "Spend by category", "Spend by account"):
        options = sorted(
            {f"{year}-{number:02d}" for year in years for number in range(1, 13)
             if f"{year}-{number:02d}" <= current_month} | months | {current_month},
            reverse=True,
        )
        default = current_month if current_month in months or not months else max(months)
        month = period.selectbox("Month", options, index=options.index(default), format_func=month_label)
    else:
        month = current_month
    account_id = account.selectbox(
        "Account", ["", *sorted(accounts, key=accounts.get)],
        format_func=lambda key: accounts[key] if key else "All accounts",
    )
    return month, account_id, reporting_snapshot(
        rows, as_of, month, [account_id] if account_id else [], ledger["coverage"],
    )


def month_label(month):
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def show_metrics(current, prior, comparison):
    columns = st.columns(4)
    for index, (label, field, delta_color) in enumerate((
        ("Income", "income_cents", "normal"), ("Total spend", "total_cents", "inverse"),
        ("Savings", "savings_cents", "normal"),
    )):
        amount = current.get(field, 0)
        delta = None
        if prior.get("transaction_count"):
            previous = prior[field]
            change = amount - previous
            delta = ("+" if change > 0 else "") + money(change)
            if previous > 0:
                delta += f" ({change / previous:+.1%})"
        columns[index].metric(label, money(amount), delta=delta, delta_color=delta_color)
    columns[3].metric("Total transactions", f"{current.get('transaction_count', 0):,}")
    st.caption(f"Compared with {comparison}." if prior.get("transaction_count") else f"No transactions to compare for {comparison}.")


def chart_layout(fig, *, currency_axis=False):
    fig.update_layout(margin=dict(l=12, r=12, t=12, b=16), height=350)
    if currency_axis:
        fig.update_yaxes(tickprefix="$", tickformat=",.0f")
    st.plotly_chart(fig)


def month_series(report, year):
    return [
        report["monthly"].get(f"{year}-{month:02d}", {}).get("total_cents", 0) / 100
        for month in range(1, 13)
    ]


def monthly_page(report, month, account_id, ledger):
    selected = date.fromisoformat(f"{month}-01")
    previous_month = selected.replace(month=selected.month - 1) if selected.month > 1 else selected.replace(
        year=selected.year - 1, month=12,
    )
    show_metrics(report["selected"], report["previous"], month_label(previous_month.isoformat()[:7]))
    left, right = st.columns((2, 1))
    with left:
        st.subheader("Spending by month")
        fig = go.Figure(go.Bar(
            x=list(calendar.month_abbr)[1:], y=month_series(report, selected.year),
            marker_color=[COLORS[0] if num == selected.month else "#D7CBF7" for num in range(1, 13)],
            hovertemplate="%{x}: $%{y:,.2f}<extra></extra>",
        ))
        chart_layout(fig, currency_axis=True)
    with right:
        st.subheader("Top categories")
        rows = sorted(report["selected"]["categories"].items(), key=lambda item: item[1], reverse=True)
        if rows:
            st.dataframe([{"Category": label.title(), "Spend": cents / 100} for label, cents in rows[:5]],
                         hide_index=True, column_config={"Spend": st.column_config.NumberColumn(format="dollar")})
        else:
            st.info("No spending for this period.")
    st.subheader("Recent transactions")
    rows = [row for row in ledger["transactions"] if row["date"].startswith(month)
            and (not account_id or row["account_id"] == account_id)]
    display_transactions(rows[-6:], "No transactions for this period.")


def yearly_page(report, month, as_of):
    year = int(month[:4])
    current_year = str(year) == as_of[:4]
    if current_year:
        current, prior = report["year_to_date"]["current"], report["year_to_date"]["prior"]
        label = f"the same elapsed period in {year - 1}"
    else:
        current, prior = report["yearly"].get(str(year), {}), report["yearly"].get(str(year - 1), {})
        label = str(year - 1)
    show_metrics(current, prior, label)
    st.subheader("Monthly spending comparison")
    months = list(calendar.month_abbr)[1:]
    figure = go.Figure([
        go.Bar(name=str(year - 1), x=months, y=month_series(report, year - 1), marker_color="#D7CBF7"),
        go.Bar(name=str(year), x=months, y=month_series(report, year), marker_color=COLORS[0]),
    ])
    figure.update_layout(barmode="group")
    chart_layout(figure, currency_axis=True)


def category_page(report):
    rows = sorted(report["selected"]["categories"].items(), key=lambda item: item[1], reverse=True)
    if not rows:
        st.info("No spending for this period.")
        return
    shares = report["category_shares_pct"]
    positive = [(label.title(), cents / 100) for label, cents in rows if cents > 0]
    left, right = st.columns((2, 1))
    with left:
        if positive:
            labels, amounts = zip(*positive)
            chart_layout(go.Figure(go.Pie(labels=labels, values=amounts, hole=.65, marker_colors=COLORS)))
        else:
            st.info("The donut chart shows categories with positive net spending.")
    with right:
        st.dataframe([
            {"Category": label.title(), "Spend": cents / 100, "Share": shares.get(label, 0) / 100}
            for label, cents in rows
        ], hide_index=True, column_config={
            "Spend": st.column_config.NumberColumn(format="dollar"),
            "Share": st.column_config.NumberColumn(format="percent"),
        })
        st.caption("Shares are based on categories with positive net spending.")


def account_page(report):
    spending = report["selected"]["accounts"]
    rows = [
        {"Account": account["name"], "Type": account_type(account["type"]), "Spend": spending.get(key, 0) / 100}
        for key, account in report["account_labels"].items()
    ]
    if not rows:
        st.info("Import statements to compare accounts.")
        return
    rows.sort(key=lambda row: row["Spend"], reverse=True)
    st.metric("Consolidated spending", money(report["selected"]["total_cents"]))
    chart_layout(go.Figure(go.Bar(
        x=[row["Account"] for row in rows], y=[row["Spend"] for row in rows], marker_color=COLORS[0],
    )), currency_axis=True)
    st.dataframe(rows, hide_index=True, column_config={"Spend": st.column_config.NumberColumn(format="dollar")})


def recurring_page(report):
    rows = report["recurring"]
    if not rows:
        st.info("No recurring charges were detected.")
        return
    st.caption("At least two similarly priced charges from the same merchant, 25–35 days apart.")
    st.dataframe([
        {
            "Merchant": row["merchant"], "Latest amount": row["amount_cents"] / 100,
            "Last charged": row["last_charged"], "Occurrences": row["occurrences"],
        }
        for row in rows
    ], hide_index=True, column_config={"Latest amount": st.column_config.NumberColumn(format="dollar")})


def chat_metrics(report, dataset):
    aliases = {key: f"Account {index}" for index, key in enumerate(report["account_labels"], 1)}

    def summary(value):
        return {**value, "accounts": {aliases[key]: amount for key, amount in value["accounts"].items()}}

    def comparison(value):
        return {**value, "current": summary(value["current"]), "prior": summary(value["prior"])}

    return {
        **report, "dataset": dataset,
        "account_labels": {alias: report["account_labels"][key]["type"] for key, alias in aliases.items()},
        "selected": summary(report["selected"]), "previous": summary(report["previous"]),
        "monthly": {period: summary(value) for period, value in report["monthly"].items()},
        "yearly": {period: summary(value) for period, value in report["yearly"].items()},
        "month_to_date": comparison(report["month_to_date"]), "year_to_date": comparison(report["year_to_date"]),
        "statement_coverage": [
            {**span, "account_id": aliases[span["account_id"]]}
            for span in report["statement_coverage"] if span["account_id"] in aliases
        ],
        "months_with_full_coverage": {
            period: [aliases[key] for key in keys if key in aliases]
            for period, keys in report["months_with_full_coverage"].items()
        },
    }


def chat_page(report, dataset):
    st.caption("Chat sends your question and derived spending metrics to Groq.")
    history_key = (dataset, tuple(report["account_labels"]))
    state = st.session_state
    if state.get("chat_scope") != history_key:
        state.chat_scope = history_key
        state.chat = []
    for message in state.chat:
        with st.chat_message("assistant" if message["role"] == "error" else message["role"]):
            if message["role"] == "error":
                st.warning(message["content"])
            else:
                st.text(message["content"])
    if not report["account_labels"]:
        st.info("Import statements or use sample data to start chatting.")
        return
    left, right = st.columns(2)
    question = None
    if left.button("What changed this month?"):
        question = "What changed this month?"
    if right.button("Average groceries and dining over 6 months"):
        question = "What was my average spending on groceries and dining over the last six months?"
    typed_question = st.chat_input("Ask about your spending", max_chars=2000)
    question = question or typed_question
    if not question or not question.strip():
        return
    history = [message for message in state.chat if message["role"] != "error"][-8:]
    state.chat.append({"role": "user", "content": question.strip()})
    with st.spinner("Reviewing the spending figures…"):
        result = GroqClient().answer(question.strip(), chat_metrics(report, dataset), history)
    state.chat.append({"role": "error" if result.error else "assistant", "content": result.error or result.answer})
    st.rerun()


def main():
    st.set_page_config(page_title="LedgerView — Financial Tracker", layout="wide")
    saved = initialize()
    state = st.session_state
    active = sample_ledger(demo_inputs()) if state.show_sample else saved
    dataset = "Sample data" if state.show_sample else "Uploaded data"
    as_of = SAMPLE_DATE if state.show_sample else date.today().isoformat()
    with st.sidebar:
        st.title("LedgerView")
        page = st.radio("Workspace", PAGES)
        st.caption(dataset)
        if active["transactions"]:
            st.download_button(
                "Export CSV", export_csv(active["transactions"]),
                "sample-transactions.csv" if state.show_sample else "consolidated-transactions.csv", "text/csv",
            )
    if notice := state.pop("notice", None):
        st.success(notice)
    if page == "Data upload":
        upload_page(saved, active)
        return
    state.visible_upload_ids = set()
    st.title(page)
    month, account_id, report = report_scope(page, active, as_of)
    if page == "Monthly overview":
        monthly_page(report, month, account_id, active)
    elif page == "Yearly overview":
        yearly_page(report, month, as_of)
    elif page == "Spend by category":
        category_page(report)
    elif page == "Spend by account":
        account_page(report)
    elif page == "Recurring charges":
        recurring_page(report)
    elif page == "Spending chat":
        chat_page(report, dataset)


if __name__ == "__main__":
    main()
