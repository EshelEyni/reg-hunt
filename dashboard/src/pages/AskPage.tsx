import { useState, type FormEvent } from "react";
import { api, type Case, type SearchResponse } from "../api";
import { HuntButton } from "../HuntButton";
import { Empty, ErrorBox, Section, go, short, useData } from "../lib";

export function AskPage() {
  return (
    <div className="page">
      <SearchPastBugs />
      <FileReport />
    </div>
  );
}

function SearchPastBugs() {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResponse>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  async function search(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setError(undefined);
    try {
      setResult(await api.search(query, 6));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Search past bugs" aside={<span className="aside">Free. 1,929 real mlx5 fixes.</span>}>
      <form className="row" onSubmit={search}>
        <label htmlFor="query" className="sr-only">Search</label>
        <input
          id="query"
          className="grow"
          placeholder="For example: memory leak in the eswitch on error"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <button className="primary" disabled={busy || !query.trim()}>{busy ? "Searching..." : "Search"}</button>
      </form>
      <ErrorBox message={error} />
      {result && result.hits.length === 0 && <Empty>No similar past bugs.</Empty>}
      <ul className="hits">
        {result?.hits.map(({ bug, score }) => (
          <li key={bug.id}>
            <div className="hit-head">
              <strong>{bug.title}</strong>
              <span className="muted small">fixed {bug.date.slice(0, 10)} &middot; score {score.toFixed(1)}</span>
            </div>
            <p className="small">
              Caused by <span className="mono">{short(bug.culprit_sha)}</span> {bug.culprit_subject}
            </p>
            <details>
              <summary className="small">Report</summary>
              <pre className="report">{bug.report}</pre>
            </details>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function FileReport() {
  const [reportTitle, setReportTitle] = useState("");
  const [text, setText] = useState("");
  const [filed, setFiled] = useState<Case>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const methods = useData(api.methods, []);
  const reports = useData(api.reports, []);

  async function file(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      setFiled(await api.fileReport(reportTitle, text));
      setReportTitle("");
      setText("");
      reports.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="File a bug report" aside={<span className="aside">The agent hunts it in the world's current code</span>}>
      <form className="form" onSubmit={file}>
        <label htmlFor="report-title">Title</label>
        <input id="report-title" value={reportTitle} placeholder="RX traffic stalls after a ring resize"
          onChange={(event) => setReportTitle(event.target.value)} />
        <label htmlFor="report-text">What happens</label>
        <textarea id="report-text" rows={6} value={text}
          placeholder="Paste the kernel log, the steps, and what you expected."
          onChange={(event) => setText(event.target.value)} />
        <div className="row">
          <button className="primary" disabled={busy || reportTitle.trim().length < 3 || text.trim().length < 10}>
            {busy ? "Filing..." : "File report"}
          </button>
          <span className="hint">No one knows the answer to a hand-filed report, so its hunts are not scored.</span>
        </div>
      </form>
      <ErrorBox message={error} />
      {filed && (
        <div className="filed">
          <p className="notice">Filed as <span className="mono">{filed.id}</span>. Hunt it now:</p>
          <HuntButton caseId={filed.id} methods={methods.data ?? []} />
        </div>
      )}
      {reports.data && reports.data.length > 0 && (
        <>
          <h3 className="subhead">Filed by hand</h3>
          <ul className="list">
            {reports.data.map((item) => (
              <li key={item.id}>
                <button className="link" onClick={() => go(`inbox/${item.id}`)}>
                  <span className="mono">{item.id}</span> {item.fix_subject}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </Section>
  );
}
