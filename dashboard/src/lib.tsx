import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { Hunt, HuntStatus } from "./api";

// -- Routing: the page lives in the URL hash, like #/inbox/world-003 -------------------

export function useRoute(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const [parts, setParts] = useState(read);
  useEffect(() => {
    const update = () => setParts(read());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return parts;
}

export function go(path: string): void {
  window.location.hash = `#/${path}`;
}

// -- Data loading ----------------------------------------------------------------------

export interface Loaded<T> {
  data: T | undefined;
  error: string | undefined;
  loading: boolean;
  reload: () => void;
}

/**
 * Load data, and load it again every `pollMs` while `poll` is true.
 * A failed reload keeps the last good data on screen and shows the error next to it.
 */
export function useData<T>(
  load: () => Promise<T>,
  deps: unknown[],
  options: { pollMs?: number; poll?: (data: T | undefined) => boolean } = {},
): Loaded<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const loadRef = useRef(load);
  loadRef.current = load;
  const pollRef = useRef(options.poll);
  pollRef.current = options.poll;

  const reload = useCallback(() => {
    setLoading(true);
    loadRef
      .current()
      .then((value) => {
        setData(value);
        setError(undefined);
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setLoading(false));
  }, deps);

  useEffect(reload, [reload]);

  useEffect(() => {
    if (!options.pollMs) return;
    const timer = window.setInterval(() => {
      if (!pollRef.current || pollRef.current(data)) reload();
    }, options.pollMs);
    return () => window.clearInterval(timer);
  }, [options.pollMs, reload, data]);

  return { data, error, loading, reload };
}

export const isActive = (hunt: Hunt) => hunt.status === "queued" || hunt.status === "running";

// -- Formatting ------------------------------------------------------------------------

export const short = (sha: string) => sha.slice(0, 12);
export const money = (usd: number) => (usd === 0 ? "$0" : usd < 0.01 ? "<$0.01" : `$${usd.toFixed(2)}`);
export const percent = (value: number) => `${(value * 100).toFixed(0)}%`;
export const seconds = (value: number) => `${value.toFixed(value < 10 ? 1 : 0)}s`;

export function when(iso: string | null): string {
  if (!iso) return "-";
  const date = new Date(iso);
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** The first line of a bug report is its title. */
export const title = (report: string) => report.split("\n")[0] ?? report;

// What each method costs, so nobody spends money by surprise.
export const METHOD_INFO: Record<string, { label: string; cost: string; paid: boolean }> = {
  recency: { label: "Recency", cost: "free", paid: false },
  keyword: { label: "Keyword", cost: "free", paid: false },
  claude: { label: "Claude agent", cost: "about $0.15", paid: true },
  "claude-rag": { label: "Claude + past bugs", cost: "about $0.15", paid: true },
};

export const methodLabel = (method: string) => METHOD_INFO[method]?.label ?? method;

// -- Small pieces ----------------------------------------------------------------------

export function StatusPill({ status }: { status: HuntStatus }) {
  return <span className={`pill pill-${status}`}>{status}</span>;
}

export function RankBadge({ hunt }: { hunt: Hunt }) {
  if (hunt.status !== "done") return <StatusPill status={hunt.status} />;
  if (hunt.case_id.startsWith("report-")) return <span className="pill pill-unknown">no answer key</span>;
  if (hunt.error && hunt.suspects.length === 0) return <span className="pill pill-failed">error</span>;
  if (hunt.rank === 1) return <span className="pill pill-hit">found #1</span>;
  if (hunt.rank) return <span className="pill pill-near">rank {hunt.rank}</span>;
  return <span className="pill pill-miss">missed</span>;
}

const BOT_TIP = "This is a bot, not a real person. It is part of the demo data. Its commits are made up by this app.";

/** A small robot icon. */
export function BotIcon() {
  return (
    <svg className="bot-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden>
      <path d="M8 1.5v2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      <circle cx="8" cy="1.5" r="1" fill="currentColor" />
      <rect x="2.5" y="4" width="11" height="9" rx="2.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
      <circle cx="6" cy="8" r="1.2" fill="currentColor" />
      <circle cx="10" cy="8" r="1.2" fill="currentColor" />
      <path d="M6 11h4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

/** The name of a made-up team member, marked with a robot icon. */
export function BotName({ name }: { name: string }) {
  return (
    <span className="bot-name" title={BOT_TIP} aria-label={`${name} (bot, demo data)`}>
      <BotIcon />
      {name}
    </span>
  );
}

export function ErrorBox({ message }: { message: string | undefined }) {
  if (!message) return null;
  return (
    <div className="error" role="alert">
      {message}
    </div>
  );
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="section">
      <header className="section-head">
        <h2>{title}</h2>
        {aside}
      </header>
      {children}
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}
