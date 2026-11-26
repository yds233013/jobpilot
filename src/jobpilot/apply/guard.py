"""The never-submit guard. Installed on the browser context BEFORE any page loads.

Two layers, so that neither has to be perfect:

1. **In the page** (``GUARD_JS``, an init script that runs in every frame before the
   page's own scripts): ``HTMLFormElement.prototype.submit`` / ``requestSubmit`` become
   non-writable wrappers; capture-phase listeners on ``window`` AND on every shadow root
   (``attachShadow`` is wrapped, so closed roots are covered too) cancel ``submit``
   events, click-like events on submit-type controls (``<button type=submit>``, a
   typeless button in a form, ``<input type=submit|image>``, a button / link whose text
   says submit, apply, send, next, ...) and Enter in a form field; ``fetch`` / XHR /
   ``sendBeacon`` with a non-GET method are refused without a recent trusted gesture.
   Every built-in the wrappers call is captured at startup and called through the
   captured ``Reflect.apply``, so a page that replaces ``Function.prototype.apply``
   (or Array / Object / Promise methods) later cannot grab the pristine functions.
   This layer is defence in depth: it holds no secret and decides nothing on its own
   that the network layer would let through.
2. **Outside the page** (``RouteGuard``, a Playwright route the page cannot see):
   * every request that is not GET / HEAD / OPTIONS is aborted, and every ``<a ping>``
     (resource type "ping") always;
   * once the page has loaded (``lock_navigation``), every navigation of any frame (a
     form submission by GET or POST, ``location.href = ...``, a reload, a popup, an iframe
     loading or being pointed somewhere new) is refused with a 204 (so the filled document
     stays and nothing reaches the server);
   * WebSockets are recorded and never connected to a server;
   * opt-in per context (``install(context, read_posts)``, used only by the scheduling
     booking window): a non-navigation POST that :class:`ReadPosts` approves from the
     request itself (Ashby's booking page loads the meeting with GraphQL QUERIES over
     POST; a mutation is never approved). The in-page layer then passes POSTs to those
     URL prefixes on to this check instead of refusing them itself.

The in-page ``fetch`` / XHR / ``sendBeacon`` wrappers are writable (not configurable):
error trackers and analytics wrap them by assignment, and a frozen ``open`` crashed
Calendly's booking page. A page's own wrapper can only call ours.

Our own code never clicks: ``tests/test_apply_guard.py`` scans this package for
``click`` / ``press`` / ``tap`` / ``check`` / ``dispatch_event`` / keyboard / mouse use.

**Hand-off** (``fill(handoff=True)``; DISABLED in the product until its security review
passes, see ``filler.HANDOFF_ENABLED``). The owner's gestures are seen by
``ISOLATED_JS``, which runs in a separate JavaScript world (CDP
``Page.addScriptToEvaluateOnNewDocument`` with ``worldName``) and reports them through a
CDP binding that exists ONLY in that world (``Runtime.addBinding`` with
``executionContextName``). The page's own scripts share the DOM but not that world: they
cannot see or call the binding, and there is no secret anywhere for them to steal.
:class:`OwnerChannel` accepts a report only from that world in the handed-off page's main
frame. Only a trusted click / tap on a submit control, or Enter in a form field, counts
as the owner's gesture: a NATIVE submit control, really under the pointer and plainly
visible (see ``ISOLATED_JS``); clicking empty space or an overlay does not. For 5 seconds
after one, the route lets a non-GET request or a top-level navigation from that main
frame through, and lets iframes of that page load by GET (captcha challenges).
A new-document navigation of the main frame (CDP ``Page.frameNavigated``: the owner's
submit, a reload, a redirect) ends owner mode for good; ``pushState`` / hash changes do
not. Iframes, popups and other pages never get owner mode.

Out of scope: a page that exfiltrates what is typed with plain GET requests of its own
(an image URL, a GET ``fetch``); the guard is about never SUBMITTING the application.
Every stop is recorded (``FillReport.blocked``).
"""

from __future__ import annotations

import logging
import threading
import time

from jobpilot.apply.cdp import cdp_call

ALLOWED_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
log = logging.getLogger(__name__)
GESTURE_SECONDS = 5.0
WORLD = "jobpilot_guard"  # the isolated world's name
BINDING = "__jpOwnerSignal"  # exists only in WORLD

GUARD_JS = r"""
(() => {
  if (window.__jpGuard) return;
  // NOTE: Playwright's own __playwright__binding__ must stay: WebSocket routing (which
  // keeps every socket away from the network) runs through it. A page that calls it
  // with garbage kills the driver; the filler detects that (DRIVER_LOST) and reports it.
  // captured before any page script runs; later replacements don't reach these
  const RA = Reflect.apply;
  const defineProperty = Object.defineProperty;
  const freeze = Object.freeze;
  const now = performance.now.bind(performance);
  const push = Array.prototype.push;
  const toUpper = String.prototype.toUpperCase;
  const slice = String.prototype.slice;
  const wmGet = WeakMap.prototype.get, wmSet = WeakMap.prototype.set;
  const setHas = Set.prototype.has;
  const reTest = RegExp.prototype.test;
  const reject = Promise.reject.bind(Promise);
  const blocked = [];
  let owner = false;
  let lastGesture = -1e12;
  const GESTURE_MS = 5000;
  defineProperty(window, '__jpGuard', {value: freeze({blocked}),
                                       writable: false, configurable: false});
  // Not a secret: the network layer decides; this only stops cancelling the owner's own
  // trusted clicks after the hand-off.
  defineProperty(window, '__jpHandoff', {value: () => { owner = true; return true; },
                                         writable: false, configurable: false});
  const str = (x) => '' + x;
  const note = (w) => { try { RA(push, blocked, [RA(slice, str(w), [0, 200])]); } catch (e) {} };
  const recent = () => owner && now() - lastGesture < GESTURE_MS;
  const WORDS = /\b(submit|apply|send|finish|complete|confirm|next|continue|review)\b/i;
  const textOf = (el) => RA(slice, str(el.innerText || el.value || el.getAttribute('aria-label')
                                       || el.getAttribute('title') || '').trim(), [0, 80]);
  const isSubmitControl = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'input') {
      return type === 'submit' || type === 'image' ||
             ((type === 'button' || type === 'reset') && RA(reTest, WORDS, [textOf(el)]));
    }
    if (tag === 'button') {
      if (type === 'submit' || (!type && el.form)) return true;
      return RA(reTest, WORDS, [textOf(el)]);
    }
    if (tag === 'a' || el.getAttribute('role') === 'button') return RA(reTest, WORDS, [textOf(el)]);
    return false;
  };
  for (const name of ['submit', 'requestSubmit']) {
    const real = HTMLFormElement.prototype[name];
    const wrapped = function (...args) {
      if (recent() && real) return RA(real, this, args);
      note('form.' + name + '()');
      return undefined;
    };
    defineProperty(HTMLFormElement.prototype, name,
                   {value: wrapped, writable: false, configurable: false});
  }
  const stop = (e, what) => { e.preventDefault(); e.stopImmediatePropagation(); note(what); };
  const arm = (target) => {
    target.addEventListener('submit', (e) => {
      if (recent()) return;
      stop(e, 'submit event');
    }, true);
    for (const t of ['click', 'auxclick', 'dblclick', 'mousedown', 'mouseup', 'pointerdown',
                     'pointerup', 'touchstart', 'touchend']) {
      target.addEventListener(t, (e) => {
        if (owner && e.isTrusted) return;
        const path = e.composedPath ? e.composedPath() : [e.target];
        for (const el of path) {
          if (isSubmitControl(el)) {
            stop(e, t + ' on "' + (textOf(el) || el.tagName) + '"');
            return;
          }
        }
      }, true);
    }
    target.addEventListener('keydown', (e) => {
      if (owner && e.isTrusted) return;
      const t = e.target;
      if ((e.key === 'Enter' || e.keyCode === 13) && t && t.form && t.tagName !== 'TEXTAREA') {
        stop(e, 'Enter in a form field');
      }
    }, true);
  };
  for (const t of ['pointerdown', 'mousedown', 'keydown', 'touchstart']) {
    window.addEventListener(t, (e) => { if (owner && e.isTrusted) lastGesture = now(); }, true);
  }
  arm(window);
  const realAttach = Element.prototype.attachShadow;
  if (realAttach) {
    defineProperty(Element.prototype, 'attachShadow', {
      writable: false, configurable: false,
      value: function (...args) {
        const root = RA(realAttach, this, args);
        arm(root);
        return root;
      },
    });
  }
  const reads = new Set(['GET', 'HEAD', 'OPTIONS']);
  const isRead = (m) => RA(setHas, reads, [m]);
  // read-only POST endpoints this context allows (a scheduling page's GraphQL queries;
  // READ_POSTS_JS, set before this script, or none). Only lets the request reach the
  // network layer, which checks the body itself (RouteGuard.read_posts).
  const readPrefixes = window.__jpReadPosts || [];
  const startsWith = String.prototype.startsWith;
  const URLc = URL;
  const readPost = (u) => {
    if (!readPrefixes.length) return false;
    try {
      const href = new URLc(str(u), location.href).href;
      for (let i = 0; i < readPrefixes.length; i++) {
        if (RA(startsWith, href, [readPrefixes[i]])) return true;
      }
    } catch (e) {}
    return false;
  };
  const realFetch = window.fetch;
  if (realFetch) {
    const f = function (...args) {
      const input = args[0], init = args[1];
      const m = RA(toUpper, str((init && init.method) || (input && input.method) || 'GET'), []);
      const u = typeof input === 'string' ? input : (input && input.url) || input;
      if (!isRead(m) && !recent() && !readPost(u)) {
        note('fetch ' + m + ' without the owner\'s gesture');
        return reject(new TypeError('blocked by JobPilot'));
      }
      return RA(realFetch, this, args);
    };
    // writable (not configurable): error trackers / analytics wrap fetch and XHR by
    // assignment ("Cannot assign to read only property 'open'" crashed Calendly's booking
    // page, 2026-11-04); a page's wrapper can only call ours (the pristine ones stay in
    // this closure), and the network layer decides anyway
    defineProperty(window, 'fetch', {value: f, writable: true, configurable: false});
  }
  const xo = XMLHttpRequest.prototype.open, xs = XMLHttpRequest.prototype.send;
  const methods = new WeakMap(), urls = new WeakMap();
  defineProperty(XMLHttpRequest.prototype, 'open', {writable: true, configurable: false,
    value: function (...args) {
      RA(wmSet, methods, [this, RA(toUpper, str(args[0]), [])]);
      RA(wmSet, urls, [this, args[1]]);
      return RA(xo, this, args);
    }});
  defineProperty(XMLHttpRequest.prototype, 'send', {writable: true, configurable: false,
    value: function (...args) {
      const m = RA(wmGet, methods, [this]) || 'GET';
      if (!isRead(m) && !recent() && !readPost(RA(wmGet, urls, [this]))) {
        note('XHR ' + m + ' without the owner\'s gesture');
        return undefined;
      }
      return RA(xs, this, args);
    }});
  if (navigator.sendBeacon) {
    const sb = navigator.sendBeacon;
    defineProperty(navigator, 'sendBeacon', {writable: true, configurable: false,
      value: (...args) => {
        if (!recent()) { note('beacon without the owner\'s gesture'); return false; }
        return RA(sb, navigator, args);
      }});
  }
})();
"""

# Runs in the ISOLATED world (its own globals; shares only the DOM with the page). The
# binding exists only here. Reported as the owner's gesture: a trusted, completed CLICK
# (press and release; dragging off is no click) on a NATIVE submit control that is the
# topmost hit-testable element at the click point (elementFromPoint), with no rendered
# pointer-events:none element painted over that point, fully visible (it and its
# ancestors: opacity 1, visibility visible, displayed) and at least 20x20 px; or Enter
# in a visible form field / on such a control. Remaining risk: a page can disguise its
# own real, visible submit button as something else (its label and look are the page's
# to choose), as on any website; and a pass-through cover drawn with a pseudo-element
# or inside shadow DOM is not detected.
ISOLATED_JS = r"""
(() => {
  if (window.top !== window) return;  // the main frame only
  const signal = globalThis.__jpOwnerSignal;
  if (typeof signal !== 'function') return;
  const MIN_PX = 20;
  // Native submit controls only: <button type=submit>, a typeless <button> in a form,
  // <input type=submit|image>. (No role=button, no links, no word lists: those are
  // what an overlay would imitate.)
  const isNativeSubmit = (el) => {
    if (!el || el.nodeType !== 1 || el.disabled) return false;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (el.tagName === 'BUTTON') {
      return (type === 'submit' || !el.hasAttribute('type')) && !!el.form;
    }
    if (el.tagName === 'INPUT') return (type === 'submit' || type === 'image') && !!el.form;
    return false;
  };
  // it and every ancestor fully opaque, visible, displayed; and big enough to aim at
  const plainlyVisible = (el, minPx) => {
    const r = el.getBoundingClientRect();
    if (r.width < minPx || r.height < minPx) return false;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const cs = getComputedStyle(n);
      if (cs.display === 'none' || cs.visibility !== 'visible' || parseFloat(cs.opacity) !== 1) {
        return false;
      }
    }
    return true;
  };
  // The topmost HIT-TESTABLE element at the point must be the control or inside it.
  // elementFromPoint skips pointer-events:none elements, so an opaque pass-through
  // overlay painted over a real submit button would pass that test alone: also refuse
  // when any rendered pointer-events:none element (not the control, an ancestor or a
  // descendant) covers the point. (Pseudo-elements and shadow-DOM content can't be
  // enumerated here; see the remaining-risk note in the module doc.)
  const underPointer = (el, x, y) => {
    const hit = document.elementFromPoint(x, y);
    return !!hit && (hit === el || el.contains(hit));
  };
  const passThroughCover = (el, x, y) => {
    for (const n of document.querySelectorAll('*')) {
      if (n === el || n.contains(el) || el.contains(n)) continue;
      const cs = getComputedStyle(n);
      if (cs.pointerEvents !== 'none' || cs.display === 'none' || cs.visibility !== 'visible'
          || parseFloat(cs.opacity) === 0) continue;
      const r = n.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && x >= r.left && x <= r.right && y >= r.top
          && y <= r.bottom) return true;
    }
    return false;
  };
  // a completed click (press AND release on the control: dragging off it is no click).
  // 'click' authorises; 'any' only times the "your submit was blocked" notice.
  window.addEventListener('click', (e) => {
    if (!e.isTrusted) return;
    const el = e.composedPath().find(isNativeSubmit);
    const x = e.clientX, y = e.clientY;
    if (el && underPointer(el, x, y) && !passThroughCover(el, x, y) && plainlyVisible(el, MIN_PX)) {
      signal('click');
    } else {
      signal('any');
    }
  }, true);
  // Enter: in a visible text field of a form (implicit submission), or on a focused
  // visible native submit control
  window.addEventListener('keydown', (e) => {
    if (!e.isTrusted || e.key !== 'Enter') return;
    const t = e.target;
    if (!t || t.nodeType !== 1) return;
    const field = t.tagName === 'INPUT' && !!t.form &&
      !['checkbox', 'radio', 'file', 'hidden', 'button', 'reset'].includes(
        (t.getAttribute('type') || 'text').toLowerCase());
    if ((field && plainlyVisible(t, 10)) || (isNativeSubmit(t) && plainlyVisible(t, MIN_PX))) {
      signal('enter');
    } else {
      signal('any');
    }
  }, true);
})();
"""

READ_BLOCKED_JS = "() => (window.__jpGuard ? Array.from(window.__jpGuard.blocked) : [])"

# Runs before GUARD_JS (init scripts run in order, before any page script, so a page can't
# set it first): the URL prefixes whose non-GET requests the in-page layer passes on to
# the route, which decides from the request itself (ReadPosts.allows).
READ_POSTS_JS = """(() => { Object.defineProperty(window, '__jpReadPosts', {
  value: Object.freeze(%s), writable: false, configurable: false}); })();"""


class ReadPosts:
    """Read-only POSTs one context may make without the owner: e.g. a scheduling page's
    GraphQL QUERIES (never a mutation). ``allows(url, body, method)`` must check the
    request itself. The route asks it only for a fetch / XHR POST from the filled page's
    MAIN frame (never an iframe, a popup, a worker or a beacon)."""

    prefixes: tuple[str, ...] = ()

    def allows(self, url: str, body: str | None, method: str) -> bool:  # pragma: no cover
        return False


HANDOFF_JS = "() => window.__jpHandoff()"


class RouteGuard:
    """Playwright route handler (see the module doc for the rules)."""

    def __init__(self, clock=time.monotonic) -> None:  # noqa: ANN001
        self.blocked: list[str] = []
        self.allowed_navigations: list[str] = []  # after the lock: only the owner's
        self.websockets: list[str] = []
        self.owner_mode = False
        self.lock_navigation = False
        self.main_frame = None  # the handed-off page's main frame
        self.page_frame = None  # the filled page's main frame (set when the page opens)
        self.page_navigation_blocked = False  # the page tried to leave: stop driving it
        self.answered: list = []  # requests WE answered (204): they never left the browser
        self.last_gesture = float("-inf")
        self.last_owner_input = float("-inf")  # any real click / Enter: notice timing only
        # called (once per URL) when a navigation of the handed-off page is refused in
        # owner mode, e.g. Greenhouse classic's <input type=button> + form.submit()
        self.on_owner_refused = None
        self.read_posts: ReadPosts | None = None  # opt-in read-only POSTs (scheduling)
        self.allowed_reads: list[str] = []
        self._read_requests: list = []  # the request objects of allowed_reads
        self._refused_urls: set[str] = set()
        self._clock = clock
        self._lock = threading.Lock()

    def owner_gesture(self) -> None:
        """Called by :class:`OwnerChannel` only (a verified report from the isolated
        world of the handed-off page's main frame)."""
        if self.owner_mode:
            self.last_gesture = self._clock()

    def owner_input(self) -> None:
        """Any real owner click / Enter (not an authorisation): times the notice."""
        if self.owner_mode:
            self.last_owner_input = self._clock()

    def end_owner_mode(self, why: str) -> None:
        if self.owner_mode:
            self.owner_mode = False
            with self._lock:
                self.blocked.append(f"owner mode ended: {why}")

    def _owner_ok(self, frame) -> bool:  # noqa: ANN001
        return (self.owner_mode and frame is not None and frame == self.main_frame
                and self._clock() - self.last_gesture < GESTURE_SECONDS)  # fmt: skip

    def _owner_subframe_get(self, frame, method: str) -> bool:  # noqa: ANN001
        """Within the owner's gesture window, an iframe of the handed-off page may load
        by GET (a reCAPTCHA / hCaptcha challenge that appears at submit time)."""
        if method != "GET" or not self.owner_mode or frame is None or self.main_frame is None:
            return False
        if self._clock() - self.last_gesture >= GESTURE_SECONDS:
            return False
        try:
            return frame != self.main_frame and frame.page == self.main_frame.page
        except Exception:  # noqa: BLE001
            return False

    def __call__(self, route, request) -> None:  # noqa: ANN001 - Playwright objects
        method = (request.method or "").upper()
        try:
            rtype = request.resource_type
        except Exception:  # noqa: BLE001
            rtype = ""
        if rtype == "ping":  # <a ping>: never needed, a classic side channel
            self._block(route, f"PING {request.url[:200]}")
            return
        try:
            nav = bool(request.is_navigation_request())
        except Exception:  # noqa: BLE001
            nav = True  # unknown: treat as the stricter kind
        try:
            frame = request.frame
        except Exception:  # noqa: BLE001 - a popup's first request or a service worker
            frame = None  # no frame: never the owner's
        if nav and self.lock_navigation:
            if self._owner_ok(frame) or self._owner_subframe_get(frame, method):
                with self._lock:
                    self.allowed_navigations.append(f"{method} {request.url[:200]}")
                route.fallback()
                return
            with self._lock:
                self.blocked.append(f"NAVIGATION {method} {request.url[:200]}")
                if frame is not None and frame == self.page_frame:
                    self.page_navigation_blocked = True
            self._tell_owner(frame, request.url)
            # 204 No Content: the browser stays on the current document (an abort would
            # replace the filled form with an error page); nothing reaches the server
            with self._lock:
                self.answered.append(request)
            route.fulfill(status=204, body="")
            return
        if method in ALLOWED_METHODS:
            route.fallback()
            return
        if self._owner_ok(frame):
            route.fallback()
            return
        if not nav and self.read_posts is not None and self._read_post_ok(request):
            with self._lock:
                self.allowed_reads.append(f"{method} {request.url[:200]}")
                self._read_requests.append(request)
            log.info("guard: let a read-only %s through: %s", method, request.url[:200])
            route.fallback()
            return
        self._block(route, f"{method} {request.url[:200]}")

    def _read_post_ok(self, request) -> bool:  # noqa: ANN001
        """A POST by fetch / XHR from the filled page's own main frame that the context's
        ReadPosts approves. Anything else (PUT, a beacon, an iframe, a popup, a worker
        with no frame) is never a read."""
        try:
            method = (request.method or "").upper()
            rtype = request.resource_type
            frame = request.frame
            body = request.post_data
        except Exception:  # noqa: BLE001 - no frame (worker / popup start) or binary body
            return False
        if method != "POST" or rtype not in ("fetch", "xhr"):
            return False
        if self.page_frame is None or frame is None or frame != self.page_frame:
            return False
        try:
            return self.read_posts.allows(str(request.url), body, method) is True
        except Exception:  # noqa: BLE001 - a broken predicate never lets anything through
            return False

    def _tell_owner(self, frame, url: str) -> None:  # noqa: ANN001
        recent = self._clock() - max(self.last_owner_input, self.last_gesture) < GESTURE_SECONDS
        if not (self.owner_mode and callable(self.on_owner_refused) and frame is not None
                and frame == self.main_frame and recent) or url in self._refused_urls:  # fmt: skip
            return
        self._refused_urls.add(url)
        try:
            self.on_owner_refused(url)
        except Exception:  # noqa: BLE001 - a message must never break the guard
            pass

    def answered_here(self, request) -> bool:  # noqa: ANN001
        with self._lock:
            return any(r is request for r in self.answered)

    def read_allowed(self, request) -> bool:  # noqa: ANN001
        """A POST let through as a read (ReadPosts): not a submission."""
        with self._lock:
            return any(r is request for r in self._read_requests)

    def _block(self, route, what: str) -> None:  # noqa: ANN001
        with self._lock:
            self.blocked.append(what)
        route.abort("blockedbyclient")

    def on_websocket(self, ws) -> None:  # noqa: ANN001
        """Record only. Never connect_to_server() (so nothing leaves) and never close()
        here: closing inside the sync handler deadlocks Playwright."""
        with self._lock:
            self.websockets.append(str(getattr(ws, "url", ""))[:200])
            self.blocked.append(f"WEBSOCKET {str(getattr(ws, 'url', ''))[:200]}")


class OwnerChannel:
    """The owner's gestures, from the isolated world, over a CDP session of ONE page.

    Set up before the page's first navigation. Accepts ``Runtime.bindingCalled`` only
    when the calling execution context is our world in this page's main frame; ends owner
    mode on a new-document navigation of the main frame (``Page.frameNavigated`` without
    a parent), not on ``Page.navigatedWithinDocument`` (pushState, hash)."""

    def __init__(self, context, page, rguard: RouteGuard) -> None:  # noqa: ANN001
        self.rguard = rguard
        self.session = context.new_cdp_session(page)
        self.contexts: dict[int, str] = {}  # our world's execution context id -> frame id
        self.main_frame_id = ""
        self.reports = 0
        s = self.session
        s.on("Runtime.executionContextCreated", self._context_created)
        s.on("Runtime.executionContextDestroyed",
             lambda e: self.contexts.pop(e.get("executionContextId"), None))
        s.on("Runtime.executionContextsCleared", lambda e: self.contexts.clear())
        s.on("Runtime.bindingCalled", self._binding_called)
        s.on("Page.frameNavigated", self._frame_navigated)
        cdp_call(s, "Page.enable")
        cdp_call(s, "Runtime.enable")
        cdp_call(s, "Runtime.addBinding", {"name": BINDING, "executionContextName": WORLD})
        cdp_call(s, "Page.addScriptToEvaluateOnNewDocument",
                 {"source": ISOLATED_JS, "worldName": WORLD})
        self.main_frame_id = cdp_call(s, "Page.getFrameTree")["frameTree"]["frame"]["id"]

    def _context_created(self, e: dict) -> None:
        ctx = e.get("context") or {}
        if ctx.get("name") == WORLD:
            self.contexts[ctx.get("id")] = (ctx.get("auxData") or {}).get("frameId", "")

    def _binding_called(self, e: dict) -> None:
        if e.get("name") != BINDING:
            return
        frame_id = self.contexts.get(e.get("executionContextId"))
        if not frame_id or frame_id != self.main_frame_id:
            return
        if e.get("payload") in ("click", "enter"):  # a qualifying gesture: authorises
            self.reports += 1
            self.rguard.owner_gesture()
        elif e.get("payload") == "any":  # any other real click / Enter: notice timing only
            self.rguard.owner_input()

    def _frame_navigated(self, e: dict) -> None:
        frame = e.get("frame") or {}
        if not frame.get("parentId"):  # a new document in the main frame
            self.main_frame_id = frame.get("id") or self.main_frame_id
            self.rguard.end_owner_mode("the page loaded a new document")


def install(context, read_posts: ReadPosts | None = None) -> RouteGuard:  # noqa: ANN001
    """Init script and route guard on a fresh context (a Playwright BrowserContext).
    ``read_posts``: read-only POSTs this context may make (see :class:`ReadPosts`)."""
    import json

    guard = RouteGuard()
    if read_posts is not None and read_posts.prefixes:
        guard.read_posts = read_posts
        context.add_init_script(script=READ_POSTS_JS % json.dumps(list(read_posts.prefixes)))
    context.add_init_script(script=GUARD_JS)
    context.route("**/*", guard)
    ws = getattr(context, "route_web_socket", None)
    if callable(ws):  # a form never needs a websocket; nothing leaves through one
        import re

        ws(re.compile(".*"), guard.on_websocket)
    return guard
