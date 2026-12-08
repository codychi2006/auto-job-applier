# Fill in your own Chrome (extension) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Chrome extension that brings the app's "Fill this step" box to any tab in C's own Chrome, with the app doing all reading and filling through the extension.

**Architecture:** `app/extpage.py` implements the Playwright `Page` subset the Fill path uses as JS snippets sent to the extension; `app/extbridge.py` holds the one WebSocket to the extension and routes the box's button presses to an `OnsiteAssistant`. The extension (`extension/`) only runs code strings in the tab with `chrome.userScripts.execute`, sets file inputs, and shows the box.

**Tech Stack:** Python 3.11+, FastAPI/Starlette WebSocket (`websockets` package for uvicorn), Chrome MV3 (`userScripts`, `tabs`, `storage`), pytest, Playwright (tests only: stands in for C's Chrome).

**Spec:** `docs/superpowers/specs/2026-12-08-own-chrome-extension-design.md`

## Global Constraints

- No stealth, fingerprint changes, CAPTCHA solving, or `chrome.debugger`. Typing is plain DOM events with no randomized timing.
- The extension acts only on a box button press; it never clicks Next or Submit.
- `/ext`, `/ext/toolbar.js` and `/ext/file/resume` accept only `Origin: chrome-extension://<EXT_ID>` (EXT_ID pinned by the manifest `key`).
- App address in the extension: `http://localhost:8000` / `ws://localhost:8000/ext`.
- All page code runs in the default `USER_SCRIPT` world (configured `messaging: true`), so `window.__aja*` set by one call is seen by the box.

## Review Focus

1. The extension isn't connected when C presses "Open in my Chrome" or the app restarts mid-step: calls raise `ExtensionGone` and the box shows "Start the job applier app, then press Fill again." (Task 2 test.)
2. A selector the page no longer has: `RemotePage.fill/click` raise, so `filler.fill` records a problem instead of hanging (Task 1 test).
3. Playwright-only selector `tag >> nth=N` from `SCAN_JS`: resolved as the Nth match (Task 1 test).
4. A web page opening `ws://localhost:8000/ext`: refused by Origin (Task 2 test).
5. The tab is closed mid-fill: the extension replies an error, `is_closed()` turns true, no exception escapes the assistant (Task 1 test on error reply).

---

### Task 1: RemotePage over a bridge

**Files:**
- Create: `app/extpage.py`
- Test: `tests/test_extpage.py`

**Interfaces:**
- Produces: `class ExtensionGone(RuntimeError)`; `class PageError(RuntimeError)`; `class RemotePage(bridge, tab: int)` where `bridge.request(msg: dict, timeout: float) -> dict` returns `{"ok": bool, "result"|"error"}`; methods `evaluate(js, arg=None)`, `eval_on_selector(sel, js, arg=None)`, `url` (property), `content()`, `is_closed()`, `fill(sel, value, timeout=None)`, `click(sel, timeout=None, force=False)`, `press(sel, key, timeout=None)`, `check(sel, timeout=None, force=False)`, `set_checked(sel, want, timeout=None)`, `select_option(sel, label=None, value=None, timeout=None)`, `input_value(sel, timeout=None)`, `query_selector_all(sel) -> list[RemoteElement]`, `set_input_files(sel, path, timeout=None)`, `wait_for_timeout(ms)`, `bring_to_front()`, `frames` (`[self]`), `keyboard.press(key)`, `keyboard.type(text, delay=0)`, `mouse.click(x, y)`, `context` (object whose `.pages` is `[self]`). `RemoteElement.evaluate/get_attribute/check`. `class ExtSession: call(fn, timeout=90) -> fn(None)`.
- Message shapes sent: `{"op": "eval", "tab": tab, "code": str}`; `{"op": "file", "tab": tab, "selector": str, "path": str}`.

- [ ] **Step 1: Write failing tests** with a `FakeBridge` recording messages and returning scripted replies:
  - `test_evaluate_wraps_function_with_arg`: `evaluate("x => x + 1", 2)` sends one eval whose code contains `"x => x + 1"` and `2`; returns the reply's result.
  - `test_error_reply_raises_page_error`: reply `{"ok": False, "error": "boom"}` → `PageError("boom")`.
  - `test_in_page_exception_raises`: reply `{"ok": True, "result": {"__err": "nope"}}` → `PageError`.
  - `test_missing_selector_raises`: `fill("#gone", "x")` with reply result `{"__err": "No element matches #gone"}` → `PageError`.
  - `test_nth_selector_resolved_in_js`: the code for `click("input >> nth=3")` contains the helper call with that selector string (helper `__ajaQ` splits on `>> nth=`) — and a pure-JS check in Task 3's e2e.
  - `test_closed_tab`: reply error `"No tab with id"` → `PageError`, then `is_closed()` is `True` without sending.
  - `test_query_selector_all_elements`: reply `{"result": 2}` → two `RemoteElement`s; `els[1].get_attribute("value")` sends code naming index 1.
  - `test_set_input_files_sends_file_op` and `test_session_call_runs_inline`.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_extpage.py -q` → fails (module missing).
- [ ] **Step 3: Implement.** One JS prelude `__ajaQ(sel)` (CSS, or `css >> nth=N`) and `__ajaFire(el, kind)`, prepended to each op's code, wrapped as `(async () => { try { return {v: await (BODY)}; } catch (e) { return {__err: String(e && e.message || e)}; } })()`. `fill`: focus, select, `document.execCommand('insertText')` when empty-able else native value setter, then `input` and `change`. `click`: `scrollIntoView({block:'center'})`, pointer/mouse down/up, `el.click()`. `keyboard.type`: `execCommand('insertText', ch)` per call (whole text). `keyboard.press`: Escape/Enter/Tab/Backspace keydown+keyup on `document.activeElement`; `ControlOrMeta+A` selects the focused input's text; Backspace on a selection deletes it via `execCommand('delete')`. `mouse.click(x,y)`: `document.elementFromPoint`. `wait_for_timeout`: `time.sleep`.
- [ ] **Step 4:** tests pass.
- [ ] **Step 5:** commit `feat: a page object that works a tab in your own Chrome through the extension`.

### Task 2: Bridge, WebSocket and routes

**Files:**
- Create: `app/extbridge.py`
- Modify: `app/main.py` (routes), `requirements.txt` (`websockets>=13`)
- Test: `tests/test_extbridge.py`

**Interfaces:**
- Consumes: Task 1's `RemotePage`, `ExtSession`, `ExtensionGone`.
- Produces: `EXT_ID: str`; `BRIDGE: Bridge` with `request(msg, timeout=60) -> dict`, `connected() -> bool`, `page(tab) -> RemotePage` (cached per tab), `async serve(websocket)`; `ASSISTANT` (an `onsite.OnsiteAssistant(session_getter=lambda: ExtSession())`); `handle_event(event: dict)` mapping `{"type": "fill"|"add"|"save"|"next", "tab", "job", "values"}` to the assistant (sets `assistant._jobs[id(page)] = job` when `job`).
- Routes: `WS /ext`; `GET /ext/open/{job_id}` → 303 to `apply_url or url` (404 for unknown job); `GET /ext/toolbar.js` → `filler.toolbar_script(None)` preceded by binding shims; `GET /ext/file/resume` → the default resume file; `GET /ext/status` → `{"connected": bool}`.

- [ ] **Step 1: Write failing tests** (Starlette `TestClient`):
  - `test_ws_refuses_other_origin`: connecting with `Origin: https://evil.example` is closed (WebSocketDisconnect).
  - `test_ws_round_trip`: connect with the extension origin; from a thread call `BRIDGE.request({"op":"eval","tab":1,"code":"1"})`; the test receives the message, replies `{"id": <same>, "ok": true, "result": {"v": 1}}`; the thread gets it; `/ext/status` says connected.
  - `test_request_without_extension_raises_gone`.
  - `test_fill_event_reaches_assistant`: with a stub assistant, a `{"type":"fill","tab":7,"job":3}` message calls `fill(page)` with `BRIDGE.page(7)` and records job 3.
  - `test_open_redirects_to_apply_url` and `test_open_unknown_job_404`.
  - `test_toolbar_js_requires_origin` (403 without, 200 with, body contains `ajaFill` shim and `aja-bar`).
- [ ] **Step 2:** run → fails.
- [ ] **Step 3: Implement.** `serve`: check `websocket.headers.get("origin")`, accept, store `(loop, websocket)`, ping task every 20 s, read loop: replies (have `id`) resolve `concurrent.futures.Future`s; events go to `handle_event` on a thread. `request` from worker threads: `asyncio.run_coroutine_threadsafe(ws.send_json(...), loop)`; raise `ExtensionGone` if not connected or the socket closes (fail all pending). Status for `ExtensionGone` in the box: `OnsiteAssistant._status` already swallows; the extension shows "Start the job applier app, then press Fill again." itself when its socket is down.
- [ ] **Step 4:** tests pass, plus `tests/test_web.py` still passes.
- [ ] **Step 5:** commit `feat: the app talks to its Chrome extension over a local WebSocket`.

### Task 3: The extension, the links, docs, end-to-end test

**Files:**
- Create: `extension/manifest.json`, `extension/background.js`, `extension/help.html`, `extension/icon.png`, `tests/test_ext_e2e.py`, `tests/fixtures/forms/ext_form.html`
- Modify: `app/templates/job.html`, `app/templates/review.html` (For later: "Open in my Chrome" on manual jobs not from LinkedIn/Handshake/Indeed/Glassdoor), `app/templates/profile.html` (extension connected / not connected), `app/main.py` (pass `own_chrome` flag), `README.md`

**Interfaces:**
- Consumes: Task 2 routes and message shapes; `{"id", "ok", "result"}` replies.
- background.js: `connect()` with backoff 1 s → 30 s; `onmessage` handles `{"type":"ping"}`, `{"id","op":"eval"}` → `chrome.userScripts.execute({target:{tabId}, js:[{code}]})` → reply `results[0].result`; `{"op":"file"}` → fetch `/ext/file/resume`, run a user script that sets `input.files` via `DataTransfer` (bytes passed as base64). Tabs whose URL passes through `http://localhost:8000/ext/open/<id>` are remembered in `chrome.storage.session`; on `tabs.onUpdated` `status === "complete"` for those tabs and on `action.onClicked`, it fetches `/ext/toolbar.js` and executes it. `userScripts.onUserScriptMessage` forwards `{type, values}` with `tab` and `job` to the app; when the socket is down it runs `window.__ajaStatus("Start the job applier app, then press Fill again.")`. If `chrome.userScripts` is undefined: badge "!" and `action.onClicked` opens `help.html`.

- [ ] **Step 1: Write the failing e2e test** (skips when Chromium can't load extensions): start uvicorn on port 8000 in a thread with a temp data dir and a profile (first name "Ada", email); launch Chromium (`channel="chromium"`, `--load-extension`), turn on user scripts through `chrome://extensions` `developerPrivate.updateExtensionConfiguration`; serve `ext_form.html` (First name, Email, a `select`, a radio pair) from a local HTTP server; click the extension action via the service worker (`chrome.action` click is not scriptable, so the test calls the worker's exported `showBox(tabId)`); click `#aja-fill`; expect First name "Ada" and Email filled within 20 s, and `#aja-msg` text non-empty. AI is off in the test (`OnsiteAssistant(reader=None)`, lookup without AI).
- [ ] **Step 2:** run → fails (no extension).
- [ ] **Step 3:** write the extension and templates; README install section: Developer mode → Load unpacked → `extension/` → Details → turn on **Allow User Scripts**; what it does and doesn't do.
- [ ] **Step 4:** e2e passes; full suite `.venv/bin/pytest -q` passes.
- [ ] **Step 5:** commit `feat: Chrome extension: Fill this step in your own Chrome, Open in my Chrome on apply-yourself jobs`.
