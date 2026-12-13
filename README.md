# LedgerView

A local-first financial tracker with bank and credit card CSV imports, five spending dashboards, a consolidated export, and Groq-powered chat.

## Run locally

From the project folder, use Python 3.10 or newer.

```sh
python3 -B server.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The app starts with the bundled sample statements when this browser has no saved uploads or only an import of the standalone test bank statement. The browser loads pinned Pyodide and Plotly assets from their public CDNs.

## Set up Groq chat

Use a project virtual environment for chat. The dependency lets Python verify Groq's HTTPS certificate against the operating system's trusted certificates, including the macOS Keychain. [Truststore documentation](https://truststore.readthedocs.io/en/latest/)

```zsh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

1. Sign in, select **Create API Key**, and copy the key. [Groq API Keys](https://console.groq.com/keys)
2. If the tracker is already running, stop it with **Ctrl+C** in the terminal where it was started. In a zsh terminal opened in the project folder, run the commands below. Paste the key when prompted and press Enter. The terminal hides it as you type.

   ```zsh
   read -rs 'GROQ_API_KEY?Paste your Groq API key: '
   printf '\n'
   export GROQ_API_KEY
   .venv/bin/python -B server.py
   ```

3. At [http://127.0.0.1:8000](http://127.0.0.1:8000), open **Spending chat** and try **“What changed this month?”** with the sample data.

The key is set for the current terminal session. The optional `GROQ_MODEL` overrides the default model, `openai/gpt-oss-20b`. CSV import and all five dashboards work without an API key.

If you previously imported personal statements at port `8765`, start the server with `.venv/bin/python -B server.py --port 8765` and open [http://127.0.0.1:8765](http://127.0.0.1:8765) to keep using the same browser storage.

## Importing statements

- Open **Data upload** for file guidelines and the statement picker. Adding a CSV replaces the sample view with your uploads and clears complete copies of bundled samples from the saved ledger, even under different account names. Assign each file to an account and select **Bank account** or **Credit card**. Reuse the same account name and type across statements from one account.
- The importer accepts common variations of date, description, amount, debit, credit, and merchant headers. Signed bank exports normally show spending as negative and card exports show it as positive. Use **Reverse amount signs** for a signed CSV with the opposite convention.
- Supply the statement coverage dates if you want chat to distinguish zero-spend months from missing months when calculating averages. The first version reports in USD.
- **Consolidated transactions** updates automatically as you add files or edit their settings. Resolve flagged transfers and select **Confirm import** to save and update the dashboards. **Clear files** clears queued files or the sample view. **Use sample data** loads the demo on demand. **Export CSV** downloads the active saved or sample dataset.
- If a statement matches rows saved under a different account name, use the saved name or confirm that it belongs to a separate account. If you already imported the same history under two names, **Matching saved accounts** lets you choose the name to keep and merge the duplicate rows.

Uploaded statement files are read and processed in browser memory. Confirmed normalized transactions and coverage dates are saved in IndexedDB on the same browser and origin. Chat transmits questions, recent chat messages, and derived metrics through the server to Groq. The app uses manual CSV imports and has no bank connections.

## Development

The pure Python functions in `static/finance.py` run in a browser worker and can also be imported from regular Python. The HTTP server serves the app and forwards chat requests through `utils/llm_agent.py`.

```sh
python3 -B -m unittest discover -s tests -v
```

See [the architecture diagram](Design/Architecture.md).
