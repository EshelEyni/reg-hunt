import { useState } from "react";
import { api, type Hunt } from "./api";
import { ErrorBox, METHOD_INFO, go, methodLabel } from "./lib";

/**
 * Start a hunt on one case. Paid methods ask for a second click first, so a stray click
 * never spends money.
 */
export function HuntButton({ caseId, methods, onStarted }: {
  caseId: string;
  methods: string[];
  onStarted?: (hunt: Hunt) => void;
}) {
  const [method, setMethod] = useState("keyword");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const info = METHOD_INFO[method];

  async function start() {
    if (info?.paid && !confirming) {
      setConfirming(true);
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const hunt = await api.submitHunt(caseId, method);
      setConfirming(false);
      onStarted?.(hunt);
      go(`hunts/${hunt.id}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="hunt-button">
      <div className="row">
        <label className="field-inline" htmlFor={`method-${caseId}`}>
          Method
        </label>
        <select
          id={`method-${caseId}`}
          value={method}
          onChange={(event) => {
            setMethod(event.target.value);
            setConfirming(false);
          }}
        >
          {methods.map((name) => (
            <option key={name} value={name}>
              {methodLabel(name)} ({METHOD_INFO[name]?.cost ?? "?"})
            </option>
          ))}
        </select>
        <button className={confirming ? "danger" : "primary"} disabled={busy} onClick={start}>
          {busy ? "Starting..." : confirming ? `Yes, spend ${info?.cost}` : "Hunt"}
        </button>
        {confirming && (
          <button className="quiet" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        )}
      </div>
      {confirming && <p className="hint">This calls the Claude API and counts toward the daily budget.</p>}
      <ErrorBox message={error} />
    </div>
  );
}
