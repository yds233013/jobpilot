"""find_roles with the web tools on ([recruiting] web_research, the default).

Used by :meth:`RecruitingAssistant._find_roles_filtered` (kept apart so that file only
gains a few lines):

- discovery also searches Workable / Recruitee / BambooHR / Rippling boards, company job
  pages (read with the read-only browser for JSON-LD ``JobPosting``) and LinkedIn job
  results, which are only leads (:mod:`leads`): verified on the company's own board, or
  listed as "LinkedIn only - couldn't verify";
- undated BambooHR / Rippling roles get their date from their public detail page;
- every role shown says where its date comes from (``posted_source``)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobpilot.recruiting import ats, leads
from jobpilot.recruiting.ats import Role


def _noop() -> None:
    return None


def reader_for(ctx):  # noqa: ANN001, ANN201 - (web.Reader | None, close)
    """The page reader: the context's (tests, practice), else JobPilot's own headless
    browser when it is installed and this is the owner's computer (not hosted)."""
    from jobpilot.recruiting.web import Reader

    if getattr(ctx, "web_reader", None) is not None:
        return ctx.web_reader, _noop
    if getattr(ctx.cfg, "hosted_mode", False):
        return None, _noop
    from jobpilot.apply.reader import BrowserSource, browser_available

    if not browser_available():
        return None, _noop
    r = Reader(BrowserSource())
    return r, r.close


_URL = re.compile(r"https://[^\s<>\"')\]]{4,500}")


def typed_urls(urls: list[str], user_text: str, limit: int = 3) -> list[str]:
    """Only links the user typed in their own message (a URL from a web page or a tool
    result could carry their data out in its query string)."""
    typed = set(_URL.findall(user_text or ""))
    out = []
    for u in urls:
        u = str(u or "").strip()
        if u in typed and u not in out:
            out.append(u)
    return out[:limit]


@dataclass
class WebExtras:
    ctx: object
    reader: object = None
    close: object = _noop
    verified: dict = field(default_factory=dict)  # role key -> leads.Lead
    unconfirmed: set = field(default_factory=set)  # matched on a board found by name only
    unverified: list = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    pages_read: list[str] = field(default_factory=list)
    leads_found: int = 0

    @classmethod
    def start(cls, ctx) -> WebExtras:  # noqa: ANN001
        return cls(ctx)

    def discover_kwargs(self) -> dict:
        if self.reader is None:
            self.reader, self.close = reader_for(self.ctx)
        return {"extra_sources": True, "reader": self.reader}

    def _close(self) -> None:
        close, self.close = self.close, _noop
        try:
            close()
        except Exception:  # noqa: BLE001 - closing the browser never breaks an answer
            pass

    def after_discovery(self, d, pool, found_by, f, words, now) -> list[Role]:  # noqa: ANN001
        """Verify LinkedIn leads; returns roles read from boards guessed for them (the
        caller adds them to the pool)."""
        from jobpilot.recruiting import roles

        self._close()
        ctx = self.ctx
        self.pages_read = list(d.pages_read)
        for r in d.roles:
            if r.ats == "jsonld" and r.key in found_by:
                found_by[r.key] = "web search (the company's own job page)"
        self.leads_found = len(d.leads)
        if not d.leads:
            return []
        trusted = {(c.ats, c.board.lower()) for c in ctx.rp.companies}
        v = leads.verify(d.leads, list(pool), fetch=ctx.fetch, sleep=ctx.sleep,
                         trusted=trusted)  # fmt: skip
        self.notes += v.notes
        self.verified = dict(v.by_role)
        self.unconfirmed = set(v.unconfirmed)
        self.unverified = list(v.unverified)
        new = [r for r in v.new_roles if r.key in v.by_role
               or f.role_family or words or roles.rank(r, ctx.rp, now).title_match]  # fmt: skip
        for r in new:
            found_by.setdefault(r.key, "web search (the company's board, from a LinkedIn lead)")
        return new

    def enrich_dates(self, pool: list[Role], f) -> list[Role]:  # noqa: ANN001
        from jobpilot.recruiting import filters

        need = [r for r in pool if r.ats in ats.DETAIL_ATS and not r.posted_at
                and (not f.role_family or filters.family_check(r, f.role_family)[0])]  # fmt: skip
        if not need:
            return pool
        got, notes = ats.enrich_dates(need, self.ctx.fetch)
        self.notes += notes
        by_key = {r.key: r for r in got}
        return [by_key.get(r.key, r) for r in pool]

    def decorate(self, out: dict, shown: list[Role]) -> None:
        self._close()
        for row, role in zip(out["roles"], shown, strict=True):
            row["posted_source"] = ats.date_source(role)
            if lead := self.verified.get(role.key):
                row["seen_on"] = leads.seen_on(lead, role, role.key not in self.unconfirmed)
                row["linkedin_url"] = lead.url
        if self.unverified:
            out["linkedin_only"] = [
                {"title": x.title, "company": x.company, "location": x.location or None,
                 "linkedin_url": x.url, "status": leads.LINKEDIN_ONLY, "posted": "unknown"}
                for x in self.unverified[:6]
            ]  # fmt: skip
        if self.pages_read:
            out["company_pages_read"] = self.pages_read[:4]
        if self.notes:
            out["date_notes"] = self.notes[:4]
        out["dates_note"] = (
            "posted_source says where each date comes from; \"unknown\" means the board "
            "gives none: say so, never estimate. LinkedIn results were never opened: a "
            "role is from LinkedIn only when seen_on says it was verified on the company's "
            "own board; linkedin_only lists the ones that couldn't be verified (no ref, no "
            "date). The linkedin_only ones are already shown to the user under your reply, "
            "in an \"Unverified leads (LinkedIn only)\" list: don't repeat them, don't say you "
            "left them out, and never call them new-grad friendly or give them a date."
        )


def unverified_text(out: dict) -> str:
    """The LinkedIn-only leads as their own short list under the reply (live finding
    2026-11-05: the model said it "left them out"). Title, company and the link only,
    labelled unverified: no posted date and no new-grad claim (nothing was read; the
    linkedin.com page is never fetched, the user opens it)."""
    rows = out.get("linkedin_only") or []
    if not rows:
        return ""
    lines = ["Unverified leads (LinkedIn only): I couldn't check these on the company's own "
             "job board, so I don't know when they were posted or whether they fit a new grad."]
    for x in rows:
        what = ", ".join(p for p in (str(x.get("title") or "").strip(),
                                     str(x.get("company") or "").strip()) if p)
        url = str(x.get("linkedin_url") or "")
        if what and leads.job_view_url(url):
            lines.append(f"• {what} (unverified): {url}")
    return "\n".join(lines) if len(lines) > 1 else ""
