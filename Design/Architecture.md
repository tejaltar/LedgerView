# LedgerView architecture

Streamlit provides the application interface. The default app runs on the local machine at a loopback address. It uses the existing independent Python functions for parsing, categorization, deduplication, transfer matching, recurring-charge detection, and reporting.

```mermaid
flowchart TB
    Files["Bank and credit card CSVs or LedgerView export"]
    Sample["Bundled fictional statements"]
    Upload["Streamlit upload queue in memory"]
    Rules["Python parsing, categorization, and matching"]
    Review["Consolidated preview and transfer review"]
    Saved["Confirmed normalized ledger"]
    Local["Local SQLite on loopback"]
    Session["Session state on non-loopback deployments"]
    Report["Reporting snapshot"]
    Dashboards["Monthly overview with category and account charts, yearly overview, and recurring charges"]
    Export["Consolidated CSV download"]
    Chat["Spending chat"]
    Client["Server-side Groq client"]
    Groq["Groq Chat Completions"]

    Files --> Upload --> Rules --> Review --> Saved
    Sample --> Rules
    Rules -->|"Fictional sample view"| Report
    Saved --> Local
    Saved --> Session
    Saved --> Report
    Saved --> Export
    Rules -->|"Sample export"| Export
    Report --> Dashboards & Chat
    Chat -->|"Question, recent messages, aggregate metrics"| Client --> Groq
    Groq -->|"Reply"| Chat
```

## Imports and storage

Streamlit receives uploaded CSV contents into memory and keeps the pending queue in the active session. The app does not connect to banks or write raw statement files. Users assign a named account, optionally set statement coverage, and review the updated preview before confirming. An existing consolidated LedgerView export can be uploaded with its account names, amount signs, categories, and transaction types.

On the loopback server, the SQLite ledger stores only confirmed normalized records and coverage dates. SQLite checks the prior ledger revision when saving to prevent one session from silently replacing another session's changes. A non-loopback deployment keeps its confirmed ledger in session memory instead. Bundled sample statements are fictional and can be shown without changing the confirmed ledger.

## Reporting and chat

The signed ledger represents expenses as outflows, while income and refunds are inflows. Reports subtract refunds from expenses and exclude transfers. Savings is income minus net spending. Monthly and yearly overviews show income, net spending, savings, and transaction count. For a year in progress, comparisons use the same elapsed period in the previous year.

The chat interface sends the question, recent chat messages, and the derived reporting snapshot to Groq. Account names are replaced with aliases in that snapshot. The client reads `GROQ_API_KEY` and the optional `GROQ_MODEL` from the server process environment. Raw uploads and individual transaction rows remain outside the Groq request.
