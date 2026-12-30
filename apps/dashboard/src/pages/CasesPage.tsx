import { useEffect, useState, type FormEvent } from "react";
import { api, type Case, type Hunt } from "../api";
import { HuntButton } from "../HuntButton";
import {
  Empty,
  ErrorBox,
  RankBadge,
  Section,
  go,
  isActive,
  methodLabel,
  money,
  short,
  splitLabel,
  title,
  useData,
  when,
} from "../lib";

const PAGE_SIZE = 50;

/** The latest hunt for each case, so the list shows where each case stands. */
function latestByCase(hunts: Hunt[]): Map<string, Hunt> {
  const latest = new Map<string, Hunt>();
  for (const hunt of hunts) {
    const seen = latest.get(hunt.case_id);
    if (!seen || hunt.id > seen.id) latest.set(hunt.case_id, hunt);
  }
  return latest;
}

export function CasesPage({ caseId }: { caseId?: string }) {
  const hunts = useData(() => api.hunts(), [], {
    pollMs: 3000,
    poll: (data) => (data ?? []).some(isActive),
  });
  const methods = useData(api.methods, []);

  if (caseId) {
    return (
      <CaseView
        caseId={caseId}
        hunts={(hunts.data ?? []).filter((hunt) => hunt.case_id === caseId)}
        methods={methods.data ?? []}
        onHunt={hunts.reload}
      />
    );
  }
  return <CaseList hunts={hunts.data ?? []} huntsError={hunts.error} />;
}

function CaseList({ hunts, huntsError }: { hunts: Hunt[]; huntsError?: string }) {
  const [split, setSplit] = useState("");
  const [typed, setTyped] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const cases = useData(() => api.cases(split, query, PAGE_SIZE, offset), [split, query, offset]);

  useEffect(() => setOffset(0), [split, query]);

  const latest = latestByCase(hunts);
  const total = cases.data?.total ?? 0;

  function search(event: FormEvent) {
    event.preventDefault();
    setQuery(typed.trim());
  }

  return (
    <div className="page">
      <Section
        title="Bug cases"
        aside={<span className="aside">Real mlx5 bugs and their fixes. Newest first.</span>}
      >
        <p className="hint">
          Each case is a real bug report from the Linux kernel. The answer is the commit that caused the
          bug. The fix names it in its <span className="mono">Fixes:</span> line.
        </p>
        <form className="row" onSubmit={search}>
          <label htmlFor="split" className="field-inline">Set</label>
          <select id="split" value={split} onChange={(event) => setSplit(event.target.value)}>
            <option value="">All</option>
            <option value="dev">Practice (dev): fixed before July 2026</option>
            <option value="test">Exam (test): fixed July 2026 or later</option>
          </select>
          <label htmlFor="case-query" className="sr-only">Words in the report</label>
          <input id="case-query" className="grow" placeholder="Words in the report, like eswitch leak"
            value={typed} onChange={(event) => setTyped(event.target.value)} />
          <button disabled={typed.trim() === query}>Filter</button>
        </form>
        <ErrorBox message={cases.error ?? huntsError} />
        {cases.data && total === 0 && <Empty>No cases match.</Empty>}
        {total > 0 && (
          <>
            <div className="table-wrap">
              <table className="table clickable">
                <thead>
                  <tr>
                    <th>Case</th>
                    <th>Report</th>
                    <th>Set</th>
                    <th>Fixed</th>
                    <th>Latest hunt</th>
                  </tr>
                </thead>
                <tbody>
                  {cases.data?.cases.map((item) => {
                    const hunt = latest.get(item.id);
                    return (
                      <tr key={item.id} onClick={() => go(`cases/${item.id}`)}>
                        <td className="mono nowrap">{item.id}</td>
                        <td className="wrap">{item.title}</td>
                        <td className="nowrap muted">{splitLabel(item.split)}</td>
                        <td className="nowrap muted">{when(item.fix_date)}</td>
                        <td className="nowrap">
                          {hunt ? (
                            <>
                              <RankBadge hunt={hunt} /> <span className="muted small">{methodLabel(hunt.method)}</span>
                            </>
                          ) : (
                            <span className="muted small">not hunted</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="row">
              <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
                &larr; Newer
              </button>
              <span className="muted small">
                {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total.toLocaleString()}
              </span>
              <button disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>
                Older &rarr;
              </button>
            </div>
          </>
        )}
      </Section>
    </div>
  );
}

function CaseView({ caseId, hunts, methods, onHunt }: {
  caseId: string;
  hunts: Hunt[];
  methods: string[];
  onHunt: () => void;
}) {
  const item = useData(() => api.getCase(caseId), [caseId]);
  const [showAnswer, setShowAnswer] = useState(false);
  const c: Case | undefined = item.data;

  return (
    <div className="page">
      <p><button className="link" onClick={() => go("cases")}>&larr; Bug cases</button></p>
      <ErrorBox message={item.error} />
      {c && (
        <>
          <Section title={`${c.id}: ${title(c.bug_report)}`} aside={<span className="aside">{splitLabel(c.split)}</span>}>
            <pre className="report">{c.bug_report}</pre>
            <p className="muted small">
              The agent sees the code as of commit <span className="mono">{short(c.base_sha)}</span>, just
              before the fix. It cannot see the fix or anything after it.
            </p>
          </Section>

          <Section title="Hunt this bug">
            <HuntButton caseId={c.id} methods={methods} onStarted={onHunt} />
          </Section>

          <Section title="Hunts on this case">
            {hunts.length === 0 ? <Empty>No hunts yet.</Empty> : <HuntTable hunts={hunts} />}
          </Section>

          <Section title="The answer">
            {showAnswer ? (
              <div>
                <p>
                  <strong>Caused by</strong> <span className="mono">{short(c.culprit_sha)}</span> {c.culprit_subject}
                  <span className="muted"> ({when(c.culprit_date)})</span>
                </p>
                <p>
                  <strong>Fixed by</strong> <span className="mono">{short(c.fix_sha)}</span> {c.fix_subject}
                  <span className="muted"> ({when(c.fix_date)})</span>
                </p>
                <p className="muted small">
                  {c.mlx5_commits_between} other mlx5 commits landed between the bug and the fix.
                </p>
              </div>
            ) : (
              <button onClick={() => setShowAnswer(true)}>Show the answer</button>
            )}
          </Section>
        </>
      )}
    </div>
  );
}

export function HuntTable({ hunts, showCase = false }: { hunts: Hunt[]; showCase?: boolean }) {
  return (
    <div className="table-wrap">
      <table className="table clickable">
        <thead>
          <tr>
            <th>Hunt</th>
            {showCase && <th>Case</th>}
            <th>Method</th>
            <th>Result</th>
            <th className="num">Tools</th>
            <th className="num">Time</th>
            <th className="num">Cost</th>
            <th>Started</th>
          </tr>
        </thead>
        <tbody>
          {hunts.map((hunt) => (
            <tr key={hunt.id} onClick={() => go(`hunts/${hunt.id}`)}>
              <td className="mono">#{hunt.id}</td>
              {showCase && <td className="mono nowrap">{hunt.case_id}</td>}
              <td className="nowrap">{methodLabel(hunt.method)}</td>
              <td className="nowrap"><RankBadge hunt={hunt} /></td>
              <td className="num">{hunt.tool_calls}</td>
              <td className="num">{hunt.status === "done" ? `${hunt.seconds.toFixed(0)}s` : "-"}</td>
              <td className="num">{money(hunt.cost_usd)}</td>
              <td className="nowrap muted">{when(hunt.started_at ?? hunt.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
