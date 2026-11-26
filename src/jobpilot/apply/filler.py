"""Fill one application form in JobPilot's own headless Chromium, screenshot it, stop.

    with AutoFiller() as af:
        report = af.fill(url, applicant, out_dir)

The browser is Playwright's bundled Chromium in a fresh, empty context (no profile, no
cookies, no extensions, service workers blocked): never the user's Chrome, never a
logged-in session. The never-submit guard (:mod:`jobpilot.apply.guard`) is installed on
the context before the first page loads. This module only reads the page, types
(``fill``), selects options and attaches the resume; it never clicks or presses keys.

Every step that can fail is caught, recorded in ``report.errors`` and skipped: a field
that will not take text gets a JavaScript value set instead, then is reported unfilled;
an adapter that throws is retried with the generic label matcher; a page that never shows
the ATS's form is still read and screenshotted.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from jobpilot.apply import guard as guard_mod
from jobpilot.apply.adapters import BY_NAME, EMBED_SRC, GENERIC, Adapter, by_host
from jobpilot.apply.applicant import Applicant
from jobpilot.apply.fields import classify, norm, pick_option
from jobpilot.apply.report import FieldResult, FillReport, OpenQuestion
from jobpilot.errors import JobPilotError

log = logging.getLogger(__name__)

NAV_TIMEOUT_MS = 30_000
READY_TIMEOUT_MS = 15_000
FIELD_TIMEOUT_MS = 3_000
KEEP_SCREENSHOTS = 50  # per folder: older apply-*.png are deleted
# Hand-off passed its security review (rounds 1-4: isolated-world gestures, native
# visible hit-tested submit only, navigation lock). Switch off here to disable it again;
# fill(handoff=True) then refuses with HANDOFF_DISABLED.
HANDOFF_ENABLED = True
HANDOFF_DISABLED = ("hand-off mode is disabled until its security review passes; "
                    "use the screenshot + link")  # fmt: skip
INSTALL_HINT = ("Auto-fill needs Playwright and its Chromium: `uv sync --group apply` then "
                "`uv run playwright install chromium`.")  # fmt: skip


DRIVER_LOST = ("the connection to the browser was lost while filling (the page interfered "
               "with the automation); nothing was submitted. What was filled is listed; "
               "open the link yourself to apply.")
NAV_STOP = ("the page tried to navigate away by itself (blocked: nothing was sent); "
            "stopped filling. Open the link yourself to apply.")


class ApplyUnavailable(JobPilotError):
    """Playwright or its Chromium is not installed."""


# Reads every visible control (and file inputs, which ATSs hide behind a button), tags it
# with data-jp-idx, and finds its question text. Hidden / off-screen / aria-hidden
# controls (honeypots) are never returned, so they are never touched.
DESCRIBE_JS = r"""
() => {
  const SKIP = new Set(['hidden', 'submit', 'button', 'image', 'reset']);
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const txt = (n) => n ? clean(n.innerText || n.textContent) : '';
  const own = (container) => {
    const c = container.cloneNode(true);
    c.querySelectorAll('input, textarea, select, option, button, [role=listbox], script, style')
      .forEach((n) => n.remove());
    return clean(c.textContent);
  };
  const isControl = (c) => c.matches('textarea, select') ||
    (c.matches('input') && !SKIP.has((c.getAttribute('type') || 'text').toLowerCase()));
  const nearText = (el) => {
    let node = el;
    for (let depth = 0; depth < 5 && node.parentElement; depth++) {
      const parent = node.parentElement;
      const others = Array.from(parent.querySelectorAll('input, textarea, select'))
        .filter((c) => c !== el && isControl(c) && !(el.name && c.name === el.name));
      if (others.length) {
        for (let s = node.previousElementSibling; s; s = s.previousElementSibling) {
          if (s.querySelector('input, textarea, select')) break;
          const t = txt(s);
          if (t) return t;
        }
        return '';
      }
      const t = own(parent);
      if (t && t.length <= 400) return t;
      node = parent;
    }
    return '';
  };
  const out = [];
  let i = 0;
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const tag = el.tagName.toLowerCase();
    const type = (tag === 'input' ? (el.getAttribute('type') || 'text') : tag).toLowerCase();
    if (SKIP.has(type)) continue;
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    const shown = el.getClientRects().length > 0 && style.visibility !== 'hidden' &&
      style.display !== 'none' && !(rect.right < 0 || rect.bottom < 0) &&
      !(parseFloat(style.opacity) === 0 && type !== 'file') &&
      !el.closest('[aria-hidden="true"]') &&
      !(rect.width <= 1 && rect.height <= 1 && type !== 'file');
    if (!shown && type !== 'file') continue;
    if (type === 'file' && el.closest('[aria-hidden="true"]')) continue;
    let label = '', question = '';
    if (el.id) {
      const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (l) label = own(l);
    }
    if (!label && el.closest('label')) label = own(el.closest('label'));
    if (!label && el.getAttribute('aria-labelledby')) {
      label = clean(el.getAttribute('aria-labelledby').split(/\s+/)
        .map((id) => txt(document.getElementById(id))).join(' '));
    }
    if (!label && el.getAttribute('aria-label')) label = clean(el.getAttribute('aria-label'));
    const generic = /^(attach|upload|upload file|choose file|browse|select file)?$/i;
    if (type === 'file' && generic.test(label)) {
      // the visible question is on the upload widget, not on the hidden input's label
      const grp = el.closest('[role=group][aria-labelledby]');
      label = grp ? clean(grp.getAttribute('aria-labelledby').split(/\s+/)
        .map((id) => txt(document.getElementById(id))).join(' ')) : '';
    }
    if (type === 'radio' || type === 'checkbox') {
      const fs = el.closest('fieldset');
      const lg = fs && fs.querySelector('legend');
      question = lg ? txt(lg) : nearText(el.closest('label') || el);
    }
    if (!label) label = nearText(el);
    if (!label) label = clean(el.getAttribute('placeholder'));
    const raw = clean(label + ' ' + question);
    i += 1;
    el.setAttribute('data-jp-idx', String(i));
    let stable = '';
    if (el.id) stable = '#' + CSS.escape(el.id);
    else if (el.name) stable = tag + '[name="' + el.name.replace(/"/g, '\\"') + '"]';
    else stable = '[data-jp-idx="' + i + '"]';
    out.push({
      idx: i, tag, type, name: el.name || '', id: el.id || '', selector: stable,
      autocomplete: el.getAttribute('autocomplete') || '',
      placeholder: el.getAttribute('placeholder') || '',
      role: el.getAttribute('role') || '',
      combobox: el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete'),
      label: question ? clean(question + ' / ' + label) : label,
      required: !!(el.required || el.getAttribute('aria-required') === 'true' ||
                   /[*✱]|\brequired\b/i.test(raw)),
      disabled: !!el.disabled, readonly: !!el.readOnly,
      maxlength: el.maxLength > 0 ? el.maxLength : null,
      value: type === 'file' ? (el.files && el.files.length ? 'file' : '') :
             (type === 'radio' || type === 'checkbox') ? (el.checked ? 'on' : '') :
             (el.value || ''),
      options: tag === 'select'
        ? Array.from(el.options).map((o) => ({value: o.value, text: clean(o.text)})) : [],
      shown,
    });
  }
  return out;
}
"""

SET_VALUE_JS = r"""
(el, v) => {
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
                                          : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return el.value;
}
"""

READ_JS = r"""
(el) => el.type === 'file' ? Array.from(el.files || []).map((f) => f.name).join(',') : el.value
"""


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _matches(expected: str, got: str, key: str) -> bool:
    if key == "phone":  # input masks reformat: compare the digits
        return bool(_digits(got)) and (_digits(got).endswith(_digits(expected)[-10:]))
    return norm(got) == norm(expected)


class HandOff:
    """A filled page left open for the owner. Only waits; never drives the page."""

    def __init__(self, context, page, rguard=None) -> None:  # noqa: ANN001
        self.context, self.page, self.rguard = context, page, rguard

    def on_blocked_submit(self, callback) -> None:  # noqa: ANN001
        """``callback(url)`` when a submit of the handed-off page is refused (the form
        isn't supported in hand-off, e.g. Greenhouse classic)."""
        if self.rguard is not None:
            self.rguard.on_owner_refused = callback

    def wait_closed(self) -> None:
        """Block until the owner closes the tab or window (no timeout), then clean up."""
        try:
            self.page.wait_for_event("close", timeout=0)
        except Exception:  # noqa: BLE001 - the browser went away: same outcome
            pass
        try:
            self.context.close()
        except Exception:  # noqa: BLE001
            pass


class AutoFiller:
    """Owns one Playwright + headless Chromium; each :meth:`fill` gets a fresh context."""

    def __init__(self, *, prepare_context: Callable[[object], None] | None = None,
                 headless: bool = True) -> None:  # fmt: skip
        self.prepare_context = prepare_context  # tests: serve fixtures (runs before the guard)
        self.headless = headless
        self.handoff: HandOff | None = None
        self._pw = None
        self._browser = None
        self._rguard = None
        self._owner_channel = None

    def __enter__(self) -> AutoFiller:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def start(self) -> None:
        try:
            from playwright.sync_api import Error as PWError
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise ApplyUnavailable(INSTALL_HINT) from e
        self._pw = sync_playwright().start()
        try:
            # Playwright's own bundled Chromium only: no channel ("chrome"), no
            # executable_path, no user data dir. The user's browser is never involved.
            self._browser = self._pw.chromium.launch(headless=self.headless)
        except PWError as e:
            self._pw.stop()
            self._pw = None
            raise ApplyUnavailable(f"{INSTALL_HINT} ({str(e).splitlines()[0]})") from e

    def abort(self) -> None:
        """From ANOTHER thread (a watchdog): close the browser on Playwright's own event
        loop, so a fill stuck on this filler's thread fails fast and Chromium exits. The
        sync API is bound to its thread, so this schedules the close there."""
        import asyncio

        browser = self._browser
        loop = getattr(browser, "_loop", None)
        impl = getattr(browser, "_impl_obj", None)
        if loop is None or impl is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(impl.close(), loop)
        except Exception:  # noqa: BLE001 - best effort; the thread is a daemon anyway
            log.warning("could not abort the auto-fill browser", exc_info=True)

    def close(self) -> None:
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:  # noqa: BLE001
                log.debug("closing the browser failed", exc_info=True)
            self._browser = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:  # noqa: BLE001 - the driver may already be gone
                log.debug("stopping Playwright failed", exc_info=True)
            self._pw = None

    # -- one form --------------------------------------------------------------------------

    def fill(self, url: str, applicant: Applicant, out_dir: Path, *, ats: str | None = None,
             after_fill: Callable[[object, FillReport], None] | None = None,
             handoff: bool = False, only_keys: frozenset[str] | None = None,
             allowed_hosts: frozenset[str] | None = None,
             read_posts: guard_mod.ReadPosts | None = None,
             timezone_id: str | None = None,
             ready_timeout_ms: int | None = None) -> FillReport:
        """``ats`` forces an adapter ("generic" = label matching only). ``after_fill(page,
        report)`` runs before the context closes (the eval reads the page there).

        ``handoff=True``: after the screenshot the page is handed to the owner (see
        :mod:`jobpilot.apply.guard`) and left open; ``self.handoff`` holds it, and
        :meth:`HandOff.wait_closed` waits for the owner to close the window. No automation
        call touches the page after the hand-off.

        Narrower runs (booking through a scheduling link): ``only_keys`` fills only those
        field keys (every other field is left for the owner); ``allowed_hosts``: a
        top-level document on any other host (a redirect off the provider) is refused and
        nothing is filled; ``read_posts``: read-only POSTs the page may make (its GraphQL
        queries, see :class:`~jobpilot.apply.guard.ReadPosts`); ``ready_timeout_ms``: how
        long to wait for a form (a calendar page has none until the owner picks a time)."""
        if handoff and not HANDOFF_ENABLED:
            raise ApplyUnavailable(HANDOFF_DISABLED)
        if self._browser is None:
            self.start()
        self.handoff = None
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        context = self._browser.new_context(
            accept_downloads=False, service_workers="block",
            viewport={"width": 1280, "height": 900},
            **({"timezone_id": timezone_id} if timezone_id else {}),
        )  # fmt: skip
        if self.prepare_context is not None:
            self.prepare_context(context)
        host_guard = None
        if allowed_hosts is not None:  # before the guard: the guard runs first, then this
            host_guard = HostGuard(allowed_hosts)
            context.route("**/*", host_guard)
        rguard = guard_mod.install(context, read_posts)  # registered last: runs first
        report = FillReport(url=url)
        completed: list[str] = []
        try:
            page = context.new_page()
            page.set_default_timeout(FIELD_TIMEOUT_MS)
            def finished(r) -> None:  # noqa: ANN001 - a non-GET that really left the browser
                if r.method.upper() not in guard_mod.ALLOWED_METHODS and \
                        not rguard.answered_here(r) and not rguard.read_allowed(r):  # fmt: skip
                    completed.append(f"{r.method} {r.url}")

            page.on("requestfinished", finished)
            adapter = BY_NAME.get(ats or "") or by_host(url)
            target = adapter.application_url(url) if adapter else url
            self._rguard = rguard
            rguard.page_frame = page.main_frame
            self._owner_channel = None
            if handoff:  # before the first navigation: the isolated world must be there
                self._owner_channel = guard_mod.OwnerChannel(context, page, rguard)
            self._goto(page, target, report)
            rguard.lock_navigation = True  # from now on no frame navigates except our goto
            if host_guard is not None and (host_guard.refused or _host(page.url)
                                           not in host_guard.hosts):  # fmt: skip
                report.errors.append(OFF_HOST + (f" ({host_guard.refused[0]})"
                                                 if host_guard.refused else ""))  # fmt: skip
                report.url = target
                return report  # finally: closes the context; nothing filled, no hand-off
            self._ready_ms = ready_timeout_ms or READY_TIMEOUT_MS
            adapter = self._settle(page, adapter, report, forced=ats in BY_NAME)
            report.ats = adapter.name
            report.url = page.url or target
            try:
                report.title = page.title()[:200]
            except Exception:  # noqa: BLE001
                pass
            self._only_keys = only_keys
            try:
                self._fill_form(page, adapter, applicant, report)
                report.adapter = adapter.name
            except Exception as e:  # noqa: BLE001 - recover with the generic matcher
                if adapter is GENERIC:
                    report.errors.append(f"reading the form failed: {_short(e)}")
                else:
                    report.errors.append(f"{adapter.name} adapter failed ({_short(e)}); "
                                         "retried with generic label matching")  # fmt: skip
                    report.filled.clear(), report.unfilled.clear()
                    report.open_questions.clear()
                    try:
                        self._fill_form(page, GENERIC, applicant, report)
                        report.adapter = GENERIC.name
                    except Exception as e2:  # noqa: BLE001
                        report.errors.append(f"generic matching failed too: {_short(e2)}")
            if rguard.page_navigation_blocked and NAV_STOP not in report.errors:
                report.errors.append(NAV_STOP)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            shot = out_dir / f"apply-{report.ats}-{stamp}.png"
            try:
                page.screenshot(path=str(shot), full_page=True, timeout=20_000)
                report.screenshot_path = str(shot)
                prune_screenshots(out_dir)
            except Exception as e:  # noqa: BLE001
                report.errors.append(f"screenshot failed: {_short(e)}")
            try:
                report.blocked += list(page.evaluate(guard_mod.READ_BLOCKED_JS))
            except Exception:  # noqa: BLE001
                pass
            if after_fill is not None:
                after_fill(page, report)
            if handoff:
                self._hand_off(page, rguard, report)
        finally:
            report.blocked += list(rguard.blocked)
            report.navigations_allowed = list(rguard.allowed_navigations)
            report.reads_allowed = list(rguard.allowed_reads)
            report.submitted = bool(completed)  # a non-GET that got through: must never be
            if completed:
                report.errors.append(f"a non-GET request completed: {completed[:3]}")
            if not self._connected() or _driver_gone(report.errors):
                # e.g. the page called Playwright's internal binding and killed the driver
                report.errors.append(DRIVER_LOST)
                report.handed_off = False
                self._browser = None  # nothing left to close; close() stops the driver
            elif report.handed_off:
                self.handoff = HandOff(context, page, rguard)
            else:
                try:
                    context.close()
                except Exception:  # noqa: BLE001
                    log.debug("closing the context failed", exc_info=True)
        return report

    def _connected(self) -> bool:
        try:
            return self._browser is not None and self._browser.is_connected()
        except Exception:  # noqa: BLE001
            return False

    def _hand_off(self, page, rguard: guard_mod.RouteGuard, report: FillReport) -> None:  # noqa: ANN001
        """The LAST automation calls on this page: collect what the guard blocked, then
        switch owner mode on. It only matters together with an owner gesture reported
        from the isolated world (guard.OwnerChannel); the agent sends no input."""
        if self._owner_channel is None:
            report.errors.append("hand-off failed: the owner channel was not set up")
            return
        try:
            report.blocked += list(page.evaluate(guard_mod.READ_BLOCKED_JS))
            rguard.main_frame = page.main_frame
            rguard.owner_mode = True
            if page.evaluate(guard_mod.HANDOFF_JS) is not True:
                rguard.end_owner_mode("the page refused the hand-off")
                report.errors.append("the page refused the hand-off; close it and apply yourself")
                return
        except Exception as e:  # noqa: BLE001
            rguard.end_owner_mode("hand-off failed")
            report.errors.append(f"hand-off failed: {_short(e)}")
            return
        # a NEW document in the main frame (the owner's submit, a reload, a redirect) ends
        # owner mode via OwnerChannel; pushState / hash changes do not
        report.handed_off = True

    def _goto(self, page, url: str, report: FillReport) -> None:  # noqa: ANN001
        """Our own navigation: the only one allowed once the lock is on."""
        rguard = getattr(self, "_rguard", None)
        relock = bool(rguard and rguard.lock_navigation)
        if relock:
            rguard.lock_navigation = False
        try:
            self._goto_unlocked(page, url, report)
        finally:
            if relock:
                rguard.lock_navigation = True

    def _goto_unlocked(self, page, url: str, report: FillReport) -> None:  # noqa: ANN001
        for attempt in (1, 2):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                return
            except Exception as e:  # noqa: BLE001
                report.errors.append(f"loading the page failed (try {attempt}): {_short(e)}")
        raise_after = page.url in ("", "about:blank")
        if raise_after:
            report.errors.append("the page never loaded; nothing was filled")

    def _settle(self, page, adapter: Adapter | None, report: FillReport,  # noqa: ANN001
                forced: bool = False) -> Adapter:  # fmt: skip
        """Follow an embedded ATS iframe, pick the adapter, wait for its form."""
        if adapter is None or adapter is GENERIC:
            try:
                src = page.evaluate("() => Array.from(document.querySelectorAll('iframe'))"
                                    ".map((f) => f.src).filter(Boolean)")  # fmt: skip
            except Exception:  # noqa: BLE001
                src = []
            embed = next((s for s in src if EMBED_SRC.search(s)), None)
            if embed:
                report.errors.append(f"the form is embedded from {embed[:120]}; opened it directly")
                self._goto(page, embed, report)
                adapter = GENERIC if forced else by_host(embed)
        if adapter is None:
            adapter = self._detect(page)
        ready_ms = getattr(self, "_ready_ms", READY_TIMEOUT_MS)
        try:
            page.wait_for_selector(adapter.ready, state="attached", timeout=ready_ms)
        except Exception:  # noqa: BLE001
            report.errors.append(f"the {adapter.name} form did not appear in "
                                 f"{ready_ms // 1000}s; read what was there")
        try:
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:  # noqa: BLE001 - analytics never go idle; fine
            pass
        if adapter is GENERIC and not forced:
            adapter = self._detect(page)
        return adapter

    def _detect(self, page) -> Adapter:  # noqa: ANN001
        best, hits_best = GENERIC, 0
        for name in ("greenhouse", "lever", "ashby"):
            a = BY_NAME[name]
            hits = 0
            for sel in a.markers:
                try:
                    hits += 1 if page.locator(sel).count() else 0
                except Exception:  # noqa: BLE001
                    continue
            if hits > hits_best:
                best, hits_best = a, hits
        return best

    def _fill_form(self, page, adapter: Adapter, applicant: Applicant,  # noqa: ANN001
                   report: FillReport) -> None:  # fmt: skip
        descs = page.evaluate(DESCRIBE_JS)
        rguard = self._rguard
        for d in descs:
            if rguard is not None and rguard.page_navigation_blocked:
                # Chromium never finishes a cancelled navigation for Playwright, so every
                # further action would just time out: stop here and say why
                report.errors.append(NAV_STOP)
                break
            c = classify(d, adapter.names)
            control = d["type"] if d["tag"] == "input" else d["tag"]
            label = d.get("label") or d.get("placeholder") or d.get("name") or ""
            if c.action == "open":
                report.open_questions.append(OpenQuestion(
                    label=label, selector=d["selector"], required=bool(d["required"]),
                    control="textarea" if d["tag"] == "textarea" else "text",
                    max_length=d.get("maxlength"), kind=c.key or "question"))  # fmt: skip
                continue
            base = dict(key=c.key, label=label, selector=d["selector"],
                        required=bool(d["required"]), control=control)  # fmt: skip
            if c.action == "leave":
                report.unfilled.append(FieldResult(**base, reason=c.reason))
                continue
            only = getattr(self, "_only_keys", None)
            if only is not None and c.key not in only:
                report.unfilled.append(FieldResult(**base, reason="left for you (only your "
                                                   "name and email are filled here)"))  # fmt: skip
                continue
            value = applicant.value_for(c.key)
            if not value:
                report.unfilled.append(FieldResult(**base, reason=f"no {c.key} in your apply "
                                                   "profile (apply.toml)"))  # fmt: skip
                continue
            if d.get("value") and d["tag"] != "select":
                report.unfilled.append(FieldResult(**base, reason="already had a value; "
                                                   "left as is"))  # fmt: skip
                continue
            try:
                shown, note = self._fill_one(page, d, c.key, value)
            except Exception as e:  # noqa: BLE001 - continue with the next field
                report.errors.append(f"{label[:60] or c.key}: {_short(e)}")
                report.unfilled.append(FieldResult(**base, reason=f"could not fill: {_short(e)}"))
                continue
            if shown is None:
                report.unfilled.append(FieldResult(**base, reason=note))
            else:
                report.filled.append(FieldResult(**base, value=shown, reason=note))

    def _fill_one(self, page, d: dict, key: str, value: str) -> tuple[str | None, str]:  # noqa: ANN001
        """(what the field now shows, note); (None, reason) when it could not be filled."""
        loc = page.locator(f'[data-jp-idx="{d["idx"]}"]')
        if d["type"] == "file":
            path = Path(value).expanduser()
            if not path.is_file():
                return None, f"resume not found at {path}"
            loc.set_input_files(str(path), timeout=FIELD_TIMEOUT_MS)
            got = loc.evaluate(READ_JS)
            return (path.name, "") if path.name in (got or "") else (None, "upload did not stick")
        if d["tag"] == "select":
            opt = pick_option(d.get("options") or [], value)
            if opt is None:
                return None, f"no option matches {value!r}"
            loc.select_option(value=opt, timeout=FIELD_TIMEOUT_MS)
            text = next((o["text"] for o in d["options"] if o["value"] == opt), opt)
            return (text, "") if loc.evaluate(READ_JS) == opt else (None, "selection did not stick")
        if d["maxlength"] and len(value) > int(d["maxlength"]):
            return None, f"too long for this field ({d['maxlength']} characters)"
        note = "pick the matching suggestion when you finish" if d.get("combobox") else ""
        try:
            loc.fill(value, timeout=FIELD_TIMEOUT_MS)
        except Exception as e:  # noqa: BLE001 - covered / custom widget: set it directly
            log.debug("fill failed, setting the value directly: %s", e)
            loc.evaluate(SET_VALUE_JS, value)
            note = (note + "; " if note else "") + "set directly (the field resisted typing)"
        got = loc.evaluate(READ_JS)
        if _matches(value, got, key):
            return got, note
        return None, f"the page changed it to {got!r}"


OFF_HOST = ("the page went to a site that is not the booking provider's; closed it "
            "without filling anything")


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    return (urlsplit(url or "").hostname or "").lower()


class HostGuard:
    """Route: a top-level document request (the main frame's navigation) on a host outside
    ``hosts`` is aborted and recorded. Subresources and iframes are the never-submit
    guard's business.

    Redirects: Playwright routes do NOT see the hops of a server-side redirect (the
    browser follows a real 302 by itself), so this alone does not stop one. What does:
    right after our ``goto``, :meth:`AutoFiller.fill` checks the host of the page that
    actually loaded and, when it is off the list, records it and stops before anything is
    typed or handed over (the off-host page was only fetched by GET). A redirect answered
    by another route (``route.fulfill(status=302)``, as in the tests) does come back
    through here and is aborted."""

    def __init__(self, hosts: frozenset[str]) -> None:
        self.hosts = frozenset(h.lower() for h in hosts)
        self.refused: list[str] = []

    def __call__(self, route, request) -> None:  # noqa: ANN001
        try:
            top = request.is_navigation_request() and request.frame.parent_frame is None
        except Exception:  # noqa: BLE001 - unknown: treat as top-level
            top = True
        if top and _host(request.url) not in self.hosts:
            self.refused.append(_host(request.url) or request.url[:80])
            route.abort("blockedbyclient")
            return
        route.fallback()


def prune_screenshots(folder: Path, keep: int = KEEP_SCREENSHOTS) -> int:
    """Keep the newest ``keep`` auto-fill screenshots (only files we name apply-*.png)."""
    shots = sorted((p for p in Path(folder).glob("apply-*.png") if p.is_file()),
                   key=lambda p: p.stat().st_mtime, reverse=True)  # fmt: skip
    for old in shots[keep:]:
        old.unlink(missing_ok=True)
    return max(0, len(shots) - keep)


# Playwright's own wording when its driver died (not a site's net::ERR_CONNECTION_CLOSED)
_GONE = ("playwright connection closed", "closed while reading from the driver")


def _driver_gone(errors: list[str]) -> bool:
    """Playwright's connection died (is_connected() can still say True for a while)."""
    return any(g in e.lower() for e in errors for g in _GONE)


def _short(e: BaseException) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0][:160]


def fill_application(url: str, applicant: Applicant, out_dir: Path, *,
                     ats: str | None = None) -> FillReport:  # fmt: skip
    """One-shot convenience: start a browser, fill, close."""
    with AutoFiller() as af:
        return af.fill(url, applicant, out_dir, ats=ats)
