# LedgerView architecture

The proposed first version runs in the browser. A static host serves the website, its browser Python runtime, and bundled sample CSVs. Users supply statements by selecting bank or credit card CSVs. The application has no bank connections. The browser reads uploaded CSV contents into memory and keeps them there during import. Only confirmed, normalized transactions are stored locally in IndexedDB.

```mermaid
flowchart TB
    subgraph Sources["CSV inputs"]
        Bank["User-selected bank statements"]
        Card["User-selected credit card statements"]
        Sample["Bundled sample CSVs"]
    end

    subgraph Import["Browser · In-memory upload and review"]
        Upload["Upload queue<br/>Assign each file to a named account<br/>Clear files resets the queue and preview"]
        Review["Preview and review<br/>Resolve ambiguous rows and confirm import"]
    end

    subgraph Python["Pure Python functions · Run in a browser worker"]
        Parse["Parse statements<br/>Map headers and normalize dates and amounts"]
        Categorize["Categorize transactions<br/>Assign type and category"]
        Dedupe["Deduplicate<br/>Identify repeat rows and match transfer pairs"]
        Recurrence["Detect recurring charges<br/>Compare merchant, amount, and timing"]
        Parse --> Categorize --> Dedupe
    end

    subgraph Data["Browser · Normalized transaction data"]
        Ledger[("Personal ledger<br/>IndexedDB")]
        Demo[("Isolated demo ledger<br/>In memory")]
        Export["Download consolidated CSV"]
        Reports["Reporting<br/>Shared spending rules and account filter"]
        Context["Chat context<br/>Dashboard metrics, date ranges, and coverage"]
        Chat["Spending chat<br/>Questions and follow-ups"]
    end

    subgraph UI["Five dashboard tabs"]
        Monthly["Monthly overview<br/>Plotly bars and KPIs"]
        Category["Spend by category<br/>Plotly donut and ranked table"]
        Account["Spend by account<br/>Bars, table, and consolidated total"]
        Recurring["Recurring charges<br/>Merchant, amount, and last charged"]
        Yearly["Yearly overview<br/>Plotly comparison and KPIs"]
    end

    Bank --> Upload
    Card --> Upload
    Sample -->|"Use sample data"| Upload
    Upload -->|"CSV contents in memory"| Parse
    Ledger -->|"Match personal imports"| Dedupe
    Demo -->|"Match sample imports"| Dedupe
    Dedupe --> Review
    Review -->|"Confirmed personal transactions"| Ledger
    Review -->|"Sample transactions"| Demo
    Ledger --> Export
    Demo --> Export
    Ledger --> Reports
    Demo --> Reports
    Reports --> Monthly & Category & Account & Yearly
    Reports -->|"Expense history for selected accounts"| Recurrence
    Recurrence --> Recurring

    subgraph Service["Server · Chat only"]
        ChatAPI["Chat endpoint<br/>Validate metric payload and hold API key"]
    end
    Groq["Groq Chat Completions"]

    Reports --> Context
    Recurrence --> Context
    Context --> Chat
    Chat -->|"On send: question, recent messages, and metrics"| ChatAPI
    ChatAPI -->|"Chat request"| Groq
    Groq -->|"Answer"| ChatAPI
    ChatAPI -->|"Display answer"| Chat
```

## Upload handling

Uploaded statement files are never sent to a server, written to disk, cached, logged, or stored in IndexedDB. The upload flow releases its references to the selected files and raw CSV buffers after a confirmed import or when the user selects **Clear files**. Clearing files resets the pending import. The CSV download is generated on demand from normalized transactions when the user requests it.

## Python function boundaries

These are proposed interfaces for a framework-independent Python module. The browser worker handles file input, storage, and user actions outside the module. A future agent can import the same module in a normal Python environment. Each function takes explicit inputs, returns its results without modifying those inputs, and performs no file, database, or network I/O.

| Function | Inputs | Outputs |
|---|---|---|
| `parse_statement` | CSV contents and account metadata, including statement type | Normalized rows and validation issues |
| `categorize_transactions` | Parsed rows and categorization rules | Rows with proposed transaction types and categories |
| `deduplicate_transactions` | Categorized rows, existing normalized transactions, and matching rules | Candidate rows, duplicate and transfer matches, and ambiguous entries for review |
| `detect_recurring_charges` | Expense history and recurrence rules | Merchant, latest charge amount, and last charged date for each likely recurring charge |

## Reporting rules

- The consolidated export columns are `date, merchant, description, category, amount, account_type, account, type, notes`. Internal identifiers support repeat-import detection and transfer matching.
- Positive amounts mean money out and negative amounts mean money in. Spending subtracts refunds from expenses and excludes both sides of matched payments and transfers.
- The yearly view compares the same elapsed period in the prior year when the selected year is in progress.
- Recurrence starts at two expenses from the same merchant, 25–35 days apart, with an amount difference of up to 5% or one currency unit, whichever is larger.

## Spending chat

A **Chat** panel alongside the five dashboards offers a message field, a reply thread, and two suggested questions. It shows the selected account scope and whether the app is using personal or sample data. Follow-up questions use recent messages from the active session. The chat uses the browser's reporting layer for numbers and Groq for the conversational response. The chat endpoint keeps the Groq API key on the server. [Groq Chat Completions documentation](https://console.groq.com/docs/text-chat)

All AI features use Groq. The chat endpoint will use the shared client in `utils/llm_agent.py`, which reads `GROQ_API_KEY` from the server environment and accepts a model override through `GROQ_MODEL` or its constructor. The default is `openai/gpt-oss-20b`. The client returns user-facing errors for a missing key, a failed API request, or an empty answer. [Groq supported models](https://console.groq.com/docs/models)

On each send, the browser builds a structured snapshot covering all five dashboard views for the selected accounts. It includes monthly and yearly spending totals, changes in amount and percent, expense counts, refunds, category amounts and shares by month, account totals by month, and recurring-charge summaries. Context also includes currency, reporting dates, and available statement coverage. Account labels can use aliases. The chat endpoint accepts aggregate metrics and chat messages. Uploaded CSV contents, individual transaction rows, account numbers, and transaction descriptions and notes stay in the browser.

| Suggested question | How the app prepares the answer |
|---|---|
| **What changed this month?** | Compare month-to-date spending with the same elapsed days of the previous month. Calculate the total change, expense count change, and largest category increases and decreases. Show the exact dates compared and state when imported coverage is incomplete. |
| **What is my average spend on groceries and dining over the last six months?** | Use the last six complete calendar months by default. Calculate each category's monthly average and the combined average. A covered month with zero spend contributes zero. A month with imported activity for every selected account but unverified coverage contributes to an estimate. State the number of months used and identify any unverified or missing months. |

The reporting layer computes comparisons and averages in the browser before Groq explains them. Answers include the date range and account scope so users can reconcile figures with the dashboards. If the uploaded statements lack enough coverage to answer, the chat says which periods are missing or uncertain.
