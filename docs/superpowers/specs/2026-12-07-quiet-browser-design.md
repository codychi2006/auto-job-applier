# Quiet browser: stop application tabs interrupting C — design

## Why
C wants the app's browser to stop popping up and taking focus while forms prepare, so they can keep using their
computer. Today every fill calls `page.bring_to_front()` (and so does a CAPTCHA pause), which activates the Chrome
window; with several forms preparing in parallel focus is taken again and again.

## Goals / non-goals / anti-goals
- The app's Chrome window starts minimized and nothing the app does on its own brings it forward.
- When C is needed (CAPTCHA, paused page, form ready to check/submit) the Review page says so and offers a
  **Show tab** button; pressing it restores the window and brings that job's tab to the front.
- Opening LinkedIn/Handshake from the app (C asked for that tab) still shows it.
- Non-goal: desktop notifications (could come later).
- Anti-goal: anything that makes sites more likely to see a bot (so no headless), or that breaks filling.

## Approaches
1. **Quiet real window, flag on Review with Show tab (chosen by C).** Keeps the trusted visible Chrome.
2. Quiet window, but jump to the front only when C is needed: still interrupts at random moments.
3. Headless while filling: more bot checks, and a CAPTCHA would mean reopening the form from scratch.

## Design
- `filler._default_launcher` passes `args=["--start-minimized"]` to every launch. Playwright already disables
  background-tab throttling, so filling in a minimized window / background tab works.
- Remove `bring_to_front()` from `open_job` (Continue path) and `fill_job`; `Run._pause` no longer calls `show_tab`.
- `BrowserSession.show_tab(job_id)`: restores the window (CDP `Browser.getWindowForTarget` +
  `Browser.setWindowBounds {windowState: "normal"}`, best effort) then `bring_to_front()`. `open_site` uses the same
  restore so the LinkedIn/Handshake tab is visible.
- New `POST /review/{job_id}/show` → `session.show_tab(job_id)`, redirect back to `/review/{job_id}`.
- Review form page: a **Show tab** button in the ready, done, paused (error) and captcha states. The captcha card
  text changes from "The tab is in front…" to "Press Show tab to solve it; the app carries on by itself once it's gone."
- Wording elsewhere that says "the tab is in front" is updated.

## Left to the builder / risk
- Whether a new tab opened by `ctx.new_page()` un-minimizes Chrome can only be confirmed on C's Windows machine.
  If it does, `new_page` is followed by re-minimizing via `Browser.setWindowBounds {windowState: "minimized"}` unless
  C pressed Show tab in the last minute.
