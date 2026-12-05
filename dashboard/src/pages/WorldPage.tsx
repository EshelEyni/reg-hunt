import { useState } from "react";
import { api, BUG_KINDS, type BugKind } from "../api";
import { BotName, Empty, ErrorBox, Section, go, short, useData, when } from "../lib";

export function WorldPage() {
  const status = useData(api.worldStatus, []);
  const commits = useData(() => api.commits(25), []);
  const runs = useData(() => api.runs(15), []);
  const bugs = useData(api.bugs, []);
  const [ticks, setTicks] = useState(1);
  const [kind, setKind] = useState<BugKind | "">("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string>();
  const [error, setError] = useState<string>();

  const reloadAll = () => [status, commits, runs, bugs].forEach((item) => item.reload());

  async function act(action: () => Promise<string>) {
    setBusy(true);
    setError(undefined);
    setMessage(undefined);
    try {
      setMessage(await action());
      reloadAll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  const tick = () =>
    act(async () => {
      const result = await api.tick(ticks);
      const found = result.new_cases.length;
      return found
        ? `The CI caught ${found} bug${found > 1 ? "s" : ""}: ${result.new_cases.join(", ")}.`
        : `${ticks} day${ticks > 1 ? "s" : ""} passed. The CI caught no new bugs.`;
    });

  const plant = () =>
    act(async () => {
      const bug = await api.plant(kind || null);
      return `Planted a ${bug.kind} bug in ${bug.function}(). The CI will catch it after ${bug.detect_after} more commits.`;
    });

  const s = status.data;
  const hidden = (bugs.data ?? []).filter((bug) => bug.case_id === null);

  return (
    <div className="page">
      <ErrorBox message={status.error} />
      {s && (
        <div className="stats">
          <Stat label="Pretend day" value={s.tick} note={when(s.clock)} />
          <Stat label="Commits" value={s.commits} note={`head ${short(s.head)}`} />
          <Stat label="Bugs planted" value={s.bugs_planted} note={`${s.bugs_planted - s.bugs_caught} not caught yet`} />
          <Stat label="CI runs" value={s.ci_runs} note={`${s.ci_failures} failed`} />
          <Stat label="Cases" value={s.cases} note="in the inbox" link="inbox" />
        </div>
      )}

      <Section title="Control the world">
        <div className="controls">
          <div className="control">
            <p className="hint">Move time forward. Each day the team makes 1 to 4 commits, then the nightly CI runs.</p>
            <div className="row">
              <label htmlFor="ticks" className="field-inline">Days</label>
              <input id="ticks" type="number" min={1} max={50} value={ticks}
                onChange={(event) => setTicks(Math.max(1, Math.min(50, Number(event.target.value) || 1)))} />
              <button className="primary" disabled={busy} onClick={tick}>{busy ? "Working..." : "Advance"}</button>
            </div>
          </div>
          <div className="control">
            <p className="hint">Plant one bug now, in a random mlx5 function.</p>
            <div className="row">
              <label htmlFor="kind" className="field-inline">Kind</label>
              <select id="kind" value={kind} onChange={(event) => setKind(event.target.value as BugKind | "")}>
                <option value="">Any kind</option>
                {BUG_KINDS.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
              <button disabled={busy} onClick={plant}>Plant bug</button>
            </div>
          </div>
        </div>
        {message && <p className="notice">{message}</p>}
        <ErrorBox message={error} />
      </Section>

      <div className="columns">
        <Section title="Recent commits" aside={<span className="aside">God view: planted bugs are marked</span>}>
          <ErrorBox message={commits.error} />
          {commits.data && commits.data.length === 0 && <Empty>No commits yet. Advance the world.</Empty>}
          <ul className="list mono">
            {commits.data?.map((commit) => (
              <li key={commit.sha} className={`commit commit-${commit.kind}`}>
                <span className="tag-slot">
                  {commit.kind === "bug" && <span className="tag tag-bug">bug</span>}
                  {commit.kind === "distractor" && <span className="tag tag-trap">trap</span>}
                </span>
                <span className="sha">{short(commit.sha)}</span>
                <span className="subject">{commit.subject}</span>
                <span className="muted small"><BotName name={commit.author} /></span>
              </li>
            ))}
          </ul>
        </Section>

        <div className="stack">
          <Section title="Nightly CI">
            <ErrorBox message={runs.error} />
            <ul className="list">
              {runs.data?.map((run) => (
                <li key={run.number} className="ci-run">
                  <span className={`dot ${run.failed_tests.length ? "dot-fail" : "dot-pass"}`} aria-hidden />
                  <span className="mono">#{run.number}</span>
                  <span className="muted small">{when(run.date)}</span>
                  <span className="small">
                    {run.failed_tests.length ? run.failed_tests.join(", ") : "all tests passed"}
                  </span>
                </li>
              ))}
            </ul>
          </Section>
          <Section title="Bugs the CI has not caught yet">
            {hidden.length === 0 ? (
              <Empty>None. Every planted bug has a report.</Empty>
            ) : (
              <ul className="list">
                {hidden.map((bug) => (
                  <li key={bug.culprit_sha} className="small">
                    <span className="tag tag-bug">{bug.kind}</span> {bug.function}() in{" "}
                    <span className="mono">{bug.path.split("/").pop()}</span>{" "}
                    <span className="muted">
                      caught after {bug.detect_after} commits ({bug.commits_since} so far)
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value, note, link }: { label: string; value: number; note: string; link?: string }) {
  const body = (
    <>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      <span className="stat-note">{note}</span>
    </>
  );
  return link ? (
    <button className="stat stat-link" onClick={() => go(link)}>{body}</button>
  ) : (
    <div className="stat">{body}</div>
  );
}
