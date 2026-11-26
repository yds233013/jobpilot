import { useEffect, useState } from "react";
import { getJson, type Meta } from "./api";
import { Link } from "./components/common";
import { match, useLocation } from "./lib/router";
import { ComparePage, EvalRunPage, EvalsPage } from "./pages/Evals";
import { MonitorPage } from "./pages/Monitor";
import { ApplicationPage, PipelinePage } from "./pages/Pipeline";
import { TodayPage } from "./pages/Today";
import { TraceMessagePage, TraceRunPage, TraceTaskPage, TracesPage } from "./pages/Traces";

const NAV = [
  ["/", "Today"],
  ["/pipeline", "Pipeline"],
  ["/evals", "Evals"],
  ["/monitor", "Monitor"],
  ["/traces", "Traces"],
] as const;

type Theme = "auto" | "light" | "dark";

function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return (localStorage.getItem("jp-theme") as Theme) || "auto";
    } catch {
      return "auto";
    }
  });
  useEffect(() => {
    if (theme === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("jp-theme", theme);
    } catch {
      /* storage unavailable: the theme just isn't remembered */
    }
  }, [theme]);
  return [theme, setTheme];
}

function Route({ path, query, meta }: { path: string; query: URLSearchParams; meta: Meta | null }) {
  let m: Record<string, string> | null;
  if (path === "/" || path === "/today") return <TodayPage meta={meta} />;
  if (path === "/pipeline") return <PipelinePage />;
  if ((m = match("/pipeline/:id", path))) return <ApplicationPage id={m.id} meta={meta} />;
  if (path === "/evals") return <EvalsPage />;
  if (path === "/evals/compare") return <ComparePage a={query.get("a") ?? ""} b={query.get("b") ?? ""} />;
  if ((m = match("/evals/:id", path))) return <EvalRunPage id={m.id} />;
  if (path === "/monitor") return <MonitorPage />;
  if (path === "/traces") return <TracesPage />;
  if ((m = match("/traces/:run/messages/:message", path))) return <TraceMessagePage run={m.run} message={m.message} />;
  if ((m = match("/traces/:run/tasks/*task", path))) return <TraceTaskPage run={m.run} task={m.task} />;
  if ((m = match("/traces/:run", path))) return <TraceRunPage run={m.run} />;
  return <p>Not found. <Link to="/">Go to Today</Link></p>;
}

export function App() {
  const { path, query } = useLocation();
  const [meta, setMeta] = useState<Meta | null>(null);
  const [theme, setTheme] = useTheme();
  useEffect(() => {
    getJson<Meta>("/api/meta").then(setMeta).catch(() => setMeta(null));
  }, []);
  const section = "/" + (path.split("/")[1] ?? "");
  return (
    <>
      <header className="top">
        <span className="brand">JobPilot</span>
        <nav>
          {NAV.map(([to, name]) => (
            <Link key={to} to={to} className={(to === "/" ? section === "/" || section === "/today" : section === to) ? "active" : ""}>
              {name}
            </Link>
          ))}
        </nav>
        <span className="spacer" />
        {meta?.demo && (
          <span className="demo-badge" title={`Fictional data built by jobpilot demo build${meta.demo_as_of ? `, as of ${new Date(meta.demo_as_of).toLocaleString()}` : ""}. No real mail.`}>
            DEMO DATA
          </span>
        )}
        {meta && (
          <span className={`mode ${meta.allow_actions ? "mode-rw" : ""}`} title="Start with --allow-actions to enable writes">
            {meta.allow_actions ? "actions enabled" : "read-only"}
          </span>
        )}
        <select aria-label="theme" value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
          <option value="auto">auto</option>
          <option value="light">light</option>
          <option value="dark">dark</option>
        </select>
      </header>
      <main>
        <Route path={path} query={query} meta={meta} />
      </main>
      <footer className="muted small">Local only: 127.0.0.1, read from your JobPilot databases. Nothing here is sent anywhere.</footer>
    </>
  );
}
