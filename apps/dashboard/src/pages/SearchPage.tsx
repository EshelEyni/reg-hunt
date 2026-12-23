import { useState, type FormEvent } from "react";
import { api, type SearchResponse } from "../api";
import { Empty, ErrorBox, Section, short } from "../lib";

export function SearchPage() {
  return (
    <div className="page">
      <SearchPastBugs />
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
