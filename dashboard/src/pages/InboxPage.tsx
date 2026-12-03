import { useState } from "react";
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
  title,
  useData,
  when,
} from "../lib";

/** The latest hunt for each case, so the inbox shows where each report stands. */
function latestByCase(hunts: Hunt[]): Map<string, Hunt> {
  const latest = new Map<string, Hunt>();
  for (const hunt of hunts) {
    const seen = latest.get(hunt.case_id);
    if (!seen || hunt.id > seen.id) latest.set(hunt.case_id, hunt);
  }
  return latest;
}

export function InboxPage({ caseId }: { caseId?: string }) {
  const cases = useData(async () => [...(await api.reports()), ...(await api.cases())], []);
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

  const latest = latestByCase(hunts.data ?? []);
  const sorted = [...(cases.data ?? [])].sort((a, b) => b.fix_date.localeCompare(a.fix_date));

  return (
    <div className="page">
      <Section
        title="Inbox"
        aside={<span className="aside">{sorted.length} bug reports. Newest first.</span>}
      >
        <ErrorBox message={cases.error ?? hunts.error} />
        {cases.data && sorted.length === 0 && (
          <Empty>No bug reports yet. Advance the world until the CI catches a bug.</Empty>
        )}
        <div className="table-wrap">
          <table className="table clickable">
            <thead>
              <tr>
                <th>Case</th>
                <th>Report</th>
                <th>Filed</th>
                <th>Latest hunt</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((item) => {
                const hunt = latest.get(item.id);
                return (
                  <tr key={item.id} onClick={() => go(`inbox/${item.id}`)}>
                    <td className="mono nowrap">{item.id}</td>
                    <td className="wrap">{title(item.bug_report)}</td>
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
      <p><button className="link" onClick={() => go("inbox")}>&larr; Inbox</button></p>
      <ErrorBox message={item.error} />
      {c && (
        <>
          <Section title={`${c.id}: ${title(c.bug_report)}`}>
            <pre className="report">{c.bug_report}</pre>
            <p className="muted small">
              The agent sees the code as of commit <span className="mono">{short(c.base_sha)}</span>.
            </p>
          </Section>

          <Section title="Hunt this bug">
            <HuntButton caseId={c.id} methods={methods} onStarted={onHunt} />
          </Section>

          <Section title="Hunts on this case">
            {hunts.length === 0 ? (
              <Empty>No hunts yet.</Empty>
            ) : (
              <HuntTable hunts={hunts} />
            )}
          </Section>

          <Section title="The answer">
            {c.culprit_sha === "" ? (
              <Empty>An engineer filed this report by hand, so no one knows the answer.</Empty>
            ) : showAnswer ? (
              <p>
                <span className="mono">{short(c.culprit_sha)}</span> {c.culprit_subject}
                <span className="muted"> ({c.mlx5_commits_between} commits before the report)</span>
              </p>
            ) : (
              <button onClick={() => setShowAnswer(true)}>Show the planted bug</button>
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
