# Fill applications in your own Chrome (extension) — design

## Why

Some big-company sites (Tesla first) show the app's browser an "Access Denied" page. PR 72 detects that page and
moves the job to apply-yourself. The app already runs real Google Chrome, so the site isn't refusing a fake browser:
it refuses a browser that a program remote-controls. C wants help on those sites anyway, the way other
auto-appliers manage it: inside the Chrome C normally uses, with C present, clicking Next and Submit.

## Goals

- A Chrome extension, installed once from the repo's `extension/` folder, that adds the app's toolbar box to a tab in
  C's own Chrome.
- **Fill this step** there works like the LinkedIn/Handshake box: Profile values, saved answers and rules first, then
  Claude reads the step and fills the rest, guesses outlined orange, fields that need C outlined yellow.
  Clicking Next/Continue/Review/Submit remembers the answers, as on LinkedIn.
- Blocked jobs (apply-yourself because the site refused the app's browser) get an **Open in my Chrome** link.
  The box shows on that tab by itself; the extension's toolbar icon shows it on any other tab.
- The resume is uploaded to the resume box (company sites, unlike LinkedIn, want it, and a run does the same).

## Non-goals

- Filling by itself as pages load, clicking Next, or submitting. Every action follows a press of Fill.
- Queue / Review integration (runs stay in the app's browser; this is for jobs the app can't open).
- Forms inside iframes (e.g. a Greenhouse form embedded in a company page) in this first version: the box says
  "No form found" there. Possible later via frame targets.

## Anti-goals (a failure even if it works)

- Anything whose purpose is to hide automation or evade bot detection: no stealth patches, fingerprint changes,
  CAPTCHA solving, or Chrome's debugger API (it shows a "being debugged" banner and is detectable like the app's
  browser). The extension uses only ordinary extension APIs, as Simplify and password managers do.
- Any web page being able to talk to the app as if it were the extension, and so read C's answers.

## Approaches considered

1. **Extension is the app's hands (picked by C).** Python keeps all logic (`filler`, `fieldfix`, `sections`,
   `onsite.OnsiteAssistant`). A `RemotePage` object implements the subset of Playwright's `Page` those modules use and
   forwards each call to the extension, which performs it in C's tab. Reuses everything; needs C to turn on the
   extension's "Allow User Scripts" switch, because running the app's page-reading JS strings needs
   `chrome.userScripts.execute` (checked: works in Chromium 158, returns awaited results).
2. Rewrite scanning and filling in the extension's JS, app only answers questions. No extra switch, but duplicates
   `filler.py` (2,600 lines) and drifts.
3. Extension drives the tab with `chrome.debugger` (trusted input). Ruled out: banner, detectable, the anti-goal.

## Design

### Extension (`extension/`, Manifest V3)

- `manifest.json`: permissions `userScripts`, `tabs`, `storage`; host permissions `<all_urls>` (job sites are any
  site; also reaches `http://localhost:8000`). A fixed `key` pins the extension id, so the app can check it.
- `background.js` (service worker):
  - Keeps one WebSocket to `ws://localhost:8000/ext`, reconnecting with backoff; the app pings every 20 s, which also
    keeps the worker alive.
  - Runs commands from the app on a tab: `{id, op:"eval", tab, code}` → `chrome.userScripts.execute` in the
    `USER_SCRIPT` world (configured with `messaging: true`), replying `{id, ok, result}` or `{id, ok:false, error}`.
    All page work is `eval`; there are no other ops in the extension.
  - Files: `{op:"file", tab, selector, url, name}` → fetches the bytes from the app and sets them on the file input
    through a `DataTransfer`, firing `input`/`change`.
  - Shows the box: on tabs opened through `/ext/open/{job_id}` (it remembers tab → job and re-shows the box after each
    load of that tab) and on any tab when the toolbar icon is clicked. The box script comes from the app
    (`GET /ext/toolbar.js`: the existing `_TOOLBAR_JS` with the bindings `ajaFill/ajaAdd/ajaSave/ajaNext` defined as
    `chrome.runtime.sendMessage`), so it stays in step with the app.
  - Box button presses arrive as user-script messages and go to the app as `{type:"fill"|"add"|"save"|"next", tab,
    url, job, values}`.
  - When `chrome.userScripts` is unavailable (switch off), the icon's badge reads "!" and a click opens a page telling
    C where to turn the switch on.

### App

- `app/extbridge.py`:
  - `Bridge`: the connected extension (at most one), pending replies by id, `send(op, timeout)` callable from worker
    threads (bridges to the event loop with `run_coroutine_threadsafe`). Raises `ExtensionGone` when not connected.
  - `RemotePage(bridge, tab)`: the Page subset used on the Fill path, each built from a JS snippet run through `eval`:
    `evaluate(js, arg)` (Playwright semantics: a function string is called with `arg`), `eval_on_selector`, `url`,
    `content`, `is_closed`, `fill`, `click` (scroll into view, pointer/mouse down-up, click), `press`,
    `keyboard.press/type` (on the focused element; text through `document.execCommand('insertText')`, which sites'
    React handlers accept), `check`, `set_checked`, `select_option(label|value)`, `input_value`,
    `query_selector_all` (handles addressed by selector + index, with `evaluate`, `get_attribute`, `check`),
    `mouse.click(x, y)` (element at the point), `set_input_files`, `wait_for_timeout` (sleeps in Python),
    `frames` (just the page), `bring_to_front` (no-op). A selector that matches nothing raises like Playwright, so
    existing "couldn't fill" handling applies. Typing is plain DOM events: no randomized timing or anything meant
    to pass as a person.
  - `ExtSession`: `call(fn)` runs `fn(None)` on the caller's thread (no browser thread to hop to), so
    `OnsiteAssistant` works unchanged with `RemotePage`s (one cached per tab, since it keys state by page).
- `main.py`:
  - `@app.websocket("/ext")`: accepts only when the `Origin` header is `chrome-extension://<pinned id>`, otherwise
    closes. One `OnsiteAssistant` (its own instance, using `ExtSession`) handles the box's messages; a message that
    names a job sets the assistant's page → job, so Fill reads that job's context and marks it ready.
  - `GET /ext/open/{job_id}`: redirects to the job's apply link (or link). The extension sees the tab pass through
    this address and remembers the job.
  - `GET /ext/toolbar.js` and `GET /ext/file/{kind}`: same Origin check; the file route serves the default resume
    (the job's tailored one if the app has it).
  - The Jobs page and job page show **Open in my Chrome** on apply-yourself jobs that are not LinkedIn/Handshake/
    Indeed/Glassdoor, and the Profile page shows whether the extension is connected.
- README: install steps (Developer mode → Load unpacked → `extension/` → Details → Allow User Scripts) and what it
  does and doesn't do.

### Errors C sees (in the box)

- App not running: "Start the job applier app, then press Fill again."
- Switch off: badge "!" plus the help page.
- A step that fails mid-way: the existing "Couldn't fill this step: …" message.

## Testing

- Python unit tests: `RemotePage` against a fake bridge (the JS each call sends; Playwright `evaluate` semantics;
  missing selector raises); `/ext` refuses other origins; `/ext/open` redirects; the box's messages reach
  `OnsiteAssistant`.
- End-to-end: Playwright launches Chromium with the extension loaded (standing in for C's Chrome), the app running
  on a test port, the switch turned on through `chrome://extensions`; open a fixture form, press Fill, check the
  fields are filled and Next is remembered. Skipped when Chromium isn't available.

## Left to the builder

Message shapes, reconnect timing, exact JS of each `RemotePage` op, how the port is configured for tests.

## Changes made while building

- `/ext/toolbar.js` isn't Origin-checked: Chrome sends no Origin on an extension's own GET requests, and the box's
  script holds nothing private. The WebSocket, which carries C's answers, still checks it.
- No `/ext/file` route: the resume's bytes go inside the one `eval` step that sets the file box, so the extension
  only ever runs code steps.
- Extra permissions: `webNavigation` (to see the tab pass through `/ext/open/<job>`, which a redirect never shows
  as the tab's address) and `alarms` (to wake the extension each minute to reconnect when the app starts later).
- **Open in my Chrome** is on the job page and in For later on the Review page (where blocked jobs land), not in
  the Jobs table.
