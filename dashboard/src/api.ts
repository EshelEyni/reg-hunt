// Types and calls for the three services. The types mirror the Python pydantic models.

export type BugKind = "off-by-one" | "ignored-error" | "memory-leak" | "missing-unlock";
export const BUG_KINDS: BugKind[] = ["off-by-one", "ignored-error", "memory-leak", "missing-unlock"];

export interface WorldStatus {
  tick: number;
  clock: string;
  head: string;
  root_sha: string;
  commits: number;
  bugs_planted: number;
  bugs_caught: number;
  ci_runs: number;
  ci_failures: number;
  cases: number;
}

export interface WorldCommit {
  sha: string;
  tick: number;
  kind: "noise" | "bug" | "distractor";
  author: string;
  subject: string;
  path: string;
  function: string;
  date: string;
}

export interface PlantedBug {
  culprit_sha: string;
  kind: BugKind;
  path: string;
  function: string;
  line: number;
  subject: string;
  date: string;
  detect_after: number;
  commits_since: number;
  case_id: string | null;
}

export interface CiRun {
  number: number;
  tick: number;
  head: string;
  date: string;
  failed_tests: string[];
}

export interface Case {
  id: string;
  split: string;
  bug_report: string;
  base_sha: string;
  fix_sha: string;
  fix_subject: string;
  fix_date: string;
  culprit_sha: string; // Empty for hand-filed reports: nobody knows the answer.
  culprit_subject: string;
  culprit_date: string;
  mlx5_commits_between: number;
}

export type HuntStatus = "queued" | "running" | "done" | "failed" | "skipped";

export interface Hunt {
  id: number;
  case_id: string;
  method: string;
  status: HuntStatus;
  attempts: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  suspects: string[];
  reasoning: string;
  rank: number | null;
  cost_usd: number;
  tool_calls: number;
  seconds: number;
}

export interface ToolCall {
  id: string;
  name: string;
  input: Record<string, unknown>;
  output: string;
  is_error: boolean;
  seconds: number;
}

export interface Turn {
  number: number;
  model: string;
  stop_reason: string | null;
  thinking: string;
  text: string;
  tool_calls: ToolCall[];
  notes: string[];
  input_tokens: number;
  output_tokens: number;
  cache_write_tokens: number;
  cache_read_tokens: number;
  cost_usd: number;
  seconds: number;
}

export interface Trace {
  case_id: string;
  method: string;
  model: string;
  system_prompt: string;
  first_message: string;
  turns: Turn[];
  answer: { suspects?: string[]; reasoning?: string; confidence?: number } | null;
  error: string | null;
}

export interface Budget {
  daily_budget_usd: number;
  spent_today_usd: number;
  left_usd: number;
}

export interface SplitScore {
  n: number;
  top1: number;
  top1_low: number;
  top1_high: number;
  top3: number;
  top10: number;
  errors: number;
  seconds_per_case: number;
  cost_per_case: number;
}

export interface EvalRun {
  name: string;
  method: string;
  splits: Record<string, SplitScore>;
}

export interface MethodScore {
  method: string;
  hunts: number;
  top1: number;
  top3: number;
  unscored: number;
  cost_usd: number;
}

export interface PastBug {
  id: string;
  date: string;
  title: string;
  report: string;
  culprit_sha: string;
  culprit_subject: string;
}

export interface SearchResponse {
  hits: { bug: PastBug; score: number }[];
  text: string;
}

/** An error from a service, with the message it sent back. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(service: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/${service}${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const detail = (await response.json()).detail;
      if (typeof detail === "string") message = detail;
      else if (detail) message = JSON.stringify(detail);
    } catch {
      // The body was not JSON. Keep the status text.
    }
    if (response.status === 502 || response.status === 504 || response.status === 500) {
      message = `The ${service} service is not answering. Start it with: uv run reg-hunt serve ${service}`;
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

export const api = {
  worldStatus: () => call<WorldStatus>("world", "/status"),
  tick: (n: number) => call<{ status: WorldStatus; new_cases: string[] }>("world", "/tick", { n }),
  plant: (kind: BugKind | null) => call<PlantedBug>("world", "/plant", { kind }),
  commits: (limit = 30) => call<WorldCommit[]>("world", `/commits?limit=${limit}`),
  bugs: () => call<PlantedBug[]>("world", "/bugs"),
  runs: (limit = 30) => call<CiRun[]>("world", `/runs?limit=${limit}`),
  cases: () => call<Case[]>("world", "/cases"),
  reports: () => call<Case[]>("world", "/reports"),
  getCase: (id: string) => call<Case>("world", `/cases/${encodeURIComponent(id)}`),
  fileReport: (title: string, text: string) => call<Case>("world", "/reports", { title, text }),

  search: (query: string, k = 5) => call<SearchResponse>("knowledge", "/search", { query, k }),

  methods: () => call<string[]>("hunter", "/methods"),
  budget: () => call<Budget>("hunter", "/budget"),
  hunts: (limit = 500) => call<Hunt[]>("hunter", `/hunts?limit=${limit}`),
  hunt: (id: number) => call<Hunt>("hunter", `/hunts/${id}`),
  trace: (id: number) => call<Trace>("hunter", `/hunts/${id}/trace`),
  submitHunt: (caseId: string, method: string) =>
    call<Hunt>("hunter", "/hunts", { case_id: caseId, method }),
  evals: () => call<EvalRun[]>("hunter", "/evals"),
  scores: () => call<MethodScore[]>("hunter", "/scores"),
};
