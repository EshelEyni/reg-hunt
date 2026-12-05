import { useState } from "react";
import { api } from "./api";
import { Welcome } from "./Welcome";
import { go, money, useData, useRoute } from "./lib";
import { AskPage } from "./pages/AskPage";
import { HuntsPage } from "./pages/HuntsPage";
import { InboxPage } from "./pages/InboxPage";
import { ScoresPage } from "./pages/ScoresPage";
import { WorldPage } from "./pages/WorldPage";

const PAGES = [
  { path: "world", label: "World" },
  { path: "inbox", label: "Inbox" },
  { path: "hunts", label: "Hunts" },
  { path: "scores", label: "Scores" },
  { path: "ask", label: "Ask" },
];

export function App() {
  const [page = "world", id] = useRoute();
  const [welcome, setWelcome] = useState(true); // Opens on every page load.
  const budget = useData(api.budget, [page, id], { pollMs: 10000 });

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <button className="brand" onClick={() => go("world")}>
            <span className="brand-mark" aria-hidden>reg</span>
            <span>Regression Hunter</span>
          </button>
          <nav className="nav" aria-label="Pages">
            {PAGES.map((item) => (
              <a key={item.path} href={`#/${item.path}`} className={page === item.path ? "active" : ""}
                aria-current={page === item.path ? "page" : undefined}>
                {item.label}
              </a>
            ))}
          </nav>
          <button className="quiet help" onClick={() => setWelcome(true)}>How it works</button>
          <div className="budget" title="The hunter refuses new paid hunts once today's budget is used up.">
            {budget.data ? (
              <>
                <span className="budget-label">Today</span>
                <span className="budget-value">
                  {money(budget.data.spent_today_usd)} of {money(budget.data.daily_budget_usd)}
                </span>
                <span className="budget-track" aria-hidden>
                  <span
                    className="budget-fill"
                    style={{ width: `${Math.min(100, (budget.data.spent_today_usd / budget.data.daily_budget_usd) * 100)}%` }}
                  />
                </span>
              </>
            ) : (
              <span className="budget-label">{budget.error ? "Hunter offline" : "..."}</span>
            )}
          </div>
        </div>
      </header>
      <main className="main">
        {page === "world" && <WorldPage />}
        {page === "inbox" && <InboxPage caseId={id} />}
        {page === "hunts" && <HuntsPage huntId={id ? Number(id) : undefined} />}
        {page === "scores" && <ScoresPage />}
        {page === "ask" && <AskPage />}
        {!PAGES.some((item) => item.path === page) && (
          <p>
            No page here. <button className="link" onClick={() => go("world")}>Go to the world</button>
          </p>
        )}
      </main>
      <Welcome open={welcome} onClose={() => setWelcome(false)} />
    </div>
  );
}
