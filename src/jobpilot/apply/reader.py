"""Read public pages in JobPilot's own headless Chromium, READ-ONLY (``web_research``).

The browser never touches the network itself:

* it is launched with ``--host-resolver-rules=MAP * ~NOTFOUND`` (:data:`READER_ARGS`):
  Chromium can resolve no name at all; and with
  ``--force-webrtc-ip-handling-policy=disable_non_proxied_udp``, while an init script in
  every frame removes ``RTCPeerConnection`` / ``webkitRTCPeerConnection`` /
  ``RTCDataChannel`` (:data:`NO_WEBRTC_JS`): WebRTC's UDP (STUN / ICE) never goes past a
  route, so it is switched off twice;
* every fetch has a wall-clock deadline (``send_guard.PAGE_DEADLINE_S``) and one page all
  its requests together (:data:`PAGE_TOTAL_S`, :data:`MAX_REQUESTS`); a fetch that
  fails in any way is aborted, never half-answered;
* every request it makes is answered by a Playwright route with
  :func:`jobpilot.send_guard.page_get`: the name is resolved by JobPilot, EVERY address
  must be public (no loopback, private, link-local, metadata, v4-mapped or reserved),
  https on 443 only, LinkedIn / licdn never, and the connection goes to the very address
  that was checked (DNS pinned: rebinding can't move it). Redirects are never followed
  there: a 3xx goes back to Chromium, whose next request is checked from scratch;
* the main document's redirect chain is walked HERE first, each hop checked by the
  reader's rules (URL + robots.txt) before the browser is pointed at the final URL;
* the never-submit guard (:mod:`jobpilot.apply.guard`) is installed too: only GET /
  HEAD / OPTIONS, forms can't submit, no navigation after the load; images, media and
  fonts are not fetched; at most :data:`MAX_REQUESTS` requests per page;
* a fresh, empty context per page (no profile, no cookies, no logins, downloads off,
  service workers blocked), and the visible text is read with the visually hidden parts
  dropped (display / visibility / opacity 0 / off-screen / 1px / transparent / clipped /
  aria-hidden), see :data:`VISIBLE_TEXT_JS`.

This module never clicks, types, fills, presses or scrolls (``tests/test_apply_guard``
scans the package)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import urljoin

from jobpilot.apply import guard as guard_mod
from jobpilot.errors import SendBlockedError
from jobpilot.recruiting.web import ReadRefused

log = logging.getLogger(__name__)

NAV_TIMEOUT_MS = 15_000
SETTLE_MS = 2_500  # wait this long at most for a JavaScript-rendered page to settle
MAX_REDIRECTS = 5
MAX_REQUESTS = 80  # per page, the document included
_SKIP_TYPES = frozenset({"image", "media", "font"})
# the ONLY launch arguments: Chromium resolves nothing (every byte comes through
# page_get), and WebRTC may not use UDP outside a proxy (there is none: no UDP at all)
READER_ARGS = ("--host-resolver-rules=MAP * ~NOTFOUND",
               "--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
PAGE_TOTAL_S = 45.0  # one page, every request it makes: after this, nothing more is fetched
# Runs in every frame before the page's scripts: no WebRTC (a peer connection's ICE/STUN
# traffic is UDP, which no route sees)
NO_WEBRTC_JS = r"""
(() => {
  const gone = function () { throw new TypeError('WebRTC is disabled in this reader'); };
  for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel',
                      'RTCIceCandidate', 'RTCSessionDescription', 'RTCRtpSender',
                      'RTCRtpReceiver', 'RTCRtpTransceiver']) {
    try {
      Object.defineProperty(window, name, {value: gone, writable: false, configurable: false});
    } catch (e) {}
  }
  try {
    if (navigator.mediaDevices) {
      Object.defineProperty(navigator, 'mediaDevices', {value: undefined, writable: false,
                                                       configurable: false});
    }
  } catch (e) {}
})();
"""
UA_HEADER = {"User-Agent": "Mozilla/5.0 (compatible; JobPilot/1.0; personal job search)",
             "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"}  # fmt: skip
_KEEP_HEADERS = ("content-type", "location", "cache-control", "expires", "last-modified",
                 "content-language")  # fmt: skip

# The text a person sees: text nodes whose element (and every ancestor) is rendered,
# opaque, on-screen, readable and not aria-hidden.
VISIBLE_TEXT_JS = r"""
() => {
  const memo = new Map();
  const W = Math.max(innerWidth, 1), H = Math.max(document.documentElement.scrollHeight,
                                                  innerHeight, 1);
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'HEAD', 'svg', 'SVG']);
  const rgb = (c) => {
    const m = /rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[,\s/]+([\d.]+))?/.exec(c || '');
    return m ? [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]] : null;
  };
  const backgroundOf = (el) => {  // the first opaque background up the tree (default white)
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const b = rgb(getComputedStyle(n).backgroundColor);
      if (b && b[3] > 0.5) return b;
    }
    return [255, 255, 255, 1];
  };
  const sameAsBackground = (el, cs) => {  // white-on-white and its cousins
    const f = rgb(cs.color);
    if (!f) return false;
    const b = backgroundOf(el);
    return Math.abs(f[0] - b[0]) + Math.abs(f[1] - b[1]) + Math.abs(f[2] - b[2]) < 30;
  };
  const hidden = (el) => {
    if (!el || el.nodeType !== 1) return false;
    if (memo.has(el)) return memo.get(el);
    let h = false;
    if (SKIP.has(el.tagName) || el.hidden || el.getAttribute('aria-hidden') === 'true') {
      h = true;
    } else {
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse'
          || parseFloat(cs.opacity) === 0) h = true;
      else if (cs.clipPath && cs.clipPath !== 'none'
               && /inset\(\s*(4\d|50)|circle\(\s*0|polygon\(\s*0/.test(cs.clipPath)) h = true;
      else if (cs.clip && /^rect\(\s*0(px)?[ ,]+0(px)?[ ,]+0/.test(cs.clip)) h = true;
      else if (parseFloat(cs.fontSize) < 4) h = true;
      else if (/matrix(3d)?\(\s*0(\.0+)?,/.test(cs.transform)
               || /scale\(\s*0[,)\s]/.test(cs.transform)) h = true;  // scale(0)
      else if (parseFloat(cs.textIndent) < -500) h = true;
      else if (/opacity\(\s*0(\.0+)?%?\s*\)/.test(cs.filter)) h = true;
      else if (el.tagName !== 'DETAILS' && el.closest('details:not([open])')
               && !el.closest('summary')) h = true;  // a closed <details> shows its summary
      else if (sameAsBackground(el, cs)) h = true;
      else if (cs.color === 'transparent' || /rgba\([^)]*,\s*0(\.0+)?\)$/.test(cs.color)) h = true;
      else if ((r.width <= 1 || r.height <= 1) && cs.overflow !== 'visible') h = true;
      else if (cs.display !== 'contents' && (r.right <= 0 || r.bottom <= 0
               || r.left >= W + 2000 || r.top >= H + 2000)) h = true;
      if (!h) h = hidden(el.parentElement);
    }
    memo.set(el, h);
    return h;
  };
  const out = [];
  const tw = document.createTreeWalker(document.body || document.documentElement, 4);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    const t = n.nodeValue;
    if (!t || !t.trim() || hidden(n.parentElement)) continue;
    const d = getComputedStyle(n.parentElement).display;
    out.push(t.trim() + (d.startsWith('inline') ? ' ' : '\n'));
  }
  return out.join('');
}
"""


class BrowserSource:
    """A :data:`jobpilot.recruiting.web.Source` on a headless Chromium that can reach
    nothing by itself (started lazily, closed by :meth:`close`).

    ``allow(url) -> (ok, why)`` is set by the :class:`~jobpilot.recruiting.web.Reader`
    (URL rules + robots.txt) and checks every hop of the main document's redirect chain.
    Tests: ``prepare_context`` runs before the routes; ``resolve`` replaces DNS;
    ``test_origins`` = {(ip, port)} of a local fixture server reachable over plain http."""

    def __init__(self, *, prepare_context: Callable[[object], None] | None = None,
                 resolve: Callable[[str], list[str]] | None = None,
                 test_origins: frozenset = frozenset()) -> None:  # fmt: skip
        from jobpilot.send_guard import PinnedPolicy

        self.prepare_context = prepare_context
        self.policy = PinnedPolicy(resolve=resolve, test_origins=test_origins)
        self.allow: Callable[[str], tuple[bool, str]] | None = None
        self.blocked: list[str] = []  # every request refused, by the route or the guard
        self.fetched: list[str] = []  # every URL page_get really fetched
        self._pw = None
        self._browser = None

    # -- the network: page_get only ---------------------------------------------------------

    def fetch(self, url: str) -> tuple[int, dict, bytes]:
        from jobpilot.send_guard import page_get

        try:
            out = page_get(url, self.policy, headers=UA_HEADER)
        except SendBlockedError as e:
            self.blocked.append(f"BLOCKED {url[:200]}: {e}")
            raise ReadRefused(str(e)) from e
        except OSError as e:
            raise ReadRefused(f"the page didn't load ({type(e).__name__})") from e
        self.fetched.append(url)
        return out

    def _chain(self, url: str) -> tuple[str, tuple[int, dict, bytes]]:
        """The final URL and its response, every hop checked before it is fetched."""
        hop = url
        for _ in range(MAX_REDIRECTS + 1):
            if self.allow is not None:
                ok, why = self.allow(hop)
                if not ok:
                    raise ReadRefused(why)
            status, headers, body = self.fetch(hop)
            loc = headers.get("location")
            if 300 <= status < 400 and loc:
                hop = urljoin(hop, loc.strip())
                continue
            return hop, (status, headers, body)
        raise ReadRefused(f"more than {MAX_REDIRECTS} redirects")

    def get_text(self, url: str) -> tuple[int, str]:
        """robots.txt and the like: the redirect chain walked and checked hop by hop
        (no robots.txt check on robots.txt itself), no browser."""
        hop = url
        for _ in range(MAX_REDIRECTS + 1):
            status, headers, body = self.fetch(hop)
            loc = headers.get("location")
            if 300 <= status < 400 and loc:
                hop = urljoin(hop, loc.strip())
                continue
            return status, body.decode("utf-8", "replace")
        return 599, ""

    # -- the browser -------------------------------------------------------------------------

    def _start(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise ReadRefused("the browser isn't installed (uv sync --group apply)") from e
        self._pw = sync_playwright().start()
        try:
            # Playwright's own Chromium only (never a channel, an executable path or a user
            # data dir); READER_ARGS are the only arguments: no DNS of its own, no UDP
            self._browser = self._pw.chromium.launch(headless=True, args=list(READER_ARGS))
        except Exception as e:  # noqa: BLE001
            self._pw.stop()
            self._pw = None
            raise ReadRefused("the browser couldn't start (uv run playwright install "
                              "chromium)") from e  # fmt: skip

    def _router(self, first_url: str, first: tuple[int, dict, bytes]):
        import time

        state = {"n": 0, "first": True, "end": time.monotonic() + PAGE_TOTAL_S}

        def route(route, request) -> None:  # noqa: ANN001 - Playwright objects
            try:
                rtype = request.resource_type
            except Exception:  # noqa: BLE001
                rtype = ""
            url = request.url
            if rtype in _SKIP_TYPES:
                route.abort("blockedbyclient")
                return
            state["n"] += 1
            if state["n"] > MAX_REQUESTS or time.monotonic() > state["end"]:
                self.blocked.append(f"LIMIT {url[:200]}")
                route.abort("blockedbyclient")
                return
            try:
                if state["first"] and url == first_url:
                    state["first"] = False
                    status, headers, body = first
                else:
                    status, headers, body = self.fetch(url)
                out = {k: v for k, v in headers.items() if k in _KEEP_HEADERS}
                if "location" in out:
                    out["location"] = urljoin(url, out["location"].strip())
                route.fulfill(status=status, headers=out, body=body)
            except Exception as e:  # noqa: BLE001 - ReadRefused, HTTPException, a bad header
                if not isinstance(e, ReadRefused):
                    self.blocked.append(f"ERROR {url[:200]}: {type(e).__name__}")
                try:
                    route.abort("blockedbyclient")
                except Exception:  # noqa: BLE001 - already answered / page closed
                    pass

        return route

    def __call__(self, url: str) -> tuple[int, str, str, str | None]:
        final, first = self._chain(url)
        if self._browser is None:
            self._start()
        context = self._browser.new_context(
            accept_downloads=False, service_workers="block", java_script_enabled=True,
            viewport={"width": 1280, "height": 900},
        )  # fmt: skip
        try:
            if self.prepare_context is not None:
                self.prepare_context(context)
            context.add_init_script(script=NO_WEBRTC_JS)  # every frame, before page scripts
            context.route("**/*", self._router(final, first))
            rguard = guard_mod.install(context)  # registered last: runs first
            page = context.new_page()
            resp = page.goto(final, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            rguard.lock_navigation = True  # nothing navigates any more
            try:
                page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
            except Exception:  # noqa: BLE001 - a page that keeps polling is read as is
                pass
            body = page.content()
            try:
                visible = page.evaluate(VISIBLE_TEXT_JS)
            except Exception:  # noqa: BLE001
                visible = None
            self.blocked += rguard.blocked
            return (resp.status if resp is not None else first[0]), final, body, visible
        finally:
            try:
                context.close()
            except Exception:  # noqa: BLE001
                log.debug("closing the reader context failed", exc_info=True)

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
            except Exception:  # noqa: BLE001
                log.debug("stopping Playwright failed", exc_info=True)
            self._pw = None


def browser_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True
