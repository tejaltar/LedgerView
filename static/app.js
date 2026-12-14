const $ = (selector) => document.querySelector(selector);
const view = $("#view");
const currency = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = new Intl.NumberFormat("en-US");
const colors = ["#7958dd", "#a78df0", "#4e9e91", "#e49f6c", "#5482ce", "#c86c9c", "#8779a8", "#d0aa52"];
const labels = {
    monthly: ["Monthly overview", "Track your spending and see how it changes month to month."],
    category: ["Spend by category", "See where your money went in the selected month."],
    account: ["Spend by account", "Compare statement accounts and see your consolidated spending."],
    recurring: ["Recurring charges", "Review likely subscriptions and other monthly charges across your history."],
    yearly: ["Yearly overview", "Compare spending with the previous year and see the monthly pattern."],
    chat: ["Spending chat", "Ask questions about the spending metrics from your statements."],
    upload: ["Data upload", "Import bank and credit card statements and review them in one transaction table."],
};
const sampleFiles = [
    { name: "checking", account: "Everyday Checking", account_type: "bank" },
    { name: "housing-and-salary", account: "Everyday Checking", account_type: "bank" },
    { name: "savings", account: "Reserve Savings", account_type: "bank" },
    { name: "credit", account: "Explorer Credit", account_type: "credit_card" },
    { name: "credit-overlap", account: "Explorer Credit", account_type: "credit_card" },
];
const sampleDate = "2026-12-13";
const confirmed = { transactions: [], coverage: [], revision: 0 };
const state = {
    tab: "upload", month: localToday().slice(0, 7), account: "",
    saved: confirmed, sample: null, sampleLoading: false, sampleVersion: 0,
    files: [], preview: null, importVersion: 0, reportVersion: 0,
    reports: null, messages: [], chatBusy: false, transactionPage: 0,
};

const queries = new Map();
let worker;
let nextRequest = 0;
function python(operation, payload) {
    if (!worker) {
        worker = new Worker("/worker.mjs", { type: "module" });
        worker.onmessage = ({ data }) => {
            const query = queries.get(data.id);
            if (!query) return;
            queries.delete(data.id);
            if (data.error) query.reject(new Error(data.error));
            else query.resolve(data.data);
        };
        worker.onerror = () => {
            queries.forEach((query) => query.reject(new Error("The Python runtime could not load. Check your connection and reload.")));
            queries.clear();
            worker.terminate();
            worker = null;
        };
    }
    const id = ++nextRequest;
    return new Promise((resolve, reject) => {
        queries.set(id, { resolve, reject });
        worker.postMessage({ id, operation, payload });
    });
}

const db = new Promise((resolve, reject) => {
    // Keep the original storage name so the rebrand loads existing transactions.
    const request = indexedDB.open("spendwise", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("data");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(new Error("Browser storage is unavailable."));
});

async function readLedger() {
    const storage = await db;
    return new Promise((resolve, reject) => {
        const request = storage.transaction("data").objectStore("data").get("ledger");
        request.onsuccess = () => resolve(request.result || confirmed);
        request.onerror = () => reject(new Error("Could not read saved transactions."));
    });
}

async function saveLedger(ledger, previousRevision) {
    const storage = await db;
    return new Promise((resolve, reject) => {
        const transaction = storage.transaction("data", "readwrite");
        const store = transaction.objectStore("data");
        const request = store.get("ledger");
        let conflict = false;
        request.onsuccess = () => {
            const revision = request.result?.revision || 0;
            if (revision !== previousRevision) {
                conflict = true;
                transaction.abort();
            } else {
                store.put({ ...ledger, revision: revision + 1 }, "ledger");
            }
        };
        transaction.oncomplete = () => resolve();
        transaction.onabort = () => reject(new Error(conflict
            ? "Another tab imported transactions. Preview your files again to match against the latest data."
            : "Could not save transactions in browser storage."));
    });
}

function localToday() {
    const today = new Date();
    return [today.getFullYear(), today.getMonth() + 1, today.getDate()]
        .map((part) => String(part).padStart(2, "0")).join("-");
}
const ledger = () => state.sample || (state.sampleLoading ? confirmed : state.saved);
const usingSample = () => Boolean(state.sample || state.sampleLoading);
const today = () => usingSample() ? sampleDate : localToday();
const money = (value = 0) => currency.format(value / 100);
const signedMoney = (value) => value > 0 ? "+" + money(value) : money(value);
const title = (value) => value ? value[0].toUpperCase() + value.slice(1) : "Other";
const clean = (value = "") => String(value).replace(/[&<>"']/g, (char) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const formatMonth = (value, long = true) => new Intl.DateTimeFormat("en-US", {
    month: long ? "long" : "short", ...(long ? { year: "numeric" } : {}), timeZone: "UTC",
}).format(new Date(value + "-01T00:00:00Z"));
const formatDate = (value) => new Intl.DateTimeFormat("en-US", {
    month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
}).format(new Date(value + "T00:00:00Z"));
const accountType = (value) => value === "credit_card" ? "Credit card" : "Bank account";

function setToast(message) {
    const toast = $("#toast");
    toast.textContent = message;
    toast.hidden = false;
    clearTimeout(setToast.timer);
    setToast.timer = setTimeout(() => { toast.hidden = true; }, 3800);
}

function table(headers, rows, empty = "No results for this period.") {
    if (!rows.length) return `<div class="empty">${clean(empty)}</div>`;
    return `<div class="table-wrap"><table><thead><tr>${headers.map((heading) =>
        `<th scope="col"${heading.numeric ? ' class="number"' : ""}>${clean(heading.label || heading)}</th>`).join("")}</tr></thead>
        <tbody>${rows.map((row) => `<tr>${row.map((cell) =>
            `<td${cell?.numeric ? ' class="number"' : ""}>${cell?.html ?? clean(cell?.text ?? cell)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

const number = (text) => ({ text, numeric: true });
const numeric = (label) => ({ label, numeric: true });
const heading = (name, description = "") =>
    `<div class="card-head"><div><h2>${clean(name)}</h2>${description ? `<p>${clean(description)}</p>` : ""}</div></div>`;
const kpi = (name, value, note, glyph) =>
    `<article class="card kpi"><div class="kpi-label">${clean(name)}<span class="kpi-icon">${icon(glyph)}</span></div>
    <div class="kpi-value">${clean(value)}</div><div class="kpi-note">${clean(note)}</div></article>`;
const ranked = (entries) => Object.entries(entries).sort((a, b) => b[1] - a[1]);
const change = (current, prior) => {
    if (!prior) return "—";
    const difference = (current - prior) / Math.abs(prior) * 100;
    return `${difference > 0 ? "+" : ""}${difference.toFixed(1)}%`;
};

function overviewKpis(current, prior, currentPeriod, comparisonPeriod) {
    const moneyTiles = [
        ["Income", "income_cents", "account"],
        ["Total spend", "total_cents", "change"],
        ["Savings", "savings_cents", "savings"],
    ].map(([label, field, glyph]) => {
        const value = current?.[field] ?? 0;
        if (!prior?.transaction_count) {
            return kpi(label, money(value), `No data for ${comparisonPeriod}`, glyph);
        }
        const previous = prior[field];
        const difference = signedMoney(value - previous);
        const percent = previous > 0 ? ` (${change(value, previous)})` : "";
        return kpi(label, money(value), `${difference}${percent} vs. ${comparisonPeriod}`, glyph);
    }).join("");
    return moneyTiles + kpi("Total transactions", count.format(current?.transaction_count ?? 0), currentPeriod, "list");
}

function monthKeys(year) {
    return Array.from({ length: 12 }, (_, i) => `${year}-${String(i + 1).padStart(2, "0")}`);
}

function plot(element, traces, overrides = {}) {
    if (!window.Plotly) {
        element.innerHTML = '<p class="plot-error">Chart library unavailable. Reload to try again.</p>';
        return;
    }
    const options = {
        margin: { l: 49, r: 15, t: 15, b: 37 }, paper_bgcolor: "#fff", plot_bgcolor: "#fff",
        font: { family: "DM Sans, system-ui", color: "#6a667d", size: 11 },
        xaxis: { fixedrange: true, tickangle: 0, automargin: true },
        yaxis: { gridcolor: "#eeeaf4", zerolinecolor: "#ddd7e8", tickprefix: "$", fixedrange: true, automargin: true },
        hoverlabel: { bgcolor: "#231d37", font: { color: "#fff" } },
        ...overrides,
    };
    window.Plotly.newPlot(element, traces, options, { responsive: true, displayModeBar: false });
}

function redraw(content) {
    if (window.Plotly) view.querySelectorAll(".js-plotly-plot").forEach((item) => window.Plotly.purge(item));
    view.innerHTML = content;
}

function monthly(report) {
    const year = state.month.slice(0, 4);
    const keys = monthKeys(year);
    const priorMonth = new Date(state.month + "-01T00:00:00Z");
    priorMonth.setUTCMonth(priorMonth.getUTCMonth() - 1);
    const priorLabel = formatMonth(priorMonth.toISOString().slice(0, 7));
    const items = ranked(report.selected.categories).filter(([, amount]) => amount > 0).slice(0, 5);
    const max = items[0]?.[1] || 1;
    const categoryHtml = items.map(([category, value], index) =>
        `<div class="break-row"><span><i class="dot" style="background:${colors[index]}"></i>${clean(title(category))}</span>
        <strong>${money(value)}</strong><div class="track"><span style="width:${value / max * 100}%;background:${colors[index]}"></span></div></div>`).join("");
    const recent = ledger().transactions.filter((row) => row.date.startsWith(state.month)
        && (!state.account || row.account_id === state.account)).slice(-6).reverse();
    redraw(`<div class="kpis overview-kpis">
      ${overviewKpis(report.selected, report.previous, formatMonth(state.month), priorLabel)}
    </div><div class="two-up">
      <article class="card">${heading("Spending by month", `Net spending across ${year}`)}<div class="chart" id="monthly-chart" aria-label="Spending by month bar chart"></div></article>
      <article class="card">${heading("Top categories", formatMonth(state.month))}
        <div class="breakdown">${categoryHtml || '<p class="table-note">No expenses in this period.</p>'}
        <button class="text-link" data-go="category">View all categories ${icon("arrow")}</button></div></article>
    </div><article class="card recent">${heading("Recent transactions", formatMonth(state.month))}
      ${table(["Merchant", "Account", "Type", "Date", numeric("Amount")], recent.map((row) => [
        row.merchant, row.account, { html: `<span class="chip">${clean(title(row.type))}</span>` },
        formatDate(row.date), number(money(row.amount_cents)),
      ]), "No transactions in this period.")}</article>`);
    const chart = $("#monthly-chart");
    plot(chart, [{ type: "bar", x: keys.map((key) => formatMonth(key, false)),
        y: keys.map((key) => (report.monthly[key]?.total_cents || 0) / 100),
        marker: { color: keys.map((key) => key === state.month ? "#7351d6" : "#ded3f8"),
            cornerradius: 5 }, hovertemplate: "%{x} · $%{y:,.2f}<extra></extra>" }], { bargap: .38 });
    chart.on?.("plotly_click", ({ points }) => {
        if (points[0]) {
            state.month = keys[points[0].pointIndex];
            refresh();
        }
    });
}

function category(report) {
    const items = ranked(report.selected.categories);
    const positives = items.filter(([, value]) => value > 0);
    redraw(`<div class="two-up"><article class="card">${heading("Category breakdown", formatMonth(state.month))}
      <div class="chart donut" id="category-chart" aria-label="Spending by category donut chart"></div></article>
      <article class="card">${heading("Ranked categories", `Net spend: ${money(report.selected.total_cents)}`)}
      ${table(["Category", numeric("Amount"), numeric("%")], items.map(([name, value]) => [
        title(name), number(money(value)), number(value > 0 ? `${report.category_shares_pct[name]}%` : "—"),
      ]))}
      <p class="table-note">Shares use categories with positive net spend. Refunds can make a category negative.</p></article></div>`);
    if (!positives.length) $("#category-chart").innerHTML = '<p class="plot-error">No positive spending for this period.</p>';
    else plot($("#category-chart"), [{ type: "pie", hole: .65, sort: false, textinfo: "none",
        labels: positives.map(([name]) => title(name)), values: positives.map(([, value]) => value / 100),
        marker: { colors, line: { color: "#fff", width: 2 } },
        hovertemplate: "%{label}<br>$%{value:,.2f} · %{percent}<extra></extra>" }],
    { margin: { l: 15, r: 15, t: 12, b: 16 }, showlegend: true, legend: { orientation: "h", x: 0, y: -.03 } });
}

function account(report) {
    const values = Object.keys(report.account_labels).map((id) => [id, report.selected.accounts[id] || 0])
        .sort((a, b) => b[1] - a[1]);
    const consolidated = values.reduce((sum, [, amount]) => sum + amount, 0);
    redraw(`<div class="kpis">${kpi(state.account ? "Selected account total" : "Consolidated total", money(consolidated), formatMonth(state.month), "account")}
      ${kpi("Accounts", count.format(values.length), state.account ? "Selected account" : "All imported accounts", "list")}</div>
      <div class="two-up"><article class="card">${heading("Spending by account", formatMonth(state.month))}
        <div class="chart" id="account-chart" aria-label="Spending by account bar chart"></div></article>
      <article class="card">${heading("Account totals")}${table(["Account", "Type", numeric("Spend")],
        values.map(([id, value]) => [report.account_labels[id].name, accountType(report.account_labels[id].type), number(money(value))]))}</article></div>`);
    if (!values.length) $("#account-chart").innerHTML = '<p class="plot-error">Import statements to compare accounts.</p>';
    else plot($("#account-chart"), [{ type: "bar", x: values.map(([id]) => clean(report.account_labels[id].name)),
        y: values.map(([, value]) => value / 100), marker: { color: "#7958dd", cornerradius: 5 },
        hovertemplate: "%{x}<br>$%{y:,.2f}<extra></extra>" }], { bargap: .57 });
}

function recurring(report) {
    redraw(`<article class="card">${heading("Detected charges", "At least two similar charges from the same merchant, 25–35 days apart.")}
      ${table(["Merchant", numeric("Latest amount"), "Last charged", numeric("Occurrences")],
        report.recurring.map((charge) => [charge.merchant, number(money(charge.amount_cents)),
          formatDate(charge.last_charged), number(charge.occurrences)]), "No monthly charges detected.")}</article>`);
}

function yearly(report) {
    const year = Number(state.month.slice(0, 4));
    const isCurrent = String(year) === today().slice(0, 4);
    const currentSummary = isCurrent ? report.year_to_date.current : report.yearly[year];
    const priorSummary = isCurrent ? report.year_to_date.prior : report.yearly[year - 1];
    const currentPeriod = isCurrent ? "Year to date" : String(year);
    const comparisonPeriod = isCurrent ? `same period in ${year - 1}` : String(year - 1);
    const entries = monthKeys(year);
    const previousEntries = monthKeys(year - 1);
    redraw(`<div class="kpis overview-kpis">
      ${overviewKpis(currentSummary, priorSummary, currentPeriod, comparisonPeriod)}</div>
      <article class="card">${heading("Monthly comparison", `${year} and ${year - 1}`)}
      <div class="chart" id="year-chart" aria-label="Yearly spending comparison bar chart"></div></article>`);
    const abbreviations = entries.map((key) => formatMonth(key, false));
    plot($("#year-chart"), [
        { type: "bar", name: String(year - 1), x: abbreviations,
            y: previousEntries.map((key) => (report.monthly[key]?.total_cents || 0) / 100), marker: { color: "#ded3f8", cornerradius: 4 } },
        { type: "bar", name: String(year), x: abbreviations,
            y: entries.map((key) => (report.monthly[key]?.total_cents || 0) / 100), marker: { color: "#7958dd", cornerradius: 4 } },
    ].map((trace) => ({ ...trace, hovertemplate: "%{x} · $%{y:,.2f}<extra>%{fullData.name}</extra>" })),
    { barmode: "group", margin: { l: 51, r: 19, t: 12, b: 49 }, legend: { orientation: "h", y: -.14 } });
}

function updateChrome() {
    const [page, description] = labels[state.tab];
    $("#page-title").textContent = page;
    $("#breadcrumb").textContent = page;
    $("#page-description").textContent = description;
    $("#dataset").textContent = usingSample() ? "Sample data" : "Uploaded data";
    $("#export").disabled = ledger().transactions.length === 0;
    $("#open-import").hidden = state.tab === "upload";
    $("#filters").hidden = state.tab === "upload";
    $("#upload-view").hidden = state.tab !== "upload";
    view.hidden = state.tab === "upload";
    $("#period").value = state.month;
    $("#period").parentElement.hidden = state.tab === "recurring";
    document.querySelectorAll("[data-tab]").forEach((button) => {
        const active = button.dataset.tab === state.tab;
        button.classList.toggle("active", active);
        if (active) button.setAttribute("aria-current", "page");
        else button.removeAttribute("aria-current");
    });
    const accounts = new Map(ledger().transactions.map((row) => [row.account_id, row]));
    const select = $("#account-filter");
    select.replaceChildren(new Option("All accounts", ""));
    for (const [id, row] of accounts) select.append(new Option(`${row.account} · ${accountType(row.account_type)}`, id));
    if (!accounts.has(state.account)) state.account = "";
    select.value = state.account;
}

async function refresh() {
    const version = ++state.reportVersion;
    updateChrome();
    state.reports = null;
    if (state.tab === "upload") {
        view.setAttribute("aria-busy", "false");
        renderConsolidated();
        renderAccountDuplicates();
        return;
    }
    view.setAttribute("aria-busy", "true");
    redraw('<div class="card empty">Loading spending data…</div>');
    try {
        const report = await python("report", {
            transactions: ledger().transactions, today: today(), month: state.month,
            account_ids: state.account ? [state.account] : [], coverage: ledger().coverage,
        });
        if (version !== state.reportVersion) return;
        state.reports = report;
        ({ monthly, category, account, recurring, yearly, chat })[state.tab](report);
    } catch (error) {
        if (version !== state.reportVersion) return;
        redraw(`<div class="card empty">${clean(error.message)}</div>`);
    } finally {
        if (version === state.reportVersion) view.setAttribute("aria-busy", "false");
    }
}

async function readSampleStatements() {
    return Promise.all(sampleFiles.map(async (file) => {
        const response = await fetch(`/sample/${file.name}.csv`);
        if (!response.ok) throw new Error("Sample statement could not be loaded.");
        const result = await python("parse", { csv_text: await response.text(), account: file.account, account_type: file.account_type });
        return { file, rows: result.transactions };
    }));
}

async function loadSample() {
    const statements = await readSampleStatements();
    const transactions = statements.flatMap(({rows}) => rows);
    const accounts = new Set(transactions.map((row) => row.account_id));
    const coverage = Array.from(accounts, (account_id) => ({ account_id, start: "2025-01-01", end: sampleDate }));
    const combined = await consolidateTransactions(transactions);
    return { transactions: combined.transactions, coverage };
}

async function consolidateTransactions(transactions, existing = []) {
    const classified = await python("categorize", { transactions });
    return python("deduplicate", { transactions: classified, existing });
}

function resetView(period) {
    state.account = "";
    state.month = period;
    state.transactionPage = 0;
    state.messages = [];
}

function clearSampleView() {
    if (!usingSample()) return false;
    state.sampleVersion++;
    state.sample = null;
    state.sampleLoading = false;
    $("#use-sample").disabled = false;
    resetView(localToday().slice(0, 7));
    return true;
}

async function showSample() {
    const version = ++state.sampleVersion;
    state.sampleLoading = true;
    resetView(sampleDate.slice(0, 7));
    updateChrome();
    if (state.tab === "upload") renderConsolidated();
    else redraw('<div class="card empty">Loading sample statements…</div>');
    $("#use-sample").disabled = true;
    try {
        const sample = await loadSample();
        if (version === state.sampleVersion) state.sample = sample;
    } catch (error) {
        if (version === state.sampleVersion) {
            if (!state.sample) resetView(localToday().slice(0, 7));
            setToast(error.message);
        }
    } finally {
        if (version === state.sampleVersion) {
            state.sampleLoading = false;
            $("#use-sample").disabled = false;
            await refresh();
        }
    }
}

function setTab(key) {
    if (!Object.hasOwn(labels, key)) return;
    state.tab = key;
    if (location.hash !== "#" + key) history.replaceState(null, "", "#" + key);
    refresh();
}

document.querySelectorAll("[data-tab]").forEach((button) =>
    button.addEventListener("click", () => setTab(button.dataset.tab)));
window.addEventListener("hashchange", () => setTab(location.hash.slice(1)));
view.addEventListener("click", (event) => {
    const button = event.target.closest("[data-go]");
    if (button) setTab(button.dataset.go);
});
$("#period").addEventListener("change", (event) => {
    if (event.target.value) {
        state.month = event.target.value;
        refresh();
    }
});
$("#account-filter").addEventListener("change", (event) => {
    state.account = event.target.value;
    refresh();
});
$("#export").addEventListener("click", async () => {
    try {
        const sample = usingSample();
        const csv = await python("export", { transactions: ledger().transactions });
        const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
        const link = document.createElement("a");
        link.href = url;
        link.download = sample ? "sample-transactions.csv" : "consolidated-transactions.csv";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
        setToast(error.message);
    }
});

const status = $("#import-status");
const review = $("#preview");
const inputs = { files: $("#files"), preview: $("#preview-files"), confirm: $("#confirm-import") };
const rowsPerPage = 25;
const accountDuplicates = $("#account-duplicates");
let uploadPreparation;
let checkingSavedSample = false;
let previewTimer;

function preparePersonalUpload() {
    if (uploadPreparation) return uploadPreparation;
    checkingSavedSample = true;
    renderConsolidated();
    uploadPreparation = (async () => {
        const personal = await readLedger();
        if (!personal.transactions.length) {
            state.saved = personal;
        } else {
            const statements = await readSampleStatements();
            const result = await python("clearSample", {
                transactions: personal.transactions, coverage: personal.coverage,
                sample_statements: statements.map(({rows}) => rows),
            });
            if (result.removed) {
                const { transactions, coverage } = result;
                await saveLedger({ transactions, coverage }, personal.revision);
                state.saved = { transactions, coverage, revision: personal.revision + 1 };
                state.messages = [];
                setToast(`Cleared ${count.format(result.removed)} saved sample transactions.`);
            } else {
                state.saved = personal;
            }
        }
        checkingSavedSample = false;
        await refresh();
    })().catch((error) => {
        uploadPreparation = null;
        checkingSavedSample = false;
        renderConsolidated();
        throw error;
    });
    return uploadPreparation;
}

async function renderAccountDuplicates() {
    accountDuplicates.hidden = true;
    if (usingSample() || !state.saved.transactions.length) return;
    const personal = state.saved;
    try {
        const groups = await python("duplicateAccounts", { transactions: personal.transactions });
        if (state.tab !== "upload" || usingSample() || personal !== state.saved) return;
        if (!groups.length) return;
        accountDuplicates.innerHTML = heading("Matching saved accounts",
            "These accounts contain the same transactions. Choose which name to keep for each group.") +
            groups.map((group) => `<form class="merge-accounts">
              <p><strong>${group.accounts.map(({name}) => clean(name)).join(" and ")}</strong><br>
              ${count.format(group.rows_per_account)} identical transactions per account</p>
              <label>Account name to keep<select name="account" required><option value="">Choose account</option>
                ${group.accounts.map(({id, name}) => `<option value="${clean(id)}">${clean(name)}</option>`).join("")}
              </select></label><button class="button secondary">Merge duplicates</button></form>`).join("");
        accountDuplicates.hidden = false;
        accountDuplicates.querySelectorAll("form").forEach((form, index) => {
            form.addEventListener("submit", async (event) => {
                event.preventDefault();
                const keep = new FormData(form).get("account");
                const button = form.querySelector("button");
                const current = state.saved;
                button.disabled = true;
                try {
                    const result = await python("mergeAccounts", {
                        transactions: current.transactions, coverage: current.coverage,
                        account_ids: groups[index].accounts.map(({id}) => id), keep_account_id: keep,
                    });
                    const { transactions, coverage } = result;
                    await saveLedger({ transactions, coverage }, current.revision);
                    state.saved = { transactions, coverage, revision: current.revision + 1 };
                    state.messages = [];
                    invalidatePreview();
                    setToast(`Merged accounts and removed ${count.format(result.removed)} duplicate rows.`);
                    await refresh();
                    if (state.files.length) previewFiles();
                } catch (error) {
                    setToast(error.message);
                    button.disabled = false;
                }
            });
        });
    } catch (error) {
        if (state.tab === "upload" && personal === state.saved) setToast(error.message);
    }
}

function reviewedTransaction(row, type) {
    if (!type) return row;
    const category = type === "transfer" ? "other" :
        type === "income" ? "income" : row.category === "income" ? "other" : row.category;
    return { ...row, type, category, type_reviewed: true };
}

function renderConsolidated() {
    if (!usingSample() && checkingSavedSample) {
        $("#consolidated-summary").textContent = "Preparing personal data";
        $("#consolidated-data").innerHTML = '<div class="empty">Checking for saved sample transactions…</div>';
        $("#consolidated-pages").hidden = true;
        return;
    }
    const preview = state.preview;
    const rows = preview?.result.transactions ?? ledger().transactions;
    const dataset = preview ? "Import preview" : usingSample() ? "Sample data" : "Saved uploads";
    const label = `${dataset} · ${count.format(rows.length)} transaction${rows.length === 1 ? "" : "s"}`;
    $("#consolidated-summary").textContent = label;
    const empty = state.sampleLoading ? "Loading sample statements…" :
        "Choose statement files and select Preview import to see consolidated transactions.";
    const pageCount = Math.ceil(rows.length / rowsPerPage);
    const page = Math.min(state.transactionPage, Math.max(0, pageCount - 1));
    state.transactionPage = page;
    const start = page * rowsPerPage;
    const end = Math.min(start + rowsPerPage, rows.length);
    const pageRows = rows.slice(rows.length - end, rows.length - start).reverse();
    $("#consolidated-data").innerHTML = table(
        ["Date", "Merchant", "Description", "Category", numeric("Amount"), "Account type", "Account", "Type", "Notes"],
        pageRows.map((entry) => {
            const row = reviewedTransaction(entry, preview?.adjustments.get(entry.id));
            return [
                formatDate(row.date), row.merchant, row.description || "—", title(row.category),
                number(money(row.amount_cents)), accountType(row.account_type),
                row.account, title(row.type), row.notes || "—",
            ];
        }),
        empty,
    );
    $("#consolidated-pages").hidden = pageCount <= 1;
    $("#consolidated-range").textContent = `${count.format(start + 1)}–${count.format(end)} of ${count.format(rows.length)}`;
    $("#previous-rows").disabled = page === 0;
    $("#next-rows").disabled = page >= pageCount - 1;
}

$("#previous-rows").addEventListener("click", () => {
    if (state.transactionPage > 0) state.transactionPage--;
    renderConsolidated();
});
$("#next-rows").addEventListener("click", () => {
    state.transactionPage++;
    renderConsolidated();
});

function invalidatePreview() {
    clearTimeout(previewTimer);
    state.importVersion++;
    state.preview = null;
    state.transactionPage = 0;
    inputs.preview.disabled = !state.files.length;
    inputs.confirm.hidden = true;
    inputs.confirm.disabled = false;
    review.replaceChildren();
    review.hidden = true;
    status.textContent = "";
    renderConsolidated();
}

function clearFiles() {
    const sampleCleared = clearSampleView();
    state.files = [];
    inputs.files.value = "";
    invalidatePreview();
    renderFiles();
    if (sampleCleared) refresh();
}

function renderFiles() {
    $("#file-list").innerHTML = state.files.map((item, index) => `<div class="file" data-index="${index}">
       <strong>${clean(item.file.name)}</strong><div class="file-fields">
        <label>Account name<input class="field-input" type="text" data-field="account" maxlength="70" value="${clean(item.account)}" required></label>
        <label>Statement type<select data-field="account_type">
         <option value="bank"${item.account_type === "bank" ? " selected" : ""}>Bank account</option>
         <option value="credit_card"${item.account_type === "credit_card" ? " selected" : ""}>Credit card</option>
        </select></label>
        <label>Date order<select data-field="day_first">
          <option value="false"${!item.day_first ? " selected" : ""}>Month / day</option>
          <option value="true"${item.day_first ? " selected" : ""}>Day / month</option>
        </select></label>
        <label class="check"><input type="checkbox" data-field="reverse_sign"${item.reverse_sign ? " checked" : ""}>Reverse amount signs</label>
       </div>
       <details><summary>Statement coverage dates</summary>
        <p class="table-note">Add the statement period to verify monthly averages, including months with zero spending.</p>
        <div class="file-fields"><label>From<input type="date" data-field="start" value="${clean(item.start || "")}"></label>
        <label>Through<input type="date" data-field="end" value="${clean(item.end || "")}"></label></div>
       </details>
       ${item.matches?.length ? `<div class="statement-match">
         <p>These rows already appear under ${item.matches.map(({name}) => clean(name)).join(" or ")}. Choose the account they belong to.</p>
         ${item.matches.map(({name}, match) => `<button type="button" class="button secondary" data-match-account="${match}">Use ${clean(name)}</button>`).join("")}
         <button type="button" class="button ghost" data-keep-separate>Keep entered account</button>
       </div>` : ""}</div>`).join("");
}

function addFiles(files) {
    const rejected = [];
    const previousCount = state.files.length;
    for (const file of files) {
        if (!/\.csv$/i.test(file.name) || file.size > 15 * 1024 * 1024) {
            rejected.push(file.name);
            continue;
        }
        if (state.files.some((item) => item.file.name === file.name && item.file.size === file.size
            && item.file.lastModified === file.lastModified)) continue;
        state.files.push({
            file, account: file.name.replace(/\.csv$/i, "").slice(0, 70),
            account_type: /credit|card/i.test(file.name) ? "credit_card" : "bank",
        });
    }
    if (state.files.length > previousCount) {
        if (clearSampleView()) updateChrome();
        renderFiles();
        previewFiles(rejected);
    } else if (rejected.length) {
        status.textContent = rejectedFileMessage(rejected);
    }
}

const rejectedFileMessage = (files) => `Could not add ${files.join(", ")}. Choose CSV files up to 15 MB each.`;

$("#open-import").addEventListener("click", () => setTab("upload"));
$("#clear-files").addEventListener("click", clearFiles);
inputs.files.addEventListener("change", () => {
    addFiles(inputs.files.files);
    inputs.files.value = "";
});
$("#drop-zone").addEventListener("dragover", (event) => {
    event.preventDefault();
    event.currentTarget.classList.add("dragging");
});
$("#drop-zone").addEventListener("dragleave", (event) => event.currentTarget.classList.remove("dragging"));
$("#drop-zone").addEventListener("drop", (event) => {
    event.preventDefault();
    event.currentTarget.classList.remove("dragging");
    addFiles(event.dataTransfer.files);
});
$("#file-list").addEventListener("input", ({ target }) => {
    const field = target.dataset.field;
    if (!field) return;
    const item = state.files[Number(target.closest(".file").dataset.index)];
    item[field] = field === "day_first" ? target.value === "true" :
        field === "reverse_sign" ? target.checked : target.value;
    if (["account", "account_type", "day_first", "reverse_sign"].includes(field)) {
        item.separate = false;
        item.matches = [];
        target.closest(".file").querySelector(".statement-match")?.remove();
    }
    invalidatePreview();
    previewTimer = setTimeout(previewFiles, 300);
});
$("#file-list").addEventListener("click", ({ target }) => {
    const button = target.closest("[data-match-account], [data-keep-separate]");
    if (!button) return;
    const item = state.files[Number(button.closest(".file").dataset.index)];
    if (button.dataset.matchAccount !== undefined) item.account = item.matches[Number(button.dataset.matchAccount)].name;
    else item.separate = true;
    item.matches = [];
    renderFiles();
    previewFiles();
});
$("#use-sample").addEventListener("click", () => {
    clearFiles();
    showSample();
});

async function readCsv(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (bytes[0] === 255 && bytes[1] === 254) return new TextDecoder("utf-16le").decode(bytes);
    if (bytes[0] === 254 && bytes[1] === 255) return new TextDecoder("utf-16be").decode(bytes);
    try {
        return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
        return new TextDecoder("windows-1252").decode(bytes);
    }
}

function renderPreview(preview, errors) {
    const ambiguous = new Set(preview.result.ambiguous);
    const pending = preview.result.transactions.filter((row) => ambiguous.has(row.id));
    const details = `${preview.result.added.length} new, ${preview.result.duplicates} duplicates skipped, ${preview.result.matched} transfer pairs linked.`;
    status.textContent = errors.length ? `${details} ${errors.join(" ")}` : details;
    review.hidden = !pending.length;
    if (pending.length) review.innerHTML = `${heading("Review possible transfers", "Choose the correct type for each flagged entry.")}
      ${table(["Date", "Merchant", "Account", "Type", numeric("Amount")], pending.map((row) => [
        row.date, row.merchant, row.account, { html: `<label><select data-review="${row.id}" aria-label="Type for ${clean(row.merchant)}">
        <option value="">Review type…</option>
        ${["expense", "income", "refund", "transfer"].map((type) => `<option value="${type}">${title(type)}</option>`).join("")}
        </select></label>` }, number(money(row.amount_cents)),
      ]))}`;
    inputs.confirm.hidden = !(preview.result.added.length || preview.coverage.length);
    inputs.confirm.disabled = pending.length > 0;
    renderConsolidated();
}

review.addEventListener("change", ({ target }) => {
    if (!state.preview || !target.dataset.review) return;
    if (target.value) state.preview.adjustments.set(target.dataset.review, target.value);
    else state.preview.adjustments.delete(target.dataset.review);
    inputs.confirm.disabled = state.preview.adjustments.size < state.preview.result.ambiguous.length;
    renderConsolidated();
});

async function previewFiles(rejected = []) {
    if (!state.files.length) return;
    invalidatePreview();
    const generation = state.importVersion;
    inputs.preview.disabled = true;
    status.textContent = "Reading statements in this browser…";
    try {
        await preparePersonalUpload();
        if (generation !== state.importVersion) return;
        const base = await readLedger();
        const parsed = [], spans = [], issues = rejected.length ? [rejectedFileMessage(rejected)] : [];
        let unresolved = false;
        for (const item of [...state.files]) {
            if (generation !== state.importVersion) return;
            try {
                if (!!item.start !== !!item.end || (item.start && item.start > item.end)) {
                    throw new Error("Enter a valid start and end date, or leave both blank.");
                }
                const { file, account, account_type, day_first = false, reverse_sign = false } = item;
                if (file.size > 15 * 1024 * 1024) throw new Error("Choose a statement smaller than 15 MB.");
                const result = await python("parse", {
                    csv_text: await readCsv(file), account, account_type, day_first, reverse_sign,
                });
                if (!item.separate) {
                    const matches = await python("matchingAccounts", {
                        transactions: result.transactions, existing: [...base.transactions, ...parsed],
                    });
                    if (generation !== state.importVersion) return;
                    item.matches = matches;
                    if (matches.length) {
                        unresolved = true;
                        continue;
                    }
                }
                parsed.push(...result.transactions);
                if (item.start && item.end) {
                    spans.push({ account_id: `${account_type}:${account.trim().toLowerCase()}`, start: item.start, end: item.end });
                }
                if (result.issues.length) {
                    const first = result.issues[0];
                    issues.push(`${file.name}: skipped ${result.issues.length} row(s). Line ${first.line}: ${first.message}.`);
                } else if (!result.transactions.length) issues.push(`${file.name}: no transaction rows.`);
            } catch (error) {
                issues.push(`${item.file.name}: ${error.message}`);
            }
        }
        if (generation !== state.importVersion) return;
        if (unresolved) {
            renderFiles();
            status.textContent = "Review the files that match transactions under another account name.";
            return;
        }
        const result = await consolidateTransactions(parsed, base.transactions);
        if (generation !== state.importVersion) return;
        state.preview = { result, coverage: spans, base, adjustments: new Map() };
        renderPreview(state.preview, issues);
    } catch (error) {
        if (generation === state.importVersion) status.textContent = error.message;
    } finally {
        if (generation === state.importVersion) inputs.preview.disabled = !state.files.length;
    }
}

inputs.preview.addEventListener("click", () => previewFiles());

inputs.confirm.addEventListener("click", async () => {
    const pending = state.preview;
    if (!pending) return;
    const transactions = pending.result.transactions.map((row) =>
        reviewedTransaction(row, pending.adjustments.get(row.id)));
    const coverage = Array.from(new Map([...pending.base.coverage, ...pending.coverage]
        .map((span) => [JSON.stringify(span), span])).values());
    inputs.confirm.disabled = true;
    try {
        await saveLedger({ transactions, coverage }, pending.base.revision);
        state.saved = { transactions, coverage, revision: pending.base.revision + 1 };
        state.messages = [];
        uploadPreparation = null;
        if (state.preview === pending) clearFiles();
        setToast(`Imported ${pending.result.added.length} transaction(s).`);
        if (pending.result.added.length && !transactions.some((row) => row.date.startsWith(state.month))) {
            state.month = transactions.at(-1).date.slice(0, 7);
        }
        await refresh();
        if (state.files.length) previewFiles();
    } catch (error) {
        if (state.preview === pending) {
            status.textContent = error.message;
            inputs.confirm.disabled = false;
        }
    }
});

const questions = ["What changed this month?", "What's my average spend on groceries and dining over the last six months?"];

function chat() {
    const history = state.messages;
    const name = state.account ? ledger().transactions.find((row) => row.account_id === state.account)?.account : "All accounts";
    redraw(`<article class="card chat-card">${heading("Ask about your spending", `${usingSample() ? "Sample data" : "Uploaded data"} · ${name || "All accounts"}`)}
      <div class="chat-messages" role="log" aria-label="Chat messages" aria-live="polite">${history.length
        ? history.map((message) => `<p class="message ${message.role}">${clean(message.content)}</p>`).join("")
        : '<p class="message">Ask me about spending changes, category averages, or recurring charges.</p>'}
        ${state.chatBusy ? '<p class="message">Getting an answer…</p>' : ""}</div>
      <div class="suggestions">${questions.map((question, index) =>
        `<button class="button secondary" data-question="${index}" ${state.chatBusy ? "disabled" : ""}>${clean(question)}</button>`).join("")}</div>
      <form class="chat-input"><input class="field-input" maxlength="2000" name="question" aria-label="Question" placeholder="Ask a question about your spending…" required>
      <button class="button primary" ${state.chatBusy ? "disabled" : ""}>Send ${icon("arrow")}</button></form>
      <p class="chat-note">Your question and aggregated spending metrics are sent to Groq when you send a message.</p></article>`);
    const messages = $(".chat-messages");
    messages.scrollTop = messages.scrollHeight;
    $(".chat-input").addEventListener("submit", (event) => {
        event.preventDefault();
        sendChat(new FormData(event.currentTarget).get("question"));
    });
    view.querySelectorAll("[data-question]").forEach((button) =>
        button.addEventListener("click", () => sendChat(questions[Number(button.dataset.question)])));
}

function safeMetrics(report, mode) {
    const aliases = Object.keys(report.account_labels).map((id, index) => [id, `Account ${index + 1}`]);
    const accountMap = Object.fromEntries(aliases);
    const summary = (entry) => ({ ...entry,
        accounts: Object.fromEntries(Object.entries(entry.accounts).map(([id, value]) => [accountMap[id], value])),
    });
    const grouped = (entries) => Object.fromEntries(Object.entries(entries).map(([period, entry]) => [period, summary(entry)]));
    const comparison = (period) => ({ ...period, current: summary(period.current), prior: summary(period.prior) });
    return {
        ...report, dataset: mode, scope: aliases.length === 1 ? "One account" : "Selected accounts",
        selected: summary(report.selected), previous: summary(report.previous),
        monthly: grouped(report.monthly), yearly: grouped(report.yearly),
        month_to_date: comparison(report.month_to_date), year_to_date: comparison(report.year_to_date),
        account_labels: Object.fromEntries(aliases.map(([id, alias]) => [alias, report.account_labels[id].type])),
        statement_coverage: report.statement_coverage.map((span) => ({ ...span, account_id: accountMap[span.account_id] })).filter((span) => span.account_id),
        months_with_full_coverage: Object.fromEntries(Object.entries(report.months_with_full_coverage)
            .map(([key, ids]) => [key, ids.map((id) => accountMap[id]).filter(Boolean)])),
    };
}

async function sendChat(rawQuestion) {
    const question = rawQuestion.trim();
    if (!question || !state.reports || state.chatBusy) return;
    const mode = usingSample() ? "demo" : "personal";
    const thread = state.messages;
    const recent = thread.filter((item) => item.role !== "error").slice(-8)
        .map((item) => ({ ...item, content: item.content.slice(0, 8000) }));
    const metrics = safeMetrics(state.reports, mode);
    thread.push({ role: "user", content: question });
    if (!ledger().transactions.length) {
        thread.push({ role: "error", content: "Import statements or load sample data before asking about spending." });
        chat();
        return;
    }
    state.chatBusy = true;
    chat();
    try {
        const response = await fetch("/api/chat", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ question, metrics, history: recent }),
        });
        const result = await response.json();
        if (!response.ok || !result.answer) throw new Error(result.error || "Chat is temporarily unavailable.");
        thread.push({ role: "assistant", content: result.answer });
    } catch (error) {
        thread.push({ role: "error", content: error.message || "Chat is temporarily unavailable." });
    } finally {
        state.chatBusy = false;
        if (state.tab === "chat" && state.reports) chat();
    }
}

async function initialize() {
    const tab = location.hash.slice(1);
    if (Object.hasOwn(labels, tab)) state.tab = tab;
    let testFixtureOnly = false;
    try {
        state.saved = await readLedger();
        if (state.saved.transactions.length && !state.sampleVersion && !state.files.length) {
            testFixtureOnly = await python("isTestFixtureLedger", { transactions: state.saved.transactions });
        }
    } catch (error) {
        setToast(error.message);
    }
    if (state.sampleVersion || state.files.length) {
        if (!usingSample()) await refresh();
        return;
    }
    if (!state.saved.transactions.length || testFixtureOnly) {
        await showSample();
        return;
    }
    if (state.saved.transactions.length && !state.saved.transactions.some((row) => row.date.startsWith(state.month))) {
        state.month = state.saved.transactions.at(-1).date.slice(0, 7);
    }
    await refresh();
}
initialize();
