import type { MouseEvent, ReactNode } from "react";
import { navigate } from "../lib/router";

export function Link({ to, children, className, title }: { to: string; children: ReactNode; className?: string; title?: string }) {
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate(to);
  };
  return (
    <a href={to} onClick={onClick} className={className} title={title}>
      {children}
    </a>
  );
}

/** Links we built ourselves (Gmail); never links taken from email content. */
export function GmailLink({ href, children = "open in Gmail" }: { href: string | null; children?: ReactNode }) {
  if (!href || !href.startsWith("https://mail.google.com/")) return null;
  return (
    <a className="gmail" href={href} target="_blank" rel="noreferrer noopener">
      {children} ↗
    </a>
  );
}

export function Loading() {
  return <p className="muted">Loading…</p>;
}

export function ErrorBox({ error }: { error: string }) {
  return (
    <div className="error" role="alert">
      {error}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Pill({ tone = "neutral", children }: { tone?: string; children: ReactNode }) {
  return <span className={`pill pill-${tone}`}>{children}</span>;
}

export function Card({ title, children, extra }: { title?: ReactNode; children: ReactNode; extra?: ReactNode }) {
  return (
    <section className="card">
      {title !== undefined && (
        <header className="card-head">
          <h2>{title}</h2>
          {extra}
        </header>
      )}
      {children}
    </section>
  );
}

export function Evidence({ quotes, failures = [] }: { quotes: string[]; failures?: string[] }) {
  if (!quotes.length && !failures.length) return null;
  return (
    <ul className="evidence">
      {quotes.map((q, i) => (
        <li key={`q${i}`} className={failures.includes(q) ? "bad" : ""}>
          “{q}”
        </li>
      ))}
      {failures
        .filter((f) => !quotes.includes(f))
        .map((f, i) => (
          <li key={`f${i}`} className="bad">
            “{f}” <span className="muted">(not found in the email)</span>
          </li>
        ))}
    </ul>
  );
}
