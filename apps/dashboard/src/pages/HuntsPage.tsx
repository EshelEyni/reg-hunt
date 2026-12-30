import type { ReactNode } from "react";
import { api, type Trace, type Turn } from "../api";
import {
  Empty,
  ErrorBox,
  RankBadge,
  Section,
  go,
  isActive,
  methodLabel,
  money,
  seconds,
  short,
  useData,
  when,
} from "../lib";
import { HuntTable } from "./CasesPage";

export function HuntsPage({ huntId }: { huntId?: number }) {
  return huntId === undefined ? <HuntList /> : <HuntView huntId={huntId} />;
}

function HuntList() {
  const hunts = useData(() => api.hunts(), [], {
    pollMs: 3000,
    poll: (data) => (data ?? []).some(isActive),
  });
  return (
    <div className="page">
      <Section title="Hunts" aside={<span className="aside">Every job the hunter has run. Newest first.</span>}>
        <ErrorBox message={hunts.error} />
        {hunts.data && hunts.data.length === 0 ? (
          <Empty>No hunts yet. Open a bug case and hunt it.</Empty>
        ) : (
          <HuntTable hunts={hunts.data ?? []} showCase />
        )}
      </Section>
    </div>
  );
}

function HuntView({ huntId }: { huntId: number }) {
  const hunt = useData(() => api.hunt(huntId), [huntId], {
    pollMs: 2000,
    poll: (data) => !data || isActive(data),
  });
  const done = hunt.data?.status === "done";
  const trace = useData<Trace | null>(
    () => (done ? api.trace(huntId).catch(() => null) : Promise.resolve(null)),
    [huntId, done],
  );
  const item = useData(
    () => (hunt.data ? api.getCase(hunt.data.case_id) : Promise.resolve(undefined)),
    [hunt.data?.case_id],
  );
  const h = hunt.data;
  const culprit = item.data?.culprit_sha ?? "";

  return (
    <div className="page">
      <p><button className="link" onClick={() => go("hunts")}>&larr; Hunts</button></p>
      <ErrorBox message={hunt.error} />
      {h && (
        <>
          <Section
            title={`Hunt #${h.id} on ${h.case_id}`}
            aside={<button className="link" onClick={() => go(`cases/${h.case_id}`)}>Open the case</button>}
          >
            <div className="facts">
              <Fact label="Method" value={methodLabel(h.method)} />
              <Fact label="Result" value={<RankBadge hunt={h} />} />
              <Fact label="Tool calls" value={h.tool_calls} />
              <Fact label="Time" value={h.status === "done" ? seconds(h.seconds) : "-"} />
              <Fact label="Cost" value={money(h.cost_usd)} />
              <Fact label="Started" value={when(h.started_at)} />
            </div>
            {isActive(h) && (
              <p className="notice">
                This hunt is {h.status}. The page updates by itself. An agent hunt takes about 30 seconds.
              </p>
            )}
            {h.error && <ErrorBox message={h.error} />}
          </Section>

          {h.status === "done" && (
            <Section title="The answer">
              {h.suspects.length === 0 ? (
                <Empty>No suspects.</Empty>
              ) : (
                <ol className="suspects">
                  {h.suspects.map((sha, index) => {
                    const right = culprit !== "" && culprit.startsWith(sha.toLowerCase());
                    return (
                      <li key={`${sha}-${index}`} className={right ? "right" : ""}>
                        <span className="mono">{short(sha)}</span>
                        {right && <span className="tag tag-hit">the real culprit</span>}
                      </li>
                    );
                  })}
                </ol>
              )}
              {h.reasoning && <p className="reasoning">{h.reasoning}</p>}
              {culprit && h.rank === null && (
                <p className="muted small">
                  The real culprit was <span className="mono">{short(culprit)}</span> {item.data?.culprit_subject}
                </p>
              )}
            </Section>
          )}

          {trace.data && <TraceView trace={trace.data} />}
          {done && trace.data === null && !trace.loading && (
            <Section title="Step by step">
              <Empty>This method keeps no trace. Only the Claude agent records its steps.</Empty>
            </Section>
          )}
        </>
      )}
    </div>
  );
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="fact">
      <span className="fact-label">{label}</span>
      <span className="fact-value">{value}</span>
    </div>
  );
}

function TraceView({ trace }: { trace: Trace }) {
  const tokens = trace.turns.reduce(
    (sum, turn) => sum + turn.input_tokens + turn.cache_read_tokens + turn.cache_write_tokens + turn.output_tokens,
    0,
  );
  return (
    <Section
      title="Step by step"
      aside={<span className="aside">{trace.turns.length} turns, {tokens.toLocaleString()} tokens, model {trace.model}</span>}
    >
      <details className="prompt">
        <summary>What the agent was told</summary>
        <h4>System prompt</h4>
        <pre>{trace.system_prompt}</pre>
        <h4>First message</h4>
        <pre>{trace.first_message}</pre>
      </details>
      <div className="turns-tools">
        <button className="link" onClick={(event) => toggleAll(event.currentTarget)}>Open all</button>
      </div>
      <ol className="turns">
        {trace.turns.map((turn) => <TurnView key={turn.number} turn={turn} />)}
      </ol>
      {trace.error && <ErrorBox message={`The run ended with: ${trace.error}`} />}
    </Section>
  );
}

function TurnView({ turn }: { turn: Turn }) {
  const submitted = turn.tool_calls.length === 0 && turn.stop_reason === "tool_use";
  const failed = turn.tool_calls.some((call) => call.is_error);
  const action = submitted
    ? "submit_answer"
    : turn.tool_calls.map((call) => `${call.name}(${firstArg(call.input)})`).join(", ") || turn.stop_reason;
  const summary = firstSentence(turn.thinking || turn.text);
  return (
    <li>
      <details className="turn">
        <summary className="turn-head">
          <span className="turn-preview">
            <span className="turn-line">
              <span className="turn-number">Turn {turn.number}</span>
              <span className="turn-action">{action}</span>
              {failed && <span className="tag tag-bug">error</span>}
              {turn.notes.length > 0 && <span className="tag">nudged</span>}
            </span>
            {summary && <span className="turn-summary">{summary}</span>}
          </span>
          <span className="muted small turn-time">{seconds(turn.seconds)}</span>
          <span className="chevron" aria-hidden="true" />
        </summary>
        <div className="turn-body">
          <p className="muted small">
            {money(turn.cost_usd)} &middot; in {turn.input_tokens + turn.cache_read_tokens + turn.cache_write_tokens}, out {turn.output_tokens} tokens
            {turn.cache_read_tokens > 0 && ` (${turn.cache_read_tokens} from cache)`} &middot; stop: {turn.stop_reason}
          </p>
          {turn.thinking.trim() && (
            <>
              <h4>Thinking</h4>
              <p className="thinking">{turn.thinking.trim()}</p>
            </>
          )}
          {turn.text.trim() && (
            <>
              <h4>Text</h4>
              <p className="turn-text">{turn.text.trim()}</p>
            </>
          )}
          {turn.tool_calls.map((call) => (
            <div key={call.id} className={`tool ${call.is_error ? "tool-error" : ""}`}>
              <div className="tool-head">
                <span className="tool-name">{call.name}</span>
                <span className="tool-args">{formatArgs(call.input)}</span>
                {call.is_error && <span className="tag tag-bug">error</span>}
                <span className="muted small">
                  {call.output.split("\n").length} lines &middot; {seconds(call.seconds)}
                </span>
              </div>
              <pre>{call.output || "(empty)"}</pre>
            </div>
          ))}
          {submitted && <p className="muted small">Submitted the answer.</p>}
          {turn.notes.map((note) => <p key={note} className="note">Sent back: {note}</p>)}
        </div>
      </details>
    </li>
  );
}

function toggleAll(button: HTMLButtonElement) {
  const turns = button.closest("section")?.querySelectorAll<HTMLDetailsElement>("details.turn") ?? [];
  const open = button.textContent === "Open all";
  turns.forEach((turn) => { turn.open = open; });
  button.textContent = open ? "Close all" : "Open all";
}

function firstArg(input: Record<string, unknown>): string {
  const value = Object.values(input)[0];
  if (value === undefined) return "";
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return text.length > 60 ? `${text.slice(0, 57)}...` : text;
}

function firstSentence(text: string): string {
  const flat = text.trim().replace(/\s+/g, " ");
  const end = flat.search(/[.!?:](\s|$)/);
  const sentence = end > 0 ? flat.slice(0, end + 1) : flat;
  return sentence.length > 140 ? `${sentence.slice(0, 137)}...` : sentence;
}

function formatArgs(input: Record<string, unknown>): string {
  return Object.entries(input)
    .map(([key, value]) => `${key}=${typeof value === "string" ? JSON.stringify(value) : String(value)}`)
    .join(", ");
}
