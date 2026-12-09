"""A tab in C's own Chrome, worked through the app's Chrome extension.

RemotePage offers the part of Playwright's Page that the Fill path uses (filler, fieldfix, sections, onsite). Each
call becomes one piece of JavaScript that the extension runs in the tab (chrome.userScripts.execute), so the
app's own page-reading code runs unchanged. Typing and clicking are ordinary DOM events, the way form-filling
extensions do it: nothing here tries to look like a person or hide that an extension filled the form.
"""
import base64
import json
import mimetypes
import time
from pathlib import Path


class ExtensionGone(RuntimeError):
    """The Chrome extension isn't connected to the app."""


class PageError(RuntimeError):
    """The step failed in the tab (no such element, the tab closed, the code threw)."""


_CLOSED = ("no tab with id", "tab was closed", "frame with id 0 was removed", "the tab was closed")

# Helpers every call can use. __ajaQ understands CSS and Playwright's "css >> nth=N" (SCAN_JS makes those).
_PRELUDE = r"""
const __ajaQ = (sel) => {
  const m = /^(.*?)\s*>>\s*nth=(-?\d+)$/.exec(sel);
  if (m) { const all = document.querySelectorAll(m[1]); const i = +m[2]; return all[i < 0 ? all.length + i : i] || null; }
  return document.querySelector(sel);
};
const __ajaEl = (sel) => { const e = __ajaQ(sel); if (!e) throw new Error('No element matches ' + sel); return e; };
const __ajaChanged = (el) => { el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true})); };
const __ajaSetValue = (el, v) => {
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
    : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v); __ajaChanged(el); };
const __ajaClick = (el) => {
  if (el.scrollIntoView) el.scrollIntoView({block: 'center'});
  const o = {bubbles: true, cancelable: true, composed: true, view: window};
  el.dispatchEvent(new PointerEvent('pointerdown', o)); el.dispatchEvent(new MouseEvent('mousedown', o));
  if (el.focus) el.focus();
  el.dispatchEvent(new PointerEvent('pointerup', o)); el.dispatchEvent(new MouseEvent('mouseup', o));
  el.click(); };
const __ajaType = (el, text) => {
  if (el.focus) el.focus();
  if (!document.execCommand('insertText', false, text) && 'value' in el) __ajaSetValue(el, (el.value || '') + text); };
const __ajaFill = (el, v) => {
  if (el.focus) el.focus();
  if (el.isContentEditable) { document.execCommand('selectAll'); document.execCommand(v ? 'insertText' : 'delete', false, v); return; }
  if (el.select) el.select();
  const done = v ? document.execCommand('insertText', false, v) : document.execCommand('delete');
  if (!done || el.value !== v) __ajaSetValue(el, v); };
const __ajaKey = (el, k) => {
  el = el || document.activeElement || document.body;
  if (k === 'ControlOrMeta+A') { if (el.select) el.select(); else document.execCommand('selectAll'); return; }
  if (k === 'Backspace' || k === 'Delete') { if (!document.execCommand('delete') && el.select) { el.select(); document.execCommand('delete'); } return; }
  const codes = {Enter: 13, Escape: 27, Tab: 9, ArrowDown: 40, ArrowUp: 38};
  const o = {key: k, code: k, keyCode: codes[k] || 0, which: codes[k] || 0, bubbles: true, cancelable: true, composed: true};
  el.dispatchEvent(new KeyboardEvent('keydown', o)); el.dispatchEvent(new KeyboardEvent('keyup', o)); };
const __ajaCheck = (el, want) => {
  if (el.checked !== want) __ajaClick(el);
  if (el.checked !== want) throw new Error('Clicking the box did not change it'); };
"""


def _js(v) -> str:
    return "undefined" if v is None else json.dumps(v)


def _wrap(body: str) -> str:
    return ("(async () => {" + _PRELUDE + "try { return {v: await (async () => {" + body + "})()}; } "
            "catch (e) { return {__err: String((e && e.message) || e)}; } })()")


class _Keyboard:
    def __init__(self, page):
        self._p = page

    def press(self, key: str) -> None:
        self._p._run(f"__ajaKey(null, {_js(key)}); return null;")

    def type(self, text: str, delay: int = 0) -> None:
        self._p._run(f"__ajaType(document.activeElement || document.body, {_js(text)}); return null;")


class _Mouse:
    def __init__(self, page):
        self._p = page

    def click(self, x, y) -> None:
        self._p._run(f"const e = document.elementFromPoint({_js(x)}, {_js(y)}); "
                     "if (!e) throw new Error('Nothing at that point'); __ajaClick(e); return null;")


class _Context:
    def __init__(self, page):
        self.pages = [page]


class RemoteElement:
    """One match of query_selector_all, addressed by selector and position."""

    def __init__(self, page, selector: str, index: int):
        self._p, self._sel, self._i = page, selector, index

    def _el(self) -> str:
        return (f"const __e = document.querySelectorAll({_js(self._sel)})[{self._i}]; "
                "if (!__e) throw new Error('The element is gone');")

    def evaluate(self, js: str, arg=None):
        return self._p._run(self._el() + f" const __f = ({js}); return await __f(__e, {_js(arg)});")

    def get_attribute(self, name: str):
        return self._p._run(self._el() + f" return __e.getAttribute({_js(name)});")

    def check(self, timeout=None, force=False) -> None:
        self._p._run(self._el() + " __ajaCheck(__e, true); return null;")


class RemotePage:
    def __init__(self, bridge, tab: int):
        self._bridge = bridge
        self.tab = tab
        self._closed = False
        self.keyboard = _Keyboard(self)
        self.mouse = _Mouse(self)
        self.context = _Context(self)

    # ---- transport ----
    def _send(self, msg: dict, timeout: float = 60):
        reply = self._bridge.request(msg, timeout=timeout)
        if not reply.get("ok"):
            err = str(reply.get("error") or "The extension couldn't run that step")
            if any(c in err.lower() for c in _CLOSED):
                self._closed = True
            raise PageError(err)
        return reply.get("result")

    def _run(self, body: str):
        res = self._send({"op": "eval", "tab": self.tab, "code": _wrap(body)})
        if isinstance(res, dict) and "__err" in res:
            raise PageError(res["__err"])
        return res.get("v") if isinstance(res, dict) else res

    # ---- Page ----
    def evaluate(self, js: str, arg=None):
        return self._run(f"const __f = ({js}); return typeof __f === 'function' ? await __f({_js(arg)}) : await __f;")

    def eval_on_selector(self, selector: str, js: str, arg=None):
        return self._run(f"const __e = __ajaEl({_js(selector)}); const __f = ({js}); return await __f(__e, {_js(arg)});")

    @property
    def url(self) -> str:
        return self._run("return location.href;")

    def content(self) -> str:
        return self._run("return document.documentElement.outerHTML;")

    def is_closed(self) -> bool:
        return self._closed

    def fill(self, selector: str, value: str, timeout=None, force=False) -> None:
        self._run(f"__ajaFill(__ajaEl({_js(selector)}), {_js(value or '')}); return null;")

    def click(self, selector: str, timeout=None, force=False) -> None:
        self._run(f"__ajaClick(__ajaEl({_js(selector)})); return null;")

    def press(self, selector: str, key: str, timeout=None) -> None:
        self._run(f"const e = __ajaEl({_js(selector)}); if (e.focus) e.focus(); __ajaKey(e, {_js(key)}); return null;")

    def check(self, selector: str, timeout=None, force=False) -> None:
        self.set_checked(selector, True)

    def set_checked(self, selector: str, checked: bool, timeout=None, force=False) -> None:
        self._run(f"__ajaCheck(__ajaEl({_js(selector)}), {_js(bool(checked))}); return null;")

    def select_option(self, selector: str, value=None, label=None, timeout=None) -> None:
        by, want = ("label", label) if label is not None else ("value", value)
        self._run(f"const s = __ajaEl({_js(selector)}); const by = {_js(by)}, want = {_js(want)}; "
                  "const o = Array.from(s.options).find(o => by === 'label' ? o.text.replace(/\\s+/g, ' ').trim() === want "
                  ": o.value === want); "
                  "if (!o) throw new Error('No option ' + want); s.value = o.value; o.selected = true; __ajaChanged(s); "
                  "return null;")

    def input_value(self, selector: str, timeout=None) -> str:
        return self._run(f"return __ajaEl({_js(selector)}).value;")

    def query_selector_all(self, selector: str) -> list[RemoteElement]:
        n = self._run(f"return document.querySelectorAll({_js(selector)}).length;")
        return [RemoteElement(self, selector, i) for i in range(n or 0)]

    def set_input_files(self, selector: str, files, timeout=None) -> None:
        path = Path(str(files))
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._run(f"const el = __ajaEl({_js(selector)}); const bin = atob({_js(base64.b64encode(path.read_bytes()).decode())}); "
                  "const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); "
                  f"const dt = new DataTransfer(); dt.items.add(new File([u], {_js(path.name)}, {{type: {_js(mime)}}})); "
                  "el.files = dt.files; __ajaChanged(el); return null;")

    def wait_for_timeout(self, ms) -> None:
        time.sleep(ms / 1000)

    def bring_to_front(self) -> None:
        pass

    @property
    def frames(self) -> list:
        return [self]


class ExtSession:
    """Stands in for BrowserSession: there's no browser thread to hop to, so calls run where they're made."""

    def call(self, fn, timeout=90):
        return fn(None)
