import { api, type SplitScore } from "../api";
import { Empty, ErrorBox, Section, methodLabel, money, percent, useData } from "../lib";

const SPLIT_NOTES: Record<string, string> = {
  dev: "Real mlx5 bugs from before mid-2026. The model may have seen some in training.",
  test: "Real mlx5 bugs after the model's training cutoff. The honest score.",
  world: "Bugs planted by the mock world. New, so no model has seen them.",
};

export function ScoresPage() {
  const evals = useData(api.evals, []);
  const live = useData(api.scores, []);

  return (
    <div className="page">
      <Section title="Eval runs" aside={<span className="aside">From reg-hunt eval run. Top-1: the culprit is the first suspect.</span>}>
        <ErrorBox message={evals.error} />
        {evals.data && evals.data.length === 0 && <Empty>No eval runs saved yet.</Empty>}
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Run</th>
                <th>Split</th>
                <th className="num">Cases</th>
                <th>Top-1</th>
                <th className="num">Top-3</th>
                <th className="num">Top-10</th>
                <th className="num">Time per case</th>
                <th className="num">Cost per case</th>
              </tr>
            </thead>
            <tbody>
              {evals.data?.flatMap((run) =>
                Object.entries(run.splits)
                  .filter(([split]) => split !== "all")
                  .map(([split, score]) => (
                    <tr key={`${run.name}-${split}`}>
                      <td className="nowrap">
                        <span className="mono">{run.name}</span>
                      </td>
                      <td className="nowrap" title={SPLIT_NOTES[split]}>{split}</td>
                      <td className="num">{score.n}</td>
                      <td><Top1 score={score} /></td>
                      <td className="num">{percent(score.top3)}</td>
                      <td className="num">{percent(score.top10)}</td>
                      <td className="num">{score.seconds_per_case.toFixed(0)}s</td>
                      <td className="num">{money(score.cost_per_case)}</td>
                    </tr>
                  )),
              )}
            </tbody>
          </table>
        </div>
        <ul className="legend small muted">
          {Object.entries(SPLIT_NOTES).map(([split, note]) => (
            <li key={split}><strong>{split}:</strong> {note}</li>
          ))}
        </ul>
      </Section>

      <Section title="Hunts from this dashboard" aside={<span className="aside">Graded against the planted bug</span>}>
        <ErrorBox message={live.error} />
        {live.data && live.data.length === 0 && <Empty>No finished hunts yet.</Empty>}
        {live.data && live.data.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Method</th>
                  <th className="num">Graded hunts</th>
                  <th className="num">Found #1</th>
                  <th className="num">In top 3</th>
                  <th className="num">Hand-filed (no answer key)</th>
                  <th className="num">Total cost</th>
                </tr>
              </thead>
              <tbody>
                {live.data.map((score) => (
                  <tr key={score.method}>
                    <td>{methodLabel(score.method)}</td>
                    <td className="num">{score.hunts}</td>
                    <td className="num">{score.top1} {score.hunts > 0 && <span className="muted">({percent(score.top1 / score.hunts)})</span>}</td>
                    <td className="num">{score.top3}</td>
                    <td className="num">{score.unscored}</td>
                    <td className="num">{money(score.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
    </div>
  );
}

/** Top-1 as a number plus a bar that shows the 95% confidence range. */
function Top1({ score }: { score: SplitScore }) {
  return (
    <div className="top1" title={`95% confidence: ${percent(score.top1_low)} to ${percent(score.top1_high)}`}>
      <span className="top1-value">{percent(score.top1)}</span>
      <span className="ci-track" aria-hidden>
        <span className="ci-range" style={{ left: percent(score.top1_low), width: percent(score.top1_high - score.top1_low) }} />
        <span className="ci-point" style={{ left: percent(score.top1) }} />
      </span>
      <span className="muted small nowrap">{percent(score.top1_low)}-{percent(score.top1_high)}</span>
    </div>
  );
}
