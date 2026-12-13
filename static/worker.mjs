import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";

const engine = (async () => {
    const [python, source] = await Promise.all([loadPyodide(), fetch("./finance.py")]);
    if (!source.ok) throw new Error("Could not load the statement processor.");
    await python.runPythonAsync(await source.text());
    return python;
})();

const operations = {
    parse: "parse_statement(**request)",
    categorize: "categorize_transactions(**request)",
    deduplicate: "deduplicate_transactions(**request)",
    duplicateAccounts: "duplicate_accounts(**request)",
    clearSample: "clear_sample_transactions(**request)",
    isTestFixtureLedger: "is_test_fixture_ledger(**request)",
    matchingAccounts: "matching_statement_accounts(**request)",
    mergeAccounts: "merge_duplicate_accounts(**request)",
    report: "reporting_snapshot(**request)",
    export: "export_csv(**request)",
};

self.onmessage = async ({ data: { id, operation, payload } }) => {
    let python;
    try {
        if (!Object.hasOwn(operations, operation)) throw new Error("Unknown operation.");
        python = await engine;
        python.globals.set("request_json", JSON.stringify(payload));
        const response = python.runPython(`request = json.loads(request_json)\njson.dumps(${operations[operation]})`);
        self.postMessage({ id, data: JSON.parse(response) });
    } catch (error) {
        const message = error.message.match(/(?:ValueError|Error): ([^\n]+)\s*$/)?.[1] || error.message;
        self.postMessage({ id, error: message });
    } finally {
        python?.globals.delete("request_json");
        python?.globals.delete("request");
    }
};
