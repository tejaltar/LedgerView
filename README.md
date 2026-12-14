# LedgerView

A Streamlit financial tracker for bank and credit card CSVs. It consolidates transactions into one ledger, shows spending dashboards, exports the data as CSV, and uses Groq to power the AI Assistant.

## Run locally

From the project folder, use Python 3.10 or newer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run streamlit_app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501). LedgerView opens with fictional statements when no other uploads have been saved. **Use sample data** also loads the demo on demand.

## Import and review statements

1. Open **Data upload** and add one or more CSVs up to 15 MB each. Use a date and either a signed amount or debit and credit columns.
2. Assign each CSV an account name and type. Reuse an account name for statements from the same account. A signed bank export normally shows spending as negative and a signed credit card export shows spending as positive. Use **Reverse amount signs** if the file uses the opposite convention.
3. Review the automatically consolidated preview, resolve flagged transfers and matching accounts, and select **Confirm import**. **Clear files** clears the queue or closes the sample view. **Export Consolidated Transactions CSV** downloads the saved ledger or the active sample from the **Data upload** tab.
4. Use the tabs across the top to explore the monthly and yearly overviews, recurring charges, and the AI Assistant. The monthly overview includes spending by category and account. Savings is income minus net spending. Annual comparisons for a year in progress use the same elapsed period last year.

Coverage dates are optional and help distinguish a period with zero spending from a gap in the statements.

### Storage and migration

Uploaded CSV contents pass to the Streamlit process and are processed in memory. LedgerView makes no bank connections and saves only confirmed, normalized transaction records and coverage dates. The default loopback server stores those records locally in `.ledgerview/ledger.sqlite3`. If the server is configured to listen on a non-loopback address, it uses session-only storage instead.

If you have data in the earlier browser version, export its ledger as CSV and upload that export in Streamlit. LedgerView recognizes its own export format and keeps the recorded accounts, transaction types, and amount signs. Exported CSVs do not carry verified coverage dates. The previous interface remains available through `python3 -B server.py`. Use the same address and port you previously used to access that browser ledger.

## Set up Groq chat

Create a key in the [Groq Console](https://console.groq.com/keys). From the project folder in zsh, set the key before starting Streamlit.

```zsh
read -rs 'GROQ_API_KEY?Paste your Groq API key: '
printf '\n'
export GROQ_API_KEY
.venv/bin/python -m streamlit run streamlit_app.py
```

The optional `GROQ_MODEL` overrides the default `openai/gpt-oss-20b`. Chat sends questions, recent chat messages, and derived metrics to Groq. The key stays in the Streamlit process.

## Development

```sh
.venv/bin/python -B -m unittest discover -s tests -v
```

See the [architecture diagram](Design/Architecture.md).
