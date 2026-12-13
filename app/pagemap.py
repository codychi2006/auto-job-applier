"""A map of one application page as a person sees it: its text in reading order, and every control a person could
use (including widgets the form scan doesn't know), each tagged data-aja-id="cN" so it can be filled by id.

The outline never holds what is typed in a text box: text-like controls only say "filled" or "empty". Password
boxes and buttons that aren't one choice of a question are left out.
"""
import hashlib
import re
from dataclasses import dataclass, field as dfield
from . import privacy

OUTLINE_MAX = 30000
CTRL = "\x00"  # a line that stands for a control: CTRL + its id

MAP_JS = r"""
() => {
  const clean = s => (s || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim();
  const shown = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const count = el => el.querySelectorAll('input:not([type=hidden]), select, textarea, [role=combobox], [role=radio], [role=checkbox], [contenteditable=true], button').length;
  let root = [...document.querySelectorAll('[role=dialog], dialog[open]')].find(d => shown(d) && count(d)) || null;
  if (!root) {
    const forms = [...document.querySelectorAll('form')].filter(shown).sort((a, b) => count(b) - count(a));
    // A <form> is the application only when it holds most of the page's controls (not a header search box).
    root = forms.length && count(forms[0]) && count(forms[0]) * 2 >= count(document.body) ? forms[0] : document.body;
  }
  // Ids: an element keeps its id across maps; new ones continue the numbering.
  // The counter only goes up (kept on <html>), so a box the site re-drew never gets an old box's id.
  // A site can clear that counter (Workday's single-page app does between pages): numbering then continues after the
  // highest id on the page, and a box carrying an id another element also carries gets a new one (a selector by id
  // finds the first of them).
  const docEl = document.documentElement;
  let next = Math.max(+(docEl.dataset.ajaNext || 0), ...[...document.querySelectorAll('[data-aja-id]')]
    .map(e => +(e.getAttribute('data-aja-id').slice(1)) + 1).filter(n => n > 0));
  const used = new Set();
  const tag = el => {
    const had = el.getAttribute('data-aja-id');
    if (!had || used.has(had) || document.querySelectorAll(`[data-aja-id="${had}"]`).length > 1) { el.setAttribute('data-aja-id', 'c' + (next++)); docEl.dataset.ajaNext = String(next); }
    used.add(el.getAttribute('data-aja-id'));
    return el.getAttribute('data-aja-id'); };
  const byIds = ids => clean((ids || '').split(' ').map(id => document.getElementById(id)).filter(Boolean).map(x => x.innerText).join(' '));
  const star = t => /\*/.test(t || '');
  const reqMark = l => !!l && (star(l.innerText) || ['::after', '::before'].some(p => /\*/.test(getComputedStyle(l, p).content || '')));
  // Inputs no person can see or reach (react-select's required-check box): not controls.
  const helper = el => {
    if (['radio', 'checkbox', 'file'].includes(el.type)) return false;
    if (el.getAttribute('aria-hidden') === 'true') return true;
    if (el.getAttribute('tabindex') !== '-1') return false;
    for (let n = el, d = 0; n && d < 4; n = n.parentElement, d++) if (getComputedStyle(n).opacity === '0') return true;
    return false;
  };
  const visible = el => el.type === 'file' || shown(el) || ((el.type === 'radio' || el.type === 'checkbox') &&
    (shown(el.closest('label')) || (el.id && shown(document.querySelector(`label[for="${CSS.escape(el.id)}"]`)))));
  // Text just before an element: what an unlabelled control asks.
  const near = el => {
    for (let n = el, d = 0; n && n !== root.parentElement && d < 4; n = n.parentElement, d++)
      for (let p = n.previousElementSibling; p; p = p.previousElementSibling) { const t = clean(p.innerText); if (t) return t.slice(0, 300); }
    return '';
  };
  const ownLabel = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l && clean(l.innerText)) return [clean(l.innerText), reqMark(l)]; }
    const wrap = el.closest('label');
    if (wrap && el.type !== 'radio' && el.type !== 'checkbox') { const c = wrap.cloneNode(true); c.querySelectorAll('input,select,textarea').forEach(x => x.remove()); if (clean(c.innerText)) return [clean(c.innerText), star(wrap.innerText)]; }
    const lb = byIds(el.getAttribute('aria-labelledby')); if (lb) return [lb, false];
    if (el.getAttribute('aria-label')) return [clean(el.getAttribute('aria-label')), false];
    return ['', false];
  };
  // The question's own text inside a group's box ("<p>Have you worked here?</p>" above its radios), not an option's.
  const innerTitle = g => {
    const skip = 'label, button, [role=radio], [role=option], [role=button], [role=checkbox], input, select, textarea, option';
    for (const el of g.querySelectorAll('*')) {
      if (el.matches(skip) || el.closest(skip) || !shown(el)) continue;
      const own = clean([...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' '));
      if (own) return [own.slice(0, 300), star([...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' '))];
    }
    return null;
  };
  const groupLabel = g => {
    const lg = g.querySelector('legend'); if (lg && clean(lg.innerText)) return [clean(lg.innerText), reqMark(lg)];
    const lb = byIds(g.getAttribute('aria-labelledby')); if (lb) return [lb, false];
    if (g.getAttribute('aria-label')) return [clean(g.getAttribute('aria-label')), false];
    const t = innerTitle(g); if (t) return t;
    return [near(g), false];
  };
  const twinLabel = el => {
    for (let n = el.parentElement, d = 0; n && d < 5; n = n.parentElement, d++) {
      if (n.querySelectorAll('button[aria-haspopup=listbox], [role=combobox]:not(input)').length > 1) return null;
      const s = n.querySelector('select[id]');
      const l = s && document.querySelector(`label[for="${CSS.escape(s.id)}"]`);
      if (l && clean(l.innerText)) return l;
    }
    return null;
  };
  const optText = el => clean(((el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest('label') || {}).innerText || el.getAttribute('aria-label') || el.value || el.innerText);
  const chip = el => { const box = el.closest('[data-automation-id="multiSelectContainer"], [data-automation-id^="formField"]');
    const items = box ? [...box.querySelectorAll('[data-automation-id=selectedItem]')] : [];
    return items.map(x => clean(x.innerText)).filter(Boolean).join('; '); };
  // A choice holding a digit ("2028", "3+") is never a placeholder, though stripping non-letters would empty it.
  const blank = {test: t => !/\d/.test(String(t || '')) && /^(select( an?)?( one| option)?|choose( one)?|please (select|choose)( one)?|)$/i.test(String(t || '').replace(/[^a-z ]/gi, ' ').replace(/\s+/g, ' ').trim())};  // no choice yet ("Select...", "–Select–", "-- Choose --")
  const common = els => { let a = els[0].parentElement; while (a && !els.every(e => a.contains(e))) a = a.parentElement; return a; };

  const controls = []; const owner = new Map();  // element -> control id: its subtree is the control's
  const add = (el, c) => { c.id = tag(el); controls.push(c); owner.set(el, c.id); };
  const inRoot = el => root.contains(el);
  const taken = el => { for (const e of owner.keys()) if (e === el || e.contains(el)) return true; return false; };

  // Groups first: native radios by name, ARIA radio groups, checkbox groups, choice-button rows.
  const seenName = new Set();
  for (const r of root.querySelectorAll('input[type=radio]')) {
    if (!r.name || seenName.has(r.name) || r.disabled || !visible(r)) continue; seenName.add(r.name);
    const rs = [...document.querySelectorAll(`input[type=radio][name="${CSS.escape(r.name)}"]`)].filter(inRoot);
    const box = r.closest('fieldset, [role=radiogroup]') || (rs.length > 1 ? common(rs) : r.parentElement);
    const [label, rq] = groupLabel(box);
    const on = rs.find(x => x.checked);
    add(box, {kind: 'radio_group', label, options: rs.map(optText), required: rq || rs.some(x => x.required) || box.getAttribute('aria-required') === 'true',
              state: on ? optText(on) : '', filled: !!on});
  }
  for (const g of root.querySelectorAll('[role=radiogroup]')) {
    if (taken(g) || !shown(g)) continue;
    const rs = [...g.querySelectorAll('[role=radio]')].filter(shown);
    if (!rs.length) continue;
    const [label, rq] = groupLabel(g);
    const on = rs.find(x => x.getAttribute('aria-checked') === 'true');
    add(g, {kind: 'radio_group', label, options: rs.map(x => clean(x.innerText || x.getAttribute('aria-label'))),
            required: rq || g.getAttribute('aria-required') === 'true', state: on ? clean(on.innerText || on.getAttribute('aria-label')) : '', filled: !!on});
  }
  for (const g of [...root.querySelectorAll('fieldset, [role=group]')].reverse()) {
    if (taken(g) || !shown(g)) continue;
    const ctrls = [...g.querySelectorAll('input:not([type=hidden]), select, textarea')];
    const boxes = ctrls.filter(c => c.type === 'checkbox');
    if (boxes.length < 2 || boxes.length !== ctrls.length) continue;
    const [label, rq] = groupLabel(g);
    const on = boxes.filter(c => c.checked);
    add(g, {kind: 'checkbox_group', label, options: boxes.map(optText), required: rq || boxes.some(c => c.required),
            state: on.map(optText).join('; '), filled: on.length > 0});
  }
  const rows = new Set();
  for (const b of root.querySelectorAll('button[aria-pressed], [role=button][aria-pressed]')) {
    const box = b.parentElement;
    if (!box || rows.has(box) || taken(box)) continue; rows.add(box);
    const opts = [...box.children].filter(x => x.matches('button[aria-pressed], [role=button][aria-pressed]') && shown(x));
    const texts = opts.map(x => clean(x.innerText || x.getAttribute('aria-label')));
    if (opts.length < 2 || opts.length > 6 || texts.some(t => !t || t.length > 40 || /submit|apply|send/i.test(t))) continue;
    const [label] = groupLabel(box);
    const on = opts.find(x => x.getAttribute('aria-pressed') === 'true');
    add(box, {kind: 'buttons', label, options: texts, required: false, state: on ? clean(on.innerText) : '', filled: !!on});
  }
  // Plain choice buttons (Ashby draws Yes / No as ordinary buttons with no pressed state): 2-6 short buttons that
  // are the only children of their box, under a question's text, and none of them a form action.
  const action = /submit|apply|send|finish|complete|next|back|previous|continue|add|remove|delete|upload|cancel|save|edit|close|clear/i;
  for (const b of root.querySelectorAll('button[type=button], [role=button]:not(button)')) {
    const box = b.parentElement;
    if (!box || rows.has(box) || taken(box)) continue; rows.add(box);
    const kids = [...box.children].filter(shown);
    const opts = kids.filter(x => x.matches('button, [role=button]'));
    const texts = opts.map(x => clean(x.innerText || x.getAttribute('aria-label')));
    if (opts.length < 2 || opts.length > 6 || opts.length !== kids.length) continue;
    if (texts.some(t => !t || t.length > 30 || action.test(t))) continue;
    const [label] = groupLabel(box);
    if (!label) continue;
    add(box, {kind: 'buttons', label, options: texts, required: false, state: '', filled: false});
  }
  // Single controls.
  const singles = 'input, select, textarea, [contenteditable=true], [role=combobox], button[aria-haspopup=listbox], [role=checkbox], [role=switch], [role=textbox], [role=spinbutton]';
  for (const el of root.querySelectorAll(singles)) {
    if (taken(el)) continue;
    const isInput = ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName);
    const type = el.tagName === 'INPUT' ? (el.type || 'text').toLowerCase() : el.tagName.toLowerCase();
    if (isInput && ['hidden', 'submit', 'button', 'image', 'reset', 'password', 'radio'].includes(type)) continue;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true' || (isInput ? !visible(el) : !shown(el)) || (isInput && helper(el))) continue;
    if (!isInput && el.querySelector('input, textarea, [contenteditable=true]')) continue;  // its inner box is the control
    if (el.isContentEditable && el.parentElement && el.parentElement.isContentEditable) continue;
    let [label, rq] = ownLabel(el);
    if (el.tagName === 'BUTTON' && !(el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`))) {
      const tw = twinLabel(el);  // BambooHR: the label belongs to a hidden <select> beside the button
      if (tw) [label, rq] = [clean(tw.innerText), reqMark(tw)];
      else { const t = clean(el.innerText);  // an aria-label ending with the current choice ("State –Select–")
        if (t && label.length > t.length && label.endsWith(t)) label = clean(label.slice(0, -t.length)); }
    }
    const box = type === 'checkbox' || el.getAttribute('role') === 'checkbox' || el.getAttribute('role') === 'switch';
    if (!label && box) label = optText(el);  // its own wrapping label, before the text of the question above it
    if (!label) label = clean(el.placeholder) || near(el);
    const required = rq || el.required || el.getAttribute('aria-required') === 'true';
    let c;
    const role = el.getAttribute('role');
    if (type === 'select') {
      const o = el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
      const st = o && el.value !== '' && !blank.test(clean(o.text)) ? clean(o.text) : '';
      c = {kind: 'select', options: [...el.options].filter(o => o.value !== '' && !blank.test(clean(o.text))).map(o => clean(o.text)), state: st, filled: !!st};
    } else if (box) {
      const on = isInput ? el.checked : el.getAttribute('aria-checked') === 'true';
      c = {kind: 'checkbox', options: [], state: on ? 'checked' : '', filled: on};
    } else if (chip(el)) {  // Workday search box already answered: the chip is the answer, never retyped
      c = {kind: 'combobox', options: [], state: chip(el), filled: true};
    } else if (role === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' || el.getAttribute('data-automation-id') === 'searchBox') {
      // A typed search box can hold what was typed (an address): only filled / empty, never its text.
      const st = isInput ? '' : (blank.test(clean(el.innerText)) ? '' : clean(el.innerText));
      c = {kind: 'combobox', options: [], state: st, filled: isInput ? !!el.value : !!st};
    } else if (el.tagName === 'BUTTON') {
      const st = blank.test(clean(el.innerText)) ? '' : clean(el.innerText);
      c = {kind: 'listbox', options: [], state: st, filled: !!st};
    } else if (type === 'file') {
      c = {kind: 'file', options: [], state: '', filled: !!(el.files && el.files.length)};
    } else if (!isInput) {
      c = {kind: el.isContentEditable ? 'editable' : 'text', options: [], state: '', filled: !!clean(el.innerText)};
    } else {
      const kind = type === 'textarea' ? 'textarea' : ['date', 'month'].includes(type) ? 'date' : type === 'number' ? 'number' : 'text';
      c = {kind, options: [], state: '', filled: !!el.value};
    }
    c.label = label; c.required = required;
    add(el, c);
  }
  // Reading order: walk the root; a control stands in for its whole subtree.
  const lines = [];
  const walk = el => {
    if (owner.has(el)) { lines.push('\u0000' + owner.get(el)); return; }
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'OPTION'].includes(el.tagName) || !shown(el)) return;
    if (el.tagName === 'BUTTON' || el.getAttribute('role') === 'button' || (el.tagName === 'INPUT' && ['submit', 'button'].includes(el.type))) {
      const t = clean(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label')));
      if (t) lines.push('(button) ' + t.slice(0, 60)); return;
    }
    const own = clean([...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' '));
    if (own) lines.push(own.slice(0, 300));
    for (const ch of el.children) walk(ch);
  };
  walk(root);
  return {lines, controls, host: location.host};
}
"""

LINK_JS = r"""
(sels) => {
  const find = s => {
    try {
      const m = s.match(/^(.*) >> nth=(\d+)$/);
      if (m) return document.querySelectorAll(m[1])[+m[2]] || null;
      return document.querySelector(s);
    } catch (e) { return null; }
  };
  const tagged = [...document.querySelectorAll('[data-aja-id]')];
  const out = {};
  for (const s of sels) {
    const el = find(s); if (!el) continue;
    const hit = tagged.find(t => t === el) || tagged.find(t => t.contains(el)) || tagged.find(t => el.contains(t));
    if (hit) out[s] = hit.getAttribute('data-aja-id');
  }
  return out;
}
"""


@dataclass
class MapControl:
    id: str
    kind: str      # text | textarea | select | radio_group | checkbox | checkbox_group | combobox | listbox | buttons
    label: str     #   | date | number | editable | file
    options: list = dfield(default_factory=list)
    required: bool = False
    state: str = ""     # chosen option(s) of a choice control; "" for text-like ones (their text is never read)
    filled: bool = False


@dataclass
class PageMap:
    lines: list            # text lines; a control's place is CTRL + its id
    controls: dict         # id -> MapControl, in page order
    sig: str
    cut: bool = False      # the outline was longer than OUTLINE_MAX and was cut

    def control_line(self, c: MapControl, note: str = "") -> str:
        out = f'[{c.id}] {c.kind} "{c.label}"'
        if c.options:
            out += " choices: " + " | ".join(c.options)
        elif c.kind in ("combobox", "listbox"):
            out += " (opens a list)"
        if c.state and not privacy.sensitive(c.label):  # a demographic answer shows only as filled
            out += f" (now: {c.state})"
        elif c.kind != "file":
            out += " filled" if c.filled else " empty"
        if c.required:
            out += " [required]"
        return out + (f" {note}" if note else "")

    def outline(self, notes: dict | None = None) -> str:
        notes = notes or {}
        out, size = [], 0
        for line in self.lines:
            if line.startswith(CTRL):
                c = self.controls.get(line[1:])
                if c is None:
                    continue
                line = self.control_line(c, notes.get(c.id, ""))
            if size + len(line) + 1 > OUTLINE_MAX:
                self.cut = True
                break
            out.append(line)
            size += len(line) + 1
        return "\n".join(out)


# Bumped when what Claude is told about a page changes, so pages read under the old instructions are read again
# (2: optional questions are no longer skipped as "not a question"; 3: Claude can ask you an optional one;
# 4: number-only dropdowns show their choices, a lone checkbox shows its own label, choice controls need a choice).
READ_VERSION = 4


def _sig(host: str, lines: list, controls: dict) -> str:
    """The page's questions (host, then each control's kind, label, choices and required flag, in page order).
    Other text (the job title, help text, an uploaded file's name) is left out, so the same form for another job
    is the same page; a new question changes it."""
    parts = [host]
    for line in lines:
        c = controls.get(line[1:]) if line.startswith(CTRL) else None
        if c:
            parts.append(f"{c.kind}|{c.label}|{'|'.join(c.options)}|{'req' if c.required else ''}")
    text = re.sub(r"\d+", "", "\n".join(parts).lower())
    if READ_VERSION > 1:  # after the numbers are taken out of the page's text
        text += f"\nread-v{READ_VERSION}"
    return hashlib.sha1(text.encode()).hexdigest()[:20]


def from_raw(raw: dict) -> PageMap:
    controls = {}
    for c in raw.get("controls") or []:
        controls[c["id"]] = MapControl(id=c["id"], kind=c["kind"], label=c.get("label") or "", options=list(c.get("options") or []),
                                       required=bool(c.get("required")), state=c.get("state") or "", filled=bool(c.get("filled")))
    lines = list(raw.get("lines") or [])
    return PageMap(lines=lines, controls=controls, sig=_sig(raw.get("host") or "", lines, controls))


def page_map(page) -> PageMap:
    return from_raw(page.evaluate(MAP_JS))


def link_fields(page, fields) -> dict:
    """Scanned field selector -> the id of the map control it belongs to."""
    sels = [f.selector for f in fields]
    return page.evaluate(LINK_JS, sels) if sels else {}


_TYPES = {"radio_group": "buttons", "editable": "textarea", "number": "text"}


def field_for(c: MapControl):
    """A form Field for a map control, filled through filler's usual setters."""
    from .filler import Field
    return Field(selector=f'[data-aja-id="{c.id}"]', label=c.label, field_type=_TYPES.get(c.kind, c.kind),
                 required=c.required, options=list(c.options), labelled=bool(c.label), value=c.state, context=c.label)
