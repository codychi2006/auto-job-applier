"""Assisted application filler.

Opens the application in a visible browser, fills what it knows, uploads files, highlights drafted
writing answers, and stops. It never clicks a submit/apply button: C reviews and submits.
"""
import queue
import json
import re
import shutil
import threading
from urllib.parse import urlsplit
from concurrent.futures import Future
from dataclasses import dataclass, field as dfield
from pathlib import Path

from . import fieldfix, privacy
from .config import data_dir
from .sources.base import is_blocked, says_blocked, says_closed


PROFILE_MAP: dict[str, list[str]] = {
    "_country": [r"^country", r"country of residence"],
    "_state": [r"^state\b", r"^province", r"state/province", r"^region$"],
    "_city": [r"^city"],
    "first_name": [r"^first\s*name", r"^given name", r"^preferred first name"],
    "last_name": [r"^last\s*name", r"^family name", r"^surname"],
    "_full_name": [r"^full\s*name", r"^(your )?name$", r"^legal name"],
    "email": [r"e-?mail"],
    "phone": [r"^(?!.*(extension|\bext\b|code|type|device)).*(phone|mobile)"],  # not "Phone Extension", "Country Phone Code"
    "linkedin": [r"linkedin"],
    "github": [r"github"],
    "website": [r"website", r"portfolio", r"personal (site|url)"],
    "location": [r"^(current )?location", r"where are you (based|located)"],
    "school": [r"^school", r"university", r"college", r"institution"],
    "degree": [r"^degree"],
    "major": [r"major", r"discipline", r"field of study"],
    "grad_date": [r"graduation", r"grad(uation)? date"],
    "gpa": [r"\bgpa\b"],
}
_RESUME = re.compile(r"resume|r[ée]sum[ée]|\bcv\b", re.I)
_COVER = re.compile(r"cover", re.I)

SCAN_JS = r"""
(root) => {
  const base = (root && document.querySelector(root)) || document;
  const clean = s => (s || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim();
  const shown = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  // Custom-styled radios/checkboxes are often hidden inputs with a visible label drawn in their place.
  const visible = el => el.type === 'file' || shown(el) || ((el.type === 'radio' || el.type === 'checkbox') &&
    (shown(el.closest('label')) || (el.id && shown(document.querySelector(`label[for="${CSS.escape(el.id)}"]`)))));
  const own = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return clean(l.innerText); }
    const wrap = el.closest('label');
    if (wrap && el.type !== 'radio') { const c = wrap.cloneNode(true); c.querySelectorAll('input,select,textarea').forEach(x => x.remove()); return clean(c.innerText); }
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(id => document.getElementById(id)).filter(Boolean).map(x => x.innerText).join(' '); if (t) return clean(t); }
    return '';
  };
  // A counter id (FabricTextField-73, input-12, React's :r5:) changes when the site draws the box again (BambooHR
  // redraws its address boxes once the country list loads): a name that only this box has is kept instead.
  const counterId = id => /[-_:]\d+:?$|^:r/.test(id);
  const byName = el => el.name && document.querySelectorAll(`${el.tagName}[name="${CSS.escape(el.name)}"]`).length === 1
    ? `${el.tagName.toLowerCase()}[name="${el.name.replace(/"/g, '\\"')}"]` : '';
  const sel = el => {
    if (el.id && counterId(el.id) && byName(el)) return byName(el);
    if (el.id) return '#' + CSS.escape(el.id);
    const aid = el.getAttribute('data-automation-id');
    if (aid && document.querySelectorAll(`[data-automation-id="${CSS.escape(aid)}"]`).length === 1) return `[data-automation-id="${aid}"]`;
    if (el.name) return `${el.tagName.toLowerCase()}[name="${el.name.replace(/"/g, '\\"')}"]`;
    const all = Array.from(document.querySelectorAll(el.tagName));
    return `${el.tagName.toLowerCase()} >> nth=${all.indexOf(el)}`;
  };
  // Label for custom widgets: label[for], the surrounding form field's label (Workday), aria-labelledby, aria-label.
  const strip = t => clean((t || '').replace(/select one|required|please select/ig, ''));
  // Required: an asterisk in the text, a "required" class, or an asterisk the stylesheet draws (Ashby).
  const star = t => /\*/.test(t || '');
  const reqLabel = l => !!l && (star(l.innerText) || /(^|[\s_-])required/i.test(typeof l.className === 'string' ? l.className : '') ||
    ['::after', '::before'].some(p => /\*/.test(getComputedStyle(l, p).content || '')));
  // The block holding one question: Workday's formField, common class names, Ashby's field entry.
  const fieldBox = el => el.closest('[data-automation-id^="formField"], .field, .form-group, .application-question, [data-field-path], [class*="field-entry"], [class*="fieldEntry"]');
  // A group's question title when it has no legend: a label in it that isn't one of its options' labels.
  const titleOf = g => g && ([...g.querySelectorAll('label')].find(l => !(l.control && g.contains(l.control)) && !l.querySelector('input')) || null);
  const fieldLabel = el => {
    const box = fieldBox(el);
    const l = box && (box.querySelector('legend') || titleOf(box) || box.querySelector('label'));
    return l ? strip(l.innerText) : '';
  };
  // BambooHR: the button's label is on a hidden <select> beside it (label for="fab-select69": "State *").
  const twinLabel = el => {
    for (let n = el.parentElement, d = 0; n && d < 5; n = n.parentElement, d++) {
      if (n.querySelectorAll('button[aria-haspopup=listbox], [role=combobox]:not(input)').length > 1) return null;
      const s = n.querySelector('select[id]');
      const l = s && document.querySelector(`label[for="${CSS.escape(s.id)}"]`);
      if (l && clean(l.innerText)) return l;
    }
    return null;
  };
  // An aria-label often ends with the current choice ("State –Select–", "Country United States"): not the question.
  const lessText = el => { const a = clean(el.getAttribute('aria-label')), t = clean(el.innerText);
    return t && a.length > t.length && a.endsWith(t) ? a.slice(0, -t.length) : a; };
  const dropLabel = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return strip(l.innerText); }
    const tw = twinLabel(el); if (tw) return strip(tw.innerText);
    const f = fieldLabel(el); if (f) return f;
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(id => document.getElementById(id)).filter(x => x && x !== el).map(x => x.innerText).join(' '); if (strip(t)) return strip(t); }
    return strip(lessText(el));
  };
  const dropReq = el => /required/i.test(el.getAttribute('aria-label') || '') || reqLabel(twinLabel(el)) || (() => {
    const box = fieldBox(el);
    return reqLabel(box && (box.querySelector('legend') || titleOf(box) || box.querySelector('label')));
  })();
  // Required: the HTML attribute, aria-required (Workday), or a required mark on its label (see reqLabel).
  const marked = el => {
    if (el.required || el.getAttribute('aria-required') === 'true') return true;
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (reqLabel(l)) return true; }
    const wrap = el.closest('label'); if (wrap && star(wrap.innerText)) return true;
    const lb = el.getAttribute('aria-labelledby');
    if (lb && lb.split(' ').some(id => { const x = document.getElementById(id); return x && star(x.innerText); })) return true;
    const grp = el.closest('fieldset, [role=group], [role=radiogroup]');
    if (grp && grp.getAttribute('aria-required') === 'true') return true;
    return false;
  };
  // Text just before an unlabelled field ("Please feel free to write in your GPA below"): what it asks for.
  const near = el => {
    for (let n = el, d = 0; n && d < 4; n = n.parentElement, d++)
      for (let p = n.previousElementSibling; p; p = p.previousElementSibling) { const t = clean(p.innerText); if (t) return t.slice(0, 300); }
    return '';
  };
  // Inputs no person can see or reach: hidden from screen readers, or invisible and skipped by Tab.
  const helper = el => {
    if (['radio', 'checkbox', 'file', 'hidden'].includes(el.type)) return false;  // styled boxes hide their real input
    if (el.getAttribute('aria-hidden') === 'true') return true;
    if (el.getAttribute('tabindex') !== '-1') return false;
    for (let n = el, d = 0; n && d < 4; n = n.parentElement, d++) if (getComputedStyle(n).opacity === '0') return true;
    return false;
  };
  const sec = el => (el.closest('[data-aja-section]') || {dataset: {}}).dataset.ajaSection || '';  // inside Education / Work Experience
  const blank = {test: t => /^(select( an?)?( one| option)?|choose( one)?|please (select|choose)( one)?|)$/i.test(String(t || '').replace(/[^a-z ]/gi, ' ').replace(/\s+/g, ' ').trim())};  // no choice yet ("Select...", "–Select–", "-- Choose --")
  const out = []; const seenRadio = new Set(); const grouped = new Set(); const seenDate = new Set();
  // Checkbox groups: one question (the legend) whose answers are its ticked boxes. A fieldset / group holding only
  // checkboxes, 2 or more (Workday's "-CheckboxGroup" draws its options in a virtual list, so 1 drawn is enough).
  const boxLabel = c => clean(((c.id && document.querySelector(`label[for="${CSS.escape(c.id)}"]`)) || c.closest('label') || {}).innerText || c.getAttribute('aria-label') || c.value);
  const groupHead = g => {
    const lg = g.querySelector('legend'); if (lg) return clean(lg.innerText);
    const lb = g.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(id => document.getElementById(id)).filter(Boolean).map(x => x.innerText).join(' '); if (clean(t)) return clean(t); }
    const t = titleOf(g); if (t && clean(t.innerText)) return clean(t.innerText);
    return clean(g.getAttribute('aria-label'));
  };
  const groups = Array.from(base.querySelectorAll('fieldset, [role=group]')).reverse();  // innermost first
  for (const g of groups) {
    const ctrls = Array.from(g.querySelectorAll('input:not([type=hidden]), select, textarea'));
    const boxes = ctrls.filter(c => c.type === 'checkbox');
    const wd = /-CheckboxGroup$/.test(g.getAttribute('data-automation-id') || '');
    if (!boxes.length || boxes.length !== ctrls.length || (boxes.length < 2 && !wd) || boxes.some(c => grouped.has(c))) continue;
    const head = groupHead(g);
    if (!head || !shown(g)) continue;
    boxes.forEach(c => grouped.add(c));
    out.push({selector: sel(g), label: head, field_type: 'checkbox_group', labelled: true, section: sec(boxes[0]),
              required: g.getAttribute('aria-required') === 'true' || reqLabel(g.querySelector('legend') || titleOf(g)) || boxes.some(marked),
              options: boxes.map(boxLabel), value: boxes.filter(c => c.checked).map(boxLabel).join('; ')});
  }
  // Workday's date box: separate Day / Month / Year sections (in the site's order) make one date question.
  const DATE_PART = /^dateSection(Day|Month|Year)-input$/;
  for (const el of base.querySelectorAll('input, select, textarea')) {
    const type = el.tagName === 'INPUT' ? (el.type || 'text').toLowerCase() : el.tagName.toLowerCase();
    if (helper(el)) continue;  // react-select's invisible required-check input and the like: not a question
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type) || el.disabled || !visible(el)) continue;
    if (grouped.has(el)) continue;
    if (DATE_PART.test(el.getAttribute('data-automation-id') || '')) {
      const wrap = el.closest('[data-automation-id="dateInputWrapper"]') || el.parentElement;
      if (seenDate.has(wrap)) continue; seenDate.add(wrap);
      const parts = Array.from(wrap.querySelectorAll('input')).filter(x => DATE_PART.test(x.getAttribute('data-automation-id') || ''));
      const lf = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      const fs = el.closest('fieldset'); const lg = fs && fs.querySelector('legend');
      const human = (lf && strip(lf.innerText)) || fieldLabel(el) || (lg && strip(lg.innerText)) || '';
      const full = parts.every(x => x.value);
      out.push({selector: sel(el), label: human || 'Date', field_type: 'date_parts', labelled: !!human, section: sec(el),
                parts: parts.map(x => x.getAttribute('data-automation-id')[11]).join(''),
                required: parts.some(marked) || dropReq(el) || !!(lf && star(lf.innerText)),
                options: [], value: full ? parts.map(x => x.value).join('/') : ''});
      continue;
    }
    if (type === 'radio') {
      if (seenRadio.has(el.name)) continue; seenRadio.add(el.name);
      const group = Array.from(document.querySelectorAll(`input[type=radio][name="${el.name}"]`));
      const fs = el.closest('fieldset, [role=radiogroup]');
      const head = (fs && (fs.querySelector('legend') || titleOf(fs))) || titleOf(fieldBox(el));
      const lb = fs && fs.getAttribute('aria-labelledby');
      const named = lb ? clean(lb.split(' ').map(id => document.getElementById(id)).filter(Boolean).map(x => x.innerText).join(' ')) : '';
      const title = (head && clean(head.innerText)) || named || clean(fs && fs.getAttribute('aria-label'));
      out.push({selector: `input[type=radio][name="${el.name}"]`, label: title || el.name,
                field_type: 'radio', required: group.some(marked) || reqLabel(head) || (!!fs && fs.getAttribute('aria-required') === 'true'), labelled: !!title, section: sec(el),
                value: (() => { const c = group.find(r => r.checked); return c ? clean((c.closest('label') || {}).innerText || c.value) : ''; })(),
                options: group.map(r => clean((r.closest('label') || (r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) || {}).innerText || r.value))});
      continue;
    }
    let human = own(el) || fieldLabel(el) || clean(el.placeholder);
    if (type === 'file') {  // Workday: a generic "Upload a file" box under a "Resume/CV" heading
      const g = el.closest('[role=group][aria-labelledby]');
      const gh = g && document.getElementById(g.getAttribute('aria-labelledby'));
      const head = gh ? clean(gh.innerText) : '';
      if (/r[ée]sum[ée]|\bcv\b|cover letter/i.test(head) && !/r[ée]sum[ée]|\bcv\b|cover/i.test(human)) human = head + (human ? ': ' + human : '');
    }
    const label = human || clean(el.name);
    const searchy = el.getAttribute('data-automation-id') === 'searchBox' ||
      !!el.closest('[data-automation-id="multiSelectContainer"], [data-automation-id="multiselectInputContainer"], [data-uxi-widget-type="multiselect"]');
    if (type !== 'select' && (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' || searchy)) {
      const box = el.closest('[data-automation-id^="formField"], [data-automation-id="multiSelectContainer"]');
      if (searchy && box && box.querySelector('[data-automation-id=selectedItem]')) continue;  // already answered (Workday chip): never retype
      out.push({selector: sel(el), label, field_type: 'combobox', required: marked(el) || dropReq(el), options: [], labelled: !!human, section: sec(el),
                value: searchy ? '' : (el.value || '')});
      continue;  // type-to-search box (react-select, Workday prompts): options show up once it's opened
    }
    const options = type === 'select' ? Array.from(el.options).filter(o => o.value !== '' && !/^(--|select)/i.test(o.text.trim())).map(o => clean(o.text)) : [];
    const value = type === 'select' ? (el.selectedIndex >= 0 && el.value !== '' && !blank.test(clean(el.options[el.selectedIndex].text)) ? clean(el.options[el.selectedIndex].text) : '') :
      type === 'checkbox' ? '' :
      type === 'file' ? (() => { const c = el.closest('[data-automation-id="attachments-FileUpload"], [data-automation-id^="formField"]');  // already uploaded
        return c ? Array.from(c.querySelectorAll('[data-automation-id="file-upload-item-name"]')).map(x => clean(x.innerText)).join(', ') : ''; })() :
      (el.value || '');
    out.push({selector: sel(el), label, field_type: type, required: marked(el), options, labelled: !!human, section: sec(el), value,
              context: human ? '' : near(el)});
  }
  // Custom dropdowns: a button that opens a listbox (Workday's "Select One"), or a non-input combobox.
  for (const el of base.querySelectorAll('button[aria-haspopup=listbox], [role=combobox]:not(input)')) {
    if (!visible(el) || el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
    if (el.querySelector('input')) continue;  // the input inside was scanned above
    const human = dropLabel(el);
    out.push({selector: sel(el), label: human || 'Choose one', field_type: 'listbox', required: marked(el) || dropReq(el),
              options: [], labelled: !!human, section: sec(el), value: blank.test(clean(el.innerText)) ? '' : clean(el.innerText)});
  }
  // Choice buttons (Ashby's Yes / No): 2-6 short toggle buttons side by side make one question, titled by their
  // field's label. Filled by clicking the button with the answer's text (field type "buttons").
  const seenPair = new Set();
  for (const b of base.querySelectorAll('button[aria-pressed], [role=button][aria-pressed]')) {
    const box = b.parentElement;
    if (!box || seenPair.has(box)) continue; seenPair.add(box);
    const opts = [...box.children].filter(x => x.matches('button[aria-pressed], [role=button][aria-pressed]') && shown(x));
    const texts = opts.map(x => clean(x.innerText || x.getAttribute('aria-label')));
    if (opts.length < 2 || opts.length > 6 || texts.some(t => !t || t.length > 40 || /submit|apply|send/i.test(t))) continue;
    const fb = fieldBox(box);
    const head = fb && (fb.querySelector('legend') || titleOf(fb));
    const human = head ? strip(head.innerText) : '';
    if (!human) continue;  // a toolbar or a toggle that isn't a question
    const pressed = opts.find(x => x.getAttribute('aria-pressed') === 'true');
    out.push({selector: sel(box), label: human, field_type: 'buttons', required: reqLabel(head), labelled: true,
              section: sec(box), options: texts, value: pressed ? clean(pressed.innerText) : '', context: human});
  }
  // The buttons' own state box (a checkbox beside them) is the same question, not a second one.
  const owned = f => { if (f.field_type === 'buttons') return false;
    try { const e = document.querySelector(f.selector); return !!e && [...seenPair].some(b => out.some(o => o.field_type === 'buttons' && o.selector === sel(b)) && b.contains(e)); }
    catch (e) { return false; } };
  return out.filter(f => !owned(f));
}
"""


@dataclass
class Field:
    selector: str
    label: str
    field_type: str
    required: bool = False
    options: list[str] = dfield(default_factory=list)
    labelled: bool = True   # False when the only "label" is the HTML name attribute
    section: str = ""       # "education" / "work": filled from the library by sections.py, never asked
    value: str = ""         # what the site already shows (Autofill with Resume, an earlier attempt): left as is
    context: str = ""       # text just before a field with no label of its own: what it asks for
    parts: str = ""         # date_parts: the date box's sections in the site's order, e.g. "DMY", "MY"


@dataclass
class PlanQuestion:
    field: Field
    lookup: object  # answers.Lookup
    no_memory: bool = False  # unlabelled field: never saved or auto-filled
    ask: str = ""            # the plain question Claude made of an odd label (shown on Review, saved under)
    fitted_from: str | None = None  # the saved answer, when it was fitted onto one of this form's choices
    not_question: bool = False  # Claude: placeholder/helper text, nothing to answer (left off Review)
    ask_you: bool = False  # Claude: an optional question you'd want to answer and it can't (Desired Pay): page waits
    answer_type: str = ""    # Claude: yes_no | choice | search | date | number | text | writing ("" unknown)
    from_profile: bool = False  # the answer is a Profile value fitted onto this form's choices: filled, never saved
    refs: list = dfield(default_factory=list)  # readpage.RuleRef: the rules behind this answer
    from_read: bool = False  # found by Claude's page read (the scan missed it)
    guess_note: str = ""     # Claude's guess: what it assumed (shown on Review, page waits)
    claude_note: str = ""    # Claude disagrees with your answer: "Claude thinks: ..." (page waits)
    claude_better: str = ""  # the answer Claude would give instead (Review's "Use Claude's answer")
    changed_rule: str = ""   # Claude changed a rule it made for this question: why
    draft: bool = False      # an essay question: the run drafts it with Claude

    @property
    def text(self) -> str:
        return self.ask or self.field.label


@dataclass
class FillPlan:
    known: dict = dfield(default_factory=dict)          # selector -> value
    known_fields: list = dfield(default_factory=list)   # Field
    questions: list = dfield(default_factory=list)      # PlanQuestion
    resume_selector: str | None = None
    cover_selector: str | None = None
    cover_required: bool = False                        # the site requires the cover letter upload
    manual: bool = False
    already: list = dfield(default_factory=list)        # Field already answered on the site: skipped


# The open dialog (LinkedIn Easy Apply, Handshake apply modal) that holds form fields, if any.
ROOT_JS = r"""
() => {
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  document.querySelectorAll('[data-aja-root]').forEach(e => e.removeAttribute('data-aja-root'));
  for (const d of document.querySelectorAll('[role=dialog], dialog[open]')) {
    if (visible(d) && d.querySelector('input:not([type=hidden]), select, textarea')) {
      d.setAttribute('data-aja-root', '1');
      return '[data-aja-root]';
    }
  }
  return null;
}
"""


CHOICE_TYPES = ("select", "radio", "checkbox", "listbox", "combobox", "checkbox_group", "buttons")
MULTI_SEP = "; "  # a checkbox group's answer: its ticked options joined
DROPDOWNS = ("listbox", "combobox")

OPTIONS_JS = r"""
() => {
  // The open dropdown's choices. "parent" marks a choice that opens more choices (Workday's "How did you hear
  // about us?": Job Board > LinkedIn), going by the usual hints for a sub-menu.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const parentHint = el => {
    if (['true', 'listbox', 'menu'].includes(el.getAttribute('aria-haspopup')) || el.hasAttribute('aria-expanded')) return true;
    for (const a of el.getAttributeNames()) if (/children|haschild|submenu/i.test(a) && el.getAttribute(a) !== 'false') return true;
    return !!el.querySelector('[aria-haspopup="true"], [data-automation-id*="chevron" i], [data-automation-id*="arrow" i], [class*="chevron" i], [class*="submenu" i]');
  };
  document.querySelectorAll('[data-aja-opt]').forEach(e => e.removeAttribute('data-aja-opt'));
  const out = [];
  for (const el of document.querySelectorAll('[role=option], [role=menuitem], [data-automation-id=promptOption]')) {
    if (!visible(el) || el.getAttribute('aria-disabled') === 'true') continue;
    if (el.closest('[data-automation-id=selectedItemList], [data-automation-id=selectedItem]')) continue;  // a saved answer's chip, not a choice
    if (el.parentElement && el.parentElement.closest('[data-aja-opt]')) continue;  // nested inside one already listed
    const t = clean(el.getAttribute('data-automation-label') || el.innerText || el.getAttribute('aria-label'));
    if (!t || /^(select one|no items|no options|loading|back)\b/i.test(t)) continue;
    el.setAttribute('data-aja-opt', String(out.length));
    el.dataset.ajaText = t;
    out.push({text: t, parent: parentHint(el)});
  }
  return out;
}
"""
SEP = " > "


_BLOCKED = re.compile(r"intercepts pointer events|not visible|not stable|not enabled|not editable|detached|"
                      r"outside of the viewport", re.I)


def _reason(e) -> str:
    """What Playwright was waiting on when a click timed out ("<div ...> intercepts pointer events"), for the log."""
    lines = [x.strip() for x in str(e).splitlines() if x.strip()]
    hits = [x for x in lines if _BLOCKED.search(x)]
    return (hits[-1] if hits else (lines[0] if lines else ""))[:300]


def _press(page, selector: str, open_list: bool = False) -> None:
    """Click a box the way a person does. When something else sits on top of it (Workday draws an aria-hidden
    "dateSection...-display" box over each date section; a site's cover over its dropdown), Playwright waits for the
    box to take the click and times out: the box is focused instead, and a dropdown is opened from the keyboard
    (Down in a search box, Enter on a button). What was in the way is logged as click.blocked."""
    try:
        page.click(selector, timeout=3000)
        return
    except Exception as e:
        if type(e).__name__ != "TimeoutError":
            raise
        _trace("click.blocked", selector=selector, why=_reason(e))
    page.focus(selector, timeout=3000)
    if open_list:
        page.keyboard.press("ArrowDown" if page.eval_on_selector(selector, "e => e.tagName") == "INPUT" else "Enter")


def _open_dropdown(page, f: Field) -> list[dict]:
    _press(page, f.selector, open_list=True)
    page.wait_for_timeout(500)
    opts = page.evaluate(OPTIONS_JS)
    if not opts and f.field_type == "listbox":  # it was still open (Escape doesn't close BambooHR's): that click shut it
        _press(page, f.selector, open_list=True)
        page.wait_for_timeout(500)
        opts = page.evaluate(OPTIONS_JS)
    return opts


def _close_dropdown(page) -> None:
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
    except Exception:
        pass


SCROLL_JS = r"""
(jump) => {
  // Scroll the open list down one screen (long lists such as Country only draw what's in view), or with jump
  // straight to its end (a list that keeps every row in the page: only its next batch is missing).
  const first = document.querySelector('[data-aja-opt]');
  let box = first && first.parentElement;
  while (box && !(box.scrollHeight > box.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
  if (!box) return false;
  const before = box.scrollTop;
  box.scrollTop = jump ? box.scrollHeight : before + Math.max(40, box.clientHeight * 0.8);
  return box.scrollTop > before;
}
"""

KEEPS_ROWS_JS = r"""
() => {
  // Does the open list keep every loaded row in the page? A virtual list only has about a screenful of rows.
  const rows = [...document.querySelectorAll('[data-aja-opt]')];
  let box = rows[0] && rows[0].parentElement;
  while (box && !(box.scrollHeight > box.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
  if (!box || rows.length < 2) return false;
  const tall = rows.reduce((h, r) => h + r.getBoundingClientRect().height, 0);
  return tall >= box.scrollHeight * 0.9 && tall > box.clientHeight * 2;
}
"""


def _scroll_options(page, jump: bool = False) -> bool:
    try:
        moved = page.evaluate(SCROLL_JS, jump)
    except Exception:
        return False
    if moved:
        page.wait_for_timeout(250)
    return moved


def _scroll_more(page, patient: bool = False, jump: bool = False) -> bool:
    """Scroll the open list on. At its end, a long list (patient) gets up to 2 seconds to load its next batch
    (Workday's Country list loads 50 at a time)."""
    if _scroll_options(page, jump):
        return True
    for _ in range(5 if patient else 0):
        page.wait_for_timeout(400)
        try:
            page.evaluate(OPTIONS_JS)  # the list redrew: mark its rows again so the scroll box can be found
        except Exception:
            return False
        if _scroll_options(page, jump):
            return True
    return False


def _keeps_rows(page) -> bool:
    try:
        return bool(page.evaluate(KEEPS_ROWS_JS))
    except Exception:
        return False


SEARCH_LIST_MAX = 150  # a search box with a longer list (schools, cities, employers) is left to typing


class TooManyChoices(Exception):
    pass


def _all_option_texts(page, first: list[dict], limit: int | None = None) -> list[dict]:
    """Every choice of the open list, scrolling through lists that only draw what's in view. Past limit choices,
    raises TooManyChoices."""
    seen, out = set(), []
    opts = first
    for _ in range(400):
        for o in opts:
            if o["text"] not in seen:
                seen.add(o["text"])
                out.append(o)
        if limit is not None and len(out) > limit:
            raise TooManyChoices()
        # every row is already in the page's HTML: read at once above; only the next batch needs the end
        if not _scroll_more(page, patient=len(out) >= 20, jump=_keeps_rows(page)):
            break
        opts = page.evaluate(OPTIONS_JS)
    return out


def _find_option(page, opts: list[dict], value: str) -> int | None:
    """Index (data-aja-opt) of the choice matching value in the open list: as drawn, then scrolling, then by
    typing its first letters (lists jump to typed text)."""
    i = _best_option([o["text"] for o in opts], value)
    if i is not None:
        return i
    seen = len(opts)
    for _ in range(400):
        if not _scroll_more(page, patient=seen >= 20):
            break
        now = page.evaluate(OPTIONS_JS)
        seen += len(now)
        i = _best_option([o["text"] for o in now], value)
        if i is not None:
            return i
    try:
        page.keyboard.type(value[:12], delay=40)
        page.wait_for_timeout(500)
        return _best_option([o["text"] for o in page.evaluate(OPTIONS_JS)], value)
    except Exception:
        return None


_last_pick = {"text": None}  # the choice last clicked: what a dropdown should show after a pick


def _click_option(page, i: int) -> None:
    """Click choice i of the open list at its spot on screen. Lists that redraw while scrolling (virtual lists)
    replace the element, so bring it into view, find it again by its text, then click by position."""
    text = page.evaluate("i => { const e = document.querySelector(`[data-aja-opt=\"${i}\"]`); "
                         "if (!e) return null; e.scrollIntoView({block: 'nearest'}); return e.dataset.ajaText || null; }", i)
    _last_pick["text"] = text or _last_pick.get("text")
    page.wait_for_timeout(250)
    box = page.evaluate("""t => {
      const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
      for (const e of document.querySelectorAll('[role=option], [role=menuitem], [data-automation-id=promptOption]')) {
        const r = e.getBoundingClientRect();
        if (r.width && r.height && clean(e.getAttribute('data-automation-label') || e.innerText || e.getAttribute('aria-label')) === t)
          return {x: r.left + Math.min(r.width / 2, 40), y: r.top + r.height / 2};
      }
      return null; }""", text) if text else None
    if box:
        page.mouse.click(box["x"], box["y"])
    else:
        page.click(f'[data-aja-opt="{i}"]', force=True, timeout=3000)


def snapshot(page, tag: str) -> str | None:
    """Save the tab's HTML for debugging (in the app's data folder). Returns the file path."""
    import time
    try:
        d = data_dir() / "debug"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{re.sub(r'[^a-z0-9]+', '-', tag.lower())[:40]}-{int(time.time())}.html"
        path.write_text(page.content(), encoding="utf-8")
        return str(path)
    except Exception:
        return None


class ChoiceNotFound(ValueError):
    def __init__(self, msg, saved=None):
        super().__init__(msg)
        self.saved = saved


def _read_choices(page, f: Field, max_groups: int = 20) -> list[str]:
    """All choices of a dropdown; a choice that opens a sub-menu becomes "Group > Choice" for each of its choices.
    A search box (combobox) with more than SEARCH_LIST_MAX choices gets none: it is filled by typing."""
    first = _open_dropdown(page, f)
    key = _list_key(page, f, first)
    known = _remembered_list(key)
    if known is not None:  # the same list as before (Country, phone codes, ...): no scrolling through it again
        _close_dropdown(page)
        return known
    try:
        top = _all_option_texts(page, first, limit=SEARCH_LIST_MAX if f.field_type == "combobox" else None)
    except TooManyChoices:
        _close_dropdown(page)
        _remember_list(key, [])
        return []
    out, groups = [], []
    for o in top:
        (groups if o["parent"] else out).append(o["text"])
    _close_dropdown(page)
    for g in groups[:max_groups]:
        try:
            opts = _open_dropdown(page, f)
            i = _find_option(page, opts, g)
            if i is None:
                out.append(g)
                continue
            _click_option(page, i)
            page.wait_for_timeout(600)
            kids = [o["text"] for o in _all_option_texts(page, page.evaluate(OPTIONS_JS))]
            if kids and kids[:len(opts)] != [o["text"] for o in opts][:len(kids)]:
                out += [g + SEP + k for k in kids]
            else:
                out.append(g)
        except Exception:
            out.append(g)
        finally:
            _close_dropdown(page)
    if len(top) >= 20 or groups:  # short flat lists are quick to read: not worth remembering
        _remember_list(key, out)
    return out


def _list_key(page, f: Field, first: list[dict]) -> str | None:
    """What identifies an open list: its kind, label and first choices as drawn. A list with sub-menus is set up
    per site, so its site counts too."""
    import hashlib
    if not first:
        return None
    nested = any(o.get("parent") for o in first)
    parts = [f.field_type, re.sub(r"\s+", " ", (f.label or "").strip().lower()), site_host(page.url) if nested else ""]
    parts += [o["text"] for o in first]
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()


def _remembered_list(key) -> list | None:
    if key is None:
        return None
    try:
        from . import db
        with db.db() as c:
            row = c.execute("SELECT options FROM choice_lists WHERE key=?", (key,)).fetchone()
        return json.loads(row["options"]) if row else None
    except Exception:
        return None


def _remember_list(key, options: list) -> None:
    if key is None:
        return
    try:
        from . import db
        with db.db() as c:
            c.execute("INSERT OR REPLACE INTO choice_lists (key, options, created_at) VALUES (?,?,?)",
                      (key, json.dumps(options), db.now()))
    except Exception:
        pass


def enrich_options(page, fields: list) -> list:
    """Open each custom dropdown to read its choices (they only exist while it's open), then close it."""
    for f in fields:
        if f.field_type == "checkbox_group":  # the whole list, and ticks on rows that weren't drawn yet
            try:
                rows = _walk_group(page, f)
                f.options = [r["text"] for r in rows] or f.options
                f.value = MULTI_SEP.join(r["text"] for r in rows if r["checked"]) or f.value
            except Exception:
                pass
            continue
        if f.field_type in DROPDOWNS and not f.options and not f.value:
            try:
                f.options = _read_choices(page, f)
            except Exception:
                _close_dropdown(page)
    return fields


def _best_option(options: list[str], value: str) -> int | None:
    v = value.strip().lower()
    low = [o.strip().lower() for o in options]
    tests = [lambda o: o == v, lambda o: o.split(SEP.lower())[-1].strip() == v,
             lambda o: o.startswith(v) or v.startswith(o)]
    if len(v) >= 4:  # "US" must not match "Australia"
        tests.append(lambda o: v in o)
    for test in tests:
        for i, o in enumerate(low):
            if o and test(o):
                return i
    return None


_picker = {"fn": None, "cache": {}}


def set_choice_picker(fn) -> None:
    """fn(question, answer, choices) -> one of choices or None (Claude); None turns the AI fallback off."""
    _picker["fn"], _picker["cache"] = fn, {}


def ai_pick(question: str, answer: str, options, strict: bool = False) -> str | None:
    """The choice Claude says means the same as answer, or None (no picker, no confident match, or an error)."""
    fn, opts = _picker["fn"], [o for o in options if o]
    if fn is None or not opts or not (answer or "").strip() or privacy.sensitive(question):
        return None
    key = (question, answer, tuple(opts), strict)
    if key not in _picker["cache"]:
        try:
            got = fn(question, answer, opts, strict=True) if strict else fn(question, answer, opts)
        except Exception:
            got = None
        _picker["cache"][key] = got if got in opts else None
    return _picker["cache"][key]


SEARCH_BOX_JS = """e => e.getAttribute('data-automation-id') === 'searchBox' || !!e.closest(
  '[data-automation-id="multiSelectContainer"], [data-automation-id="multiselectInputContainer"], [data-uxi-widget-type="multiselect"]')"""


def _wait_for_options(page, before: list[str] | None, max_ms: int = 3000) -> list[dict]:
    """Options once some show (before=None) or once they differ from before; what's showing after max_ms otherwise."""
    opts = []
    for _ in range(max(1, max_ms // 250)):
        opts = page.evaluate(OPTIONS_JS)
        if opts and (before is None or [o["text"] for o in opts] != before):
            return opts
        page.wait_for_timeout(250)
    return opts


def _search(page, f: Field, value: str) -> list[dict]:
    """Type value into a search box and return its results. Workday search boxes only search on Enter (whatever list
    is showing before that is stale), so they always get Enter; others get it only if typing shows nothing."""
    try:
        searchy = bool(page.eval_on_selector(f.selector, SEARCH_BOX_JS))
    except Exception:
        searchy = False
    page.fill(f.selector, value, timeout=3000)
    if searchy:
        page.wait_for_timeout(300)
        before = [o["text"] for o in page.evaluate(OPTIONS_JS)]
        page.press(f.selector, "Enter")
        return _wait_for_options(page, before)
    opts = _wait_for_options(page, None)
    if not opts:  # a free-text box just takes the text
        page.press(f.selector, "Enter")
        opts = _wait_for_options(page, None, 1500)
    return opts


def _choose(page, f: Field, value: str, use_ai: bool = True) -> None:
    """Pick value in a custom dropdown: open it, click through "Group > Choice" levels, then the matching choice.
    A search box with a plain value is typed into first so the site narrows the list. When no choice matches the
    words, Claude (ai_pick) may name the one that means the same."""
    steps = [x for x in value.split(SEP) if x.strip()] or [value]
    opts = _open_dropdown(page, f)
    if f.field_type == "combobox" and len(steps) == 1:
        opts = _search(page, f, value)
        if not opts:
            return
    for n, step in enumerate(steps):
        i = _find_option(page, opts, step)
        if i is None and use_ai and len(steps) == 1:
            searched = f.field_type == "combobox"
            names = ([o["text"] for o in _all_option_texts(page, page.evaluate(OPTIONS_JS))]
                     if searched or not f.options else list(f.options))
            pick = ai_pick(f.label, step, names)
            if pick is not None and pick != step:
                _close_dropdown(page)
                return _choose(page, f, pick, use_ai=False)
        if i is None:
            saved = snapshot(page, f"dropdown-{f.label}")
            _close_dropdown(page)
            raise ChoiceNotFound(f"no choice matching \"{step}\"", saved)
        before = [o["text"] for o in opts]
        _click_option(page, i)
        page.wait_for_timeout(600 if n < len(steps) - 1 else 300)
        if n < len(steps) - 1:  # a group's choices can load a moment later (Workday): wait until the list changes
            opts = _wait_for_options(page, before, 5000)
    if page.evaluate(OPTIONS_JS):  # multi-select lists stay open after a pick
        _close_dropdown(page)


GROUP_JS = r"""
([sel, mode]) => {
  // A checkbox group's drawn boxes (marked data-aja-gopt=i). mode "top" scrolls its list back to the start, "next"
  // moves it on one screen: virtual lists (Workday) only draw the rows in view, so the caller walks the list.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const g = document.querySelector(sel);
  if (!g) return null;
  const boxes = Array.from(g.querySelectorAll('input[type=checkbox]'));
  document.querySelectorAll('[data-aja-gopt]').forEach(e => e.removeAttribute('data-aja-gopt'));
  const rows = boxes.map((c, i) => { c.setAttribute('data-aja-gopt', String(i));
    const l = (c.id && document.querySelector(`label[for="${CSS.escape(c.id)}"]`)) || c.closest('label');
    return {text: clean((l || {}).innerText || c.getAttribute('aria-label') || c.value), checked: c.checked}; });
  let box = boxes[0] && boxes[0].parentElement;
  while (box && box !== g && !(box.scrollHeight > box.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
  if (box === g && !(g.scrollHeight > g.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(g).overflowY))) box = null;
  let moved = false;
  if (box && mode === 'top') box.scrollTop = 0;
  if (box && mode === 'next') { const before = box.scrollTop; box.scrollTop = before + Math.max(20, box.clientHeight * 0.8); moved = box.scrollTop > before; }
  return {rows, moved};
}
"""


def _walk_group(page, f: Field, visit=None) -> list[dict]:
    """Every box of a checkbox group, from the top of its list down. visit(rows) runs on each screen's drawn rows
    (marked data-aja-gopt) before the list moves on."""
    page.evaluate(GROUP_JS, [f.selector, "top"])
    page.wait_for_timeout(150)
    seen, out = set(), []
    for _ in range(200):
        info = page.evaluate(GROUP_JS, [f.selector, "read"])
        if not info:
            break
        for r in info["rows"]:
            if r["text"] not in seen:
                seen.add(r["text"])
                out.append(r)
        if visit:
            visit(info["rows"])
        if not page.evaluate(GROUP_JS, [f.selector, "next"])["moved"]:
            break
        page.wait_for_timeout(150)
    return out


def _tick_group(page, f: Field, value: str) -> None:
    """Tick each chosen option (scrolling a virtual list to reach it). Never unticks anything."""
    want = []
    for item in [x.strip() for x in value.split(MULTI_SEP.strip()) if x.strip()]:
        i = _best_option(f.options, item) if f.options else None
        want.append((f.options[i] if i is not None else item).lower())
    left = set(want)

    def visit(rows):
        for i, r in enumerate(rows):
            t = r["text"].lower()
            if t in left:
                left.discard(t)
                if not r["checked"]:
                    el = f'[data-aja-gopt="{i}"]'
                    try:
                        page.check(el, timeout=2000)
                    except Exception:  # styled box hidden behind its label
                        page.eval_on_selector(el, "e => { const l = e.id && document.querySelector(`label[for=\"${CSS.escape(e.id)}\"]`); "
                                                  "(l || e).click(); if (!e.checked) e.click(); }")
    _walk_group(page, f, visit)
    if left:
        raise ChoiceNotFound("no box for " + ", ".join(f"“{x}”" for x in sorted(left)))


_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def parse_date(text: str, order: str = "MDY") -> tuple[int | None, int | None, int | None]:
    """(day, month, year) from an answer: "15/05/2027", "2027-05-15", "May 15, 2027", "05/2027", "2027".
    An ambiguous 03/04/2027 is read in the date box's own order (order: its sections, e.g. "DMY")."""
    t = (text or "").strip().lower()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", t)
    if m:
        return (int(m.group(3)) if m.group(3) else None), int(m.group(2)), int(m.group(1))
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", t)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        day_first = a > 12 or (b <= 12 and order.find("D") != -1 and order.find("D") < order.find("M"))
        return (a, b, y) if day_first else (b, a, y)
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{4})", t)
    if m:
        return None, int(m.group(1)), int(m.group(2))
    year = re.search(r"\b(19|20)\d{2}\b", t)
    month = next((n for name, n in _MONTHS.items() if re.search(rf"\b{name}[a-z]*\.?", t)), None)
    if not year:
        return None, None, None
    rest = t.replace(year.group(0), " ")
    day = re.search(r"\b(\d{1,2})(st|nd|rd|th)?\b", rest) if month else None
    return (int(day.group(1)) if day else None), month, int(year.group(0))


def type_into(page, selector: str, text: str) -> None:
    """Type into a box the way a person does (Workday's date sections throw away pasted values); fill as a fallback."""
    _press(page, selector)
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type(text, delay=30)
    if page.input_value(selector, timeout=2000).lstrip("0") != text.lstrip("0"):
        page.fill(selector, text, timeout=3000)


DATE_PARTS_JS = r"""
(sel) => {
  document.querySelectorAll('[data-aja-dp]').forEach(e => e.removeAttribute('data-aja-dp'));
  const el = document.querySelector(sel);
  if (!el) return [];
  const wrap = el.closest('[data-automation-id="dateInputWrapper"]') || el.parentElement;
  return Array.from(wrap.querySelectorAll('input')).filter(x => /^dateSection(Day|Month|Year)-input$/.test(x.getAttribute('data-automation-id') || ''))
    .map((x, i) => { x.setAttribute('data-aja-dp', String(i)); return x.getAttribute('data-automation-id')[11]; });
}
"""


def _fill_date(page, f: Field, value: str) -> None:
    order = f.parts or "MDY"
    day, month, year = parse_date(value, order)
    if not year:
        raise ValueError(f"not a date: {value!r}")
    if f.field_type == "date":
        page.fill(f.selector, f"{year:04d}-{month or 1:02d}-{day or 1:02d}", timeout=3000)
        return
    if f.field_type == "month":
        page.fill(f.selector, f"{year:04d}-{month or 1:02d}", timeout=3000)
        return
    text = {"D": f"{day or 1:02d}", "M": f"{month or 1:02d}", "Y": f"{year:04d}"}
    for i, p in enumerate(page.evaluate(DATE_PARTS_JS, f.selector)):
        type_into(page, f'[data-aja-dp="{i}"]', text[p])


def _trace(event, **data):
    from . import trace
    trace.log(event, **data)


def _trace_url(url):
    from . import trace
    return trace.clean_url(url)


def _page_url(page) -> str:
    """The tab's address for the log; never raises (the log must not change what the app does)."""
    try:
        return _trace_url(page.url)
    except Exception:
        return ""


def scan_form(page, root: str | None = None) -> list[Field]:
    from .sections import tag_sections
    tag_sections(page)
    return [Field(**f) for f in page.evaluate(SCAN_JS, root)]


def scan_form_anywhere(page) -> list[Field]:
    """Scan the page; if the form lives in an iframe (common for Greenhouse embeds), open the iframe's URL.

    The page's own boxes win only when they are an application (or a sign-in): a careers page with a job search or
    newsletter box still has its form in a frame (Pinterest). Frames not loaded yet (lazy, below the fold) are
    followed by their address from reach_form (see HIDDEN_APPLY_JS)."""
    fields = scan_form(page)
    if looks_like_application(fields) or needs_sign_in(fields):
        return fields
    for frame in page.frames[1:]:
        try:
            if frame.url.startswith(("http", "file")) and _is_application(frame.evaluate(SCAN_JS)):
                _trace("goto.iframe", url=_trace_url(frame.url), page=_page_url(page))
                page.goto(frame.url, wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                return scan_form(page)
        except Exception:
            continue
    return fields


def _is_application(raw: list) -> bool:
    fields = [Field(**f) for f in raw or []]
    return bool(fields) and (looks_like_application(fields) or needs_sign_in(fields) or len(fields) >= 3)


# Job sites whose links lead to an application (an apply link can hide in a frame, data attribute or onclick).
JOB_SITE = re.compile(
    r"(^|\.)(greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|myworkdaysite\.com|workday\.com|"
    r"smartrecruiters\.com|workable\.com|icims\.com|jobvite\.com|bamboohr\.com|recruitee\.com|breezy\.hr|"
    r"applytojob\.com|taleo\.net|successfactors\.(com|eu)|dover\.com|rippling\.com|rippling-ats\.com|"
    r"teamtailor\.com|personio\.(de|com)|pinpointhq\.com|eightfold\.ai|oraclecloud\.com)$", re.I)


def job_site_url(url: str) -> bool:
    return bool(JOB_SITE.search(site_host(url or "")))


APPLY_JS = r"""
() => {
  // Buttons/links that lead TO the application form ("Apply", "Apply for this job").
  // Never a final submit: submit wording is excluded, and so is any submit control inside a form that has fields.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const good = /^(apply|apply now|apply here|apply online|apply for (this|the) (job|position|role|opening)|apply to (this|the) (job|position|role)|apply for job|start (your |my )?application|begin (your )?application|i'?m interested|application$)\b/i;
  const bad = /submit|send|finish|complete|review|linkedin|indeed|seek|google|save|later|with /i;
  document.querySelectorAll('[data-aja-apply]').forEach(e => e.removeAttribute('data-aja-apply'));
  const out = [];
  for (const el of document.querySelectorAll('a, button, [role=button], input[type=button], input[type=submit]')) {
    const text = clean(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label')));
    const autofill = /^autofill with (my )?r[eé]sum[eé]$/i.test(text);  // Workday: upload the resume, it fills the form
    if (!text || text.length > 40 || !(autofill || (good.test(text) && !bad.test(text))) || !visible(el) || el.disabled) continue;
    const form = el.closest('form');
    const isSubmit = (el.tagName === 'BUTTON' && (el.type || 'submit') === 'submit') || el.type === 'submit';
    if (form && isSubmit && form.querySelector('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, select')) continue;
    const href = el.tagName === 'A' ? el.href : '';
    el.setAttribute('data-aja-apply', String(out.length));
    out.push({text, href, dialog: !!el.closest('[role=dialog], [aria-modal=true], dialog')});
  }
  return out;
}
"""


def looks_like_application(fields: list[Field]) -> bool:
    """A real application form asks for a resume or a name; a posting page at most has a search or newsletter box."""
    name = re.compile(r"first\s*name|last\s*name|given name|family name|full\s*name|legal name|^(your )?name$", re.I)
    return any(f.field_type == "file" or name.search(f.label) for f in fields)


def weak_application(fields: list[Field]) -> bool:
    """Counts as a form only because of file boxes with no label. Some posting pages hide one there (Oracle's "apply
    with resume" helper), so when the page also shows an Apply button, that button is the way in, not this box."""
    return (looks_like_application(fields) and all(f.field_type != "file" or not (f.label or "").strip() for f in fields)
            and not any(f.field_type != "file" and looks_like_application([f]) for f in fields))


_CONSENT = re.compile(r"agree|consent|privacy|terms|confirm|acknowledg|certif|policy|read and understand", re.I)


def is_gate(fields: list[Field]) -> bool:
    """A page whose only boxes are consent checkboxes (e.g. a sign-in choice page with "I have read the privacy
    statement"): not a page of application questions."""
    return bool(fields) and all(f.field_type == "checkbox" and _CONSENT.search(f.label or "") for f in fields)


def needs_sign_in(fields: list[Field]) -> bool:
    """Sites like Workday put a sign-in / create-account page between the Apply button and the form."""
    return any(f.field_type == "password" for f in fields)


HIDDEN_APPLY_JS = r"""
() => {
  // Links to the application that aren't a labelled Apply button: a frame/embed's address, a data-* attribute, an
  // onclick handler, or a link with no text (an image). Pinterest's "picture of the application" is one of these.
  const out = [], seen = new Set();
  const add = (u, kind) => {
    try { u = new URL(u, location.href).href; } catch (e) { return; }
    if (!/^https?:/.test(u) || seen.has(u) || u.split('#')[0] === location.href.split('#')[0]) return;
    seen.add(u); out.push({href: u, kind});
  };
  const urls = s => (s || '').match(/https?:\/\/[^\s'"<>)\\]+|\/\/[a-z0-9.-]+\.[a-z]{2,}\/[^\s'"<>)\\]*/gi) || [];
  for (const el of document.querySelectorAll('iframe, frame, embed, object')) {
    const u = el.getAttribute('src') || el.getAttribute('data-src') || el.getAttribute('data');
    if (u) add(u, 'frame');
  }
  for (const el of document.querySelectorAll('body *')) {
    for (const a of el.attributes) {
      if (a.name.startsWith('data-') || a.name === 'onclick') urls(a.value).forEach(u => add(u, 'attr'));
    }
    if (el.tagName === 'A' && el.href && !(el.innerText || '').trim() && !el.getAttribute('aria-label')) add(el.href, 'attr');
  }
  // Greenhouse's embed script draws the frame from ?gh_jid=: build its address before it's drawn.
  const jid = new URLSearchParams(location.search).get('gh_jid');
  const script = [...document.querySelectorAll('script[src]')].map(s => s.src).find(s => /greenhouse\.io\/embed\/job_board/.test(s));
  if (jid && script) {
    const board = new URL(script).searchParams.get('for');
    if (board) add('https://boards.greenhouse.io/embed/job_app?for=' + encodeURIComponent(board) + '&token=' + encodeURIComponent(jid), 'frame');
  }
  return out;
}
"""


def _up_link(page, href: str) -> bool:
    """A link back up the site this page is on (the logo link to the careers home, a jobs list): never the
    application of this job."""
    from urllib.parse import urlsplit
    try:
        here, there = urlsplit(page.url), urlsplit(href)
    except Exception:
        return False
    if here.netloc.lower() != there.netloc.lower():
        return False
    up = there.path.rstrip("/")
    return here.path.rstrip("/") == up or here.path.startswith(up + "/")


def _hidden_candidates(page) -> list[dict]:
    """Job-site links hidden in frames, data attributes, onclick handlers and textless links."""
    try:
        found = page.evaluate(HIDDEN_APPLY_JS)
    except Exception:
        return []
    found = [c for c in found if job_site_url(c["href"]) and not _up_link(page, c["href"])]
    if len([c for c in found if c["kind"] == "attr"]) > 2:  # a list of other jobs, not this job's application
        found = [c for c in found if c["kind"] == "frame"]
    return [{"text": c["href"], "href": c["href"], "hidden": c["kind"], "dialog": False} for c in found]


def _apply_candidates(page, tried: set, prefer_autofill: bool = False) -> list[dict]:
    """Untried Apply links/buttons, best first: "Autofill with Resume" when there is a resume (else never), then
    job-site frames the page embeds, then "Apply Manually" (Workday), then ones in a dialog, then the rest, then
    job-site links hidden in data attributes, onclick handlers or image links (last: they may be other jobs)."""
    try:
        cands = page.evaluate(APPLY_JS)
    except Exception:
        cands = []
    for i, c in enumerate(cands):
        c["i"] = i
    cands = [c for c in cands if c["text"].lower() not in tried
             and (prefer_autofill or not c["text"].lower().startswith("autofill"))]  # no resume: never autofill

    have = {c.get("href") for c in cands if c.get("href")}
    for c in _hidden_candidates(page):
        if c["href"] not in have and c["text"].lower() not in tried:
            c["i"] = 1000 + len(cands)  # after every on-page control; followed by href, never clicked
            cands.append(c)

    def rank(c):
        t = c["text"].lower()
        if c.get("hidden"):
            return 1 if c["hidden"] == "frame" else 4
        return 0 if t.startswith("autofill") else 2 if "manual" in t else 3
    return sorted(cands, key=lambda c: (rank(c), 0 if c.get("dialog") else 1, c["i"]))


def _click_apply(page, cands: list[dict], tried: set):
    """Follow the first candidate that works. Returns the page the form is now on, or None if none worked."""
    for c in cands:
        tried.add(c["text"].lower())
        href = c.get("href") or ""
        try:
            if href.startswith(("http", "file")) and href.split("#")[0] != page.url.split("#")[0]:
                _trace("goto.hidden_link" if c.get("hidden") else "goto.apply_link",
                       text="(link in %s)" % c["hidden"] if c.get("hidden") else c["text"], url=_trace_url(href))
                page.goto(href, wait_until="domcontentloaded")  # same tab, even for target=_blank links
                return page
            before = list(page.context.pages)
            _trace("click.apply", text=c["text"], page=_page_url(page))
            page.click('[data-aja-apply="%d"]' % c["i"], timeout=5000)
            page.wait_for_timeout(1500)
            new = [p for p in page.context.pages if p not in before]
            if new:  # opened the form in a new tab
                new[-1].wait_for_load_state("domcontentloaded")
                return new[-1]
            return page
        except Exception:
            continue
    return None


def wait_until_stable(page, fields: list, max_ms: int = 6000) -> list:
    """Workday draws a long page in pieces: rescan until the questions stop changing, so none are missed."""
    sig = [(f.selector, f.label) for f in fields]
    waited, same = 0, 0
    while waited < max_ms and same < 2:
        page.wait_for_timeout(700)
        waited += 700
        try:
            now = scan_form(page)
        except Exception:
            continue
        nsig = [(f.selector, f.label) for f in now]
        if nsig == sig:
            same += 1
        else:
            same, sig, fields = 0, nsig, (now if len(now) >= len(fields) else fields)
    return fields


def _settle(page, tried: set, wait_ms: int, prefer_autofill: bool = False):
    """Sites like Workday draw their buttons and forms well after the page loads: poll until there is a form,
    a sign-in page, or an Apply button not tried yet. Returns (fields, candidates)."""
    waited = 0
    while True:
        fields = scan_form_anywhere(page)
        weak = weak_application(fields) and not needs_sign_in(fields)
        if (looks_like_application(fields) and not weak) or needs_sign_in(fields):
            return wait_until_stable(page, fields), []
        cands = _apply_candidates(page, tried, prefer_autofill)
        if weak:  # only a label-less file box: a labelled Apply button on the page wins (Oracle's posting)
            if any(not c.get("hidden") for c in cands):
                return fields, [c for c in cands if not c.get("hidden")]
            return wait_until_stable(page, fields), []
        # a labelled Apply or an embedded job-site frame ends the wait; links hidden in attributes or image links
        # only once the page had its time to draw an Apply (Workday draws it late, and such a link may be another job)
        if waited >= wait_ms or any(c.get("hidden") != "attr" for c in cands):
            return fields, cands
        page.wait_for_timeout(500)
        waited += 500


def reach_form(page, tries: int = 4, wait_ms: int = 10000, prefer_autofill: bool = False):
    """Scan for the form; when the page is only the job posting, click through its "Apply" buttons and scan again
    (Workday: Apply, then "Apply Manually" in the box that pops up).

    Returns (page, fields): the page may be a new tab the Apply button opened."""
    tried: set = set()
    fields, cands = _settle(page, tried, wait_ms, prefer_autofill)
    for _ in range(tries):
        if not cands:
            break
        nxt = _click_apply(page, cands, tried)
        if nxt is None:
            break
        page = nxt
        fields, cands = _settle(page, tried, wait_ms, prefer_autofill)
    return page, fields


# ---- job site accounts (Workday and the like) ----
# Sign in with an account the app made on that site before, or with C's own saved password; if neither gets past
# the page, create the account with C's profile email and a generated password, saved and shown in the app.
def site_host(url: str) -> str:
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "").lower()


def account_email() -> str:
    from . import db
    return db.get_setting("site_login_email", "") or db.get_profile().get("email", "")


def known_passwords(host: str) -> list[str]:
    from . import db
    out = []
    acct = db.site_account(host)
    if acct and acct.get("password"):
        out.append(acct["password"])
    own = db.get_setting("site_login_password", "")
    if own and own not in out:
        out.append(own)
    return out


def has_account(host: str) -> bool:
    """The app already made an account here: never make a second one (it would lose the first password)."""
    from . import db
    return db.site_account(host) is not None


def remember_account(host: str, email: str, password: str, job_id=None) -> None:
    from . import db
    db.save_site_account(host, email, password, job_id)


def generate_password(n: int = 16) -> str:
    """Meets the usual rules (Workday's included): upper, lower, digit and symbol, 16 characters."""
    import secrets
    import string
    sets = [string.ascii_uppercase, string.ascii_lowercase, string.digits, "!@#$%^&*-_=+?"]
    chars = [secrets.choice(x) for x in sets] + [secrets.choice("".join(sets)) for _ in range(n - len(sets))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


SIGN_IN_TEXT = re.compile(r"^(sign in|log ?in|continue)$", re.I)
CREATE_TEXT = re.compile(r"^(create account|create an account|sign up|register)$", re.I)


def _click_control(page, automation_id: str, text: re.Pattern) -> bool:
    """Click a Workday control by its automation id, else a visible button/link whose text matches."""
    loc = page.locator(f'[data-automation-id="{automation_id}"]')
    try:
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True, timeout=5000)  # force: the click lands on any overlay drawn on top of it
            return True
    except Exception:
        pass
    for el in page.query_selector_all("button, a, [role=button], [role=link], input[type=submit]"):
        try:
            t = (el.inner_text() or el.get_attribute("value") or el.get_attribute("aria-label") or "").strip()
            if text.search(t) and el.is_visible():
                el.click(force=True, timeout=5000)
                return True
        except Exception:
            continue
    return False


def _password_count(page) -> int:
    return sum(1 for f in scan_form(page) if f.field_type == "password")


def _fill_account_form(page, email: str, pw: str, check_boxes: bool) -> None:
    for f in scan_form(page):
        try:
            if f.field_type == "password":
                page.fill(f.selector, pw, timeout=3000)
            elif f.field_type in ("email", "text") and re.search(r"e-?mail|user", f.label, re.I):
                page.fill(f.selector, email, timeout=3000)
            elif check_boxes and f.field_type == "checkbox":  # the create-account consent box
                page.check(f.selector, timeout=3000)
        except Exception:
            continue


def sign_in(page, email: str, passwords: list[str], on_create, wait_ms: int = 10000):
    """On a sign-in / create-account page: try each password; if none gets past it, create the account with a
    generated password (on_create(password) saves it first; None: never create one). Never touches the application.
    Returns (page, fields) like reach_form."""
    for pw in passwords:
        if _password_count(page) >= 2:  # Workday opens on "Create Account": switch to "Sign In"
            _click_control(page, "signInLink", SIGN_IN_TEXT)
            page.wait_for_timeout(1500)
        if _password_count(page) != 1:
            break
        _fill_account_form(page, email, pw, check_boxes=False)
        _click_control(page, "signInSubmitButton", SIGN_IN_TEXT)
        page.wait_for_timeout(2500)
        page, fields = reach_form(page, wait_ms=wait_ms)
        if not needs_sign_in(fields):
            return page, fields
    if on_create is None:
        return reach_form(page, wait_ms=wait_ms)
    if _password_count(page) < 2:  # on sign-in: switch to "Create Account"
        _click_control(page, "createAccountLink", CREATE_TEXT)
        page.wait_for_timeout(1500)
    if _password_count(page) >= 2:
        pw = generate_password()
        on_create(pw)  # saved before the click, so C never loses it
        _fill_account_form(page, email, pw, check_boxes=True)
        _click_control(page, "createAccountSubmitButton", CREATE_TEXT)
        page.wait_for_timeout(2500)
    return reach_form(page, wait_ms=wait_ms)


# ---- multi-page applications ----
NEXT_JS = r"""
() => {
  // The button that moves to the next page of the application ("Next", "Save and Continue"), and whether the page
  // has a final submit button. A submit-worded control is never a candidate.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const core = s => clean(s).replace(/^[^a-z0-9]+|[^a-z0-9]+$/gi, '');
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const next = /^(next|next step|next page|continue|save and continue|save & continue|save and next|save & next|proceed|review|review application|review and submit later)$/i;
  const bad = /submit|send|apply|finish|complete|sign|log ?in|create|cancel|back|previous|upload|add|delete|remove/i;
  const final = /submit|send application|finish application|complete application|^apply$|^apply now$/i;
  document.querySelectorAll('[data-aja-next]').forEach(e => e.removeAttribute('data-aja-next'));
  let found = false, hasFinal = false;
  for (const el of document.querySelectorAll('button, a, [role=button], input[type=submit], input[type=button]')) {
    if (!visible(el) || el.disabled) continue;
    const text = core(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label')));
    if (!text || text.length > 40) continue;
    if (final.test(text)) { hasFinal = true; continue; }
    if (!found && next.test(text) && !bad.test(text)) { el.setAttribute('data-aja-next', '1'); found = true; }
  }
  return {next: found, final: hasFinal};
}
"""


def _page_sig(page, fields) -> tuple:
    return (page.url, tuple(sorted(f"{f.label}|{f.field_type}" for f in fields)))


def _next_info(page):
    try:
        return page.evaluate(NEXT_JS)
    except Exception:  # navigating
        return None


def _still_the_form(page) -> bool:
    try:
        return looks_like_application(scan_form_anywhere(page))
    except Exception:  # navigating
        return False


def next_page(page, wait_ms: int = 20000, hops: int = 3):
    """After a page is filled: click Next / Save and Continue and scan what comes. Never clicks a submit button.

    Returns (outcome, page, fields): "next" with the new page's fields, "final" when only Submit is left,
    "none" when there is no next button but the page is still the application form (one-page form with an oddly
    worded Submit), "unknown" when the page is none of these (a sign-in or email step, a page that can't be read),
    "stuck" when the site didn't move on (errors). Only "final" and "none" may count as finished.

    Between steps Workday clears the page and shows only a spinner, then draws the footer before the questions.
    Neither of those is the next page: wait for its questions (or the Submit-only page) before deciding."""
    info = _next_info(page)
    _trace("next_page.buttons", page=_page_url(page), info=info)
    if info is None:
        return "unknown", page, []
    if not info["next"]:
        if info["final"]:
            return "final", page, []
        return ("none" if _still_the_form(page) else "unknown"), page, []
    for _ in range(hops):
        before = _page_sig(page, scan_form_anywhere(page))
        errors_before = _shown_errors(page)
        pages_before = list(page.context.pages)
        try:
            page.click('[data-aja-next="1"]', force=True, timeout=5000)  # force: Workday's click_filter overlay
        except Exception:
            return "stuck", page, []
        outcome, page, fields = _after_click(page, before, pages_before, wait_ms, errors_before)
        if outcome != "changed":
            return outcome, page, fields
        # a page with nothing to fill (e.g. instructions): move past it, or stop at the submit page
        info = _next_info(page)
        if not info or not info["next"]:
            return ("final" if info and info["final"] else "unknown"), page, []
    return "stuck", page, []


ERRORS_SHOWN_JS = r"""
() => {
  // What the page shows as wrong: alert texts and how many boxes are marked invalid.
  const shown = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const alerts = [...document.querySelectorAll('[role=alert], [aria-live=assertive], [data-automation-id=errorMessage]')]
    .filter(shown).map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean);
  const invalid = [...document.querySelectorAll('[aria-invalid=true]')].filter(shown).length;
  return [alerts.join(' | '), invalid];
}
"""
ERRORS_GRACE_MS = 2000  # a refused Next shows its errors at once; a page that is moving on gets this long first


def _shown_errors(page) -> tuple:
    """(alert texts, how many boxes are marked invalid)."""
    try:
        alerts, invalid = page.evaluate(ERRORS_SHOWN_JS)
        return alerts or "", int(invalid or 0)
    except Exception:
        return "", 0


def _after_click(page, before, pages_before, wait_ms, errors_before=None):
    """Wait for what a click brings. Returns (outcome, page, fields): "next" with the new page's fields, "final"
    for the Submit-only page, "changed" for a different page with nothing to fill, "stuck" when nothing changed.
    A page that stays the same and shows new errors is stuck at once, without waiting out wait_ms."""
    waited, changed = 0, False
    while waited < wait_ms:
        page.wait_for_timeout(500)
        waited += 500
        new = [p for p in page.context.pages if p not in pages_before]
        if new:
            page, pages_before = new[-1], list(page.context.pages)
            page.wait_for_load_state("domcontentloaded")
        try:
            fields = scan_form_anywhere(page)
        except Exception:  # navigating
            continue
        if _page_sig(page, fields) == before:
            if errors_before is not None and waited >= ERRORS_GRACE_MS and not changed:
                now = _shown_errors(page)
                if now != errors_before and (now[0] or now[1]):
                    return "stuck", page, []
            continue
        changed = True
        if fields:
            fields = wait_until_stable(page, scan_form_anywhere(page))  # let the rest draw
            if not is_gate(fields):
                return "next", page, fields
            info = _next_info(page)  # consent boxes alone: questions only on the Submit page ("I certify ...")
            return ("next", page, fields) if info and info["final"] and not info["next"] else ("unknown", page, [])
        info = _next_info(page)
        if info and info["final"] and not info["next"]:
            return "final", page, []
    return ("changed" if changed else "stuck"), page, []


# ---- the final Submit (only for trusted jobs; see runner.Run._submit) ----
SUBMIT_JS = r"""
() => {
  // Mark the one visible final-submit button (data-aja-submit). Returns how many there are.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const core = s => clean(s).replace(/^[^a-z0-9]+|[^a-z0-9]+$/gi, '');
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const final = /^(submit|submit application|submit my application|send application|finish application|complete application|apply|apply now|submit and finish)$/i;
  document.querySelectorAll('[data-aja-submit]').forEach(e => e.removeAttribute('data-aja-submit'));
  const hits = [...document.querySelectorAll('button, [role=button], input[type=submit], input[type=button]')]
    .filter(el => visible(el) && !el.disabled)
    .filter(el => final.test(core(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label')))));
  const near = [...document.querySelectorAll('button, [role=button], input[type=submit], input[type=button]')]
    .filter(el => visible(el) && /submit|apply/i.test(clean(el.tagName === 'INPUT' ? el.value : el.innerText)));
  if (hits.length === 1 && near.length === 1) hits[0].setAttribute('data-aja-submit', '1');
  return near.length === 1 ? hits.length : near.length;
}
"""
CONFIRMED = re.compile(r"thank you for (applying|your application|your interest)|application (has been |was )?"
                       r"(received|submitted)|we('ve| have) received your application|successfully (submitted|applied)|"
                       r"application (is )?complete|you('ve| have) applied", re.I)


# After Submit, some sites ask you to verify your email before the application counts: Greenhouse's "security code"
# (8 one-letter boxes), "we sent you a code", or "confirm your email by clicking the link we sent you".
VERIFY_CODE = re.compile(r"(verification|security|confirmation|one[- ]time|access|email) code|enter (the|your) code|"
                         r"code (was |has been |we )?sent|sent (you )?an? (\w+ )?code|passcode", re.I)
VERIFY_LINK = re.compile(r"(verify|confirm) your (email|e-mail|application)|(click|follow|use|open) (on )?the link "
                         r"(in|we)|activate your (account|application)|(check|open) your (email|inbox) (to|and) "
                         r"(verify|confirm|complete|finish|activate)", re.I)
VERIFIED = re.compile(r"(email|e-mail|account|application|address)( address)? (has been |is |was )?(successfully )?"
                      r"(verified|confirmed|activated)|thank(s| you) for (verifying|confirming)|"
                      r"successfully (verified|confirmed)", re.I)
CODE_BOXES_JS = r"""
() => {
  // Mark the visible boxes an emailed code goes in (data-aja-code=0..n-1). Returns their maxLengths.
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const words = /code|otp|one-time|verif|passcode|pin|digit|character/i;
  document.querySelectorAll('[data-aja-code]').forEach(e => e.removeAttribute('data-aja-code'));
  const boxes = [...document.querySelectorAll('input')].filter(el => visible(el) && !el.disabled && !el.readOnly
      && ['text', 'number', 'tel', 'search', ''].includes((el.getAttribute('type') || '').toLowerCase()))
    .filter(el => {
      const lab = [...(el.labels || [])].map(l => l.innerText).join(' ');
      const said = [el.name, el.id, el.placeholder, el.getAttribute('aria-label'), el.autocomplete, lab].join(' ');
      return words.test(said) || (el.maxLength > 0 && el.maxLength <= 8);
    });
  boxes.forEach((el, i) => el.setAttribute('data-aja-code', String(i)));
  return boxes.map(el => el.maxLength);
}
"""
CODE_BUTTON_JS = r"""
() => {
  // Mark the one button that sends the typed code (data-aja-verify). Returns how many could.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  document.querySelectorAll('[data-aja-verify]').forEach(e => e.removeAttribute('data-aja-verify'));
  const text = el => clean(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label')));
  const all = [...document.querySelectorAll('button, [role=button], input[type=submit], input[type=button]')]
    .filter(el => visible(el) && !el.disabled && !/resend|send (a )?new|back|cancel|change|edit|didn/i.test(text(el)));
  const pick = re => all.filter(el => re.test(text(el)));
  for (const re of [/verify|confirm/i, /submit|apply|finish|complete/i, /continue|next|done|send|ok/i]) {
    const hits = pick(re);
    if (hits.length === 1) { hits[0].setAttribute('data-aja-verify', '1'); return 1; }
    if (hits.length > 1) return hits.length;
  }
  return 0;
}
"""


def _body_text(page) -> str:
    try:
        return page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:
        return ""


def _code_boxes(page) -> list:
    try:
        return page.evaluate(CODE_BOXES_JS) or []
    except Exception:
        return []


def submit_application(page, wait_ms: int = 20000) -> str:
    """Press the page's one final Submit button once and wait for the site to confirm.
    Returns "submitted", "unconfirmed" (pressed, no confirmation), "no_button" (none or several: not pressed), or,
    when the site asks to verify your email before the application counts, "verify_code" (a code box is showing) or
    "verify_link" (it says to click the link it emailed)."""
    try:
        count = page.evaluate(SUBMIT_JS)
    except Exception:
        return "no_button"
    if count != 1:
        return "no_button"
    body = "() => document.body ? document.body.innerText : ''"
    try:  # "Thank you for your interest" on the form itself must not count as a confirmation
        before = page.evaluate(body) or ""
    except Exception:
        before = ""
    seen, code_seen, link_seen = (len(r.findall(before)) for r in (CONFIRMED, VERIFY_CODE, VERIFY_LINK))
    try:
        page.click('[data-aja-submit="1"]', timeout=5000)
    except Exception:
        return "unconfirmed"  # it may have gone through: never pressed again
    waited = 0
    while waited < wait_ms:
        page.wait_for_timeout(500)
        waited += 500
        try:
            text = page.evaluate(body)
        except Exception:  # navigating to the confirmation page
            continue
        text = text or ""
        if len(VERIFY_CODE.findall(text)) > code_seen and _code_boxes(page):
            return "verify_code"
        if len(VERIFY_LINK.findall(text)) > link_seen:
            return "verify_link"  # "Thank you for applying. Please confirm your email ..." isn't done yet
        if len(CONFIRMED.findall(text)) > seen:
            return "submitted"
    return "unconfirmed"


def submit_baseline(page) -> tuple:
    """How often the page already says "thank you for applying", "enter the code" or "confirm your email" (the form
    itself can say "Thank you for your interest"): what Submit has to add to count (see submit_state)."""
    text = _body_text(page)
    return tuple(len(r.findall(text)) for r in (CONFIRMED, VERIFY_CODE, VERIFY_LINK))


def submit_state(page, before) -> str:
    """After Submit was pressed (by C, or by the app without a confirmation): "submitted" once the site says it went
    through, "verify_code" / "verify_link" when it asks to verify your email first, else "waiting"."""
    text = _body_text(page)
    confirmed, code, link = (len(r.findall(text)) for r in (CONFIRMED, VERIFY_CODE, VERIFY_LINK))
    before = tuple(before or (0, 0, 0))
    if code > before[1] and _code_boxes(page):
        return "verify_code"
    if link > before[2]:
        return "verify_link"
    if confirmed > before[0]:
        return "submitted"
    return "waiting"


def type_code(page, code: str) -> bool:
    """Type an emailed code into the page's code box (one character per box when it shows one box per character)
    and press the one button that sends it. False when there was no box or button to use."""
    sizes = _code_boxes(page)
    code = (code or "").strip()
    if not sizes or not code:
        return False
    try:
        if len(sizes) == 1 or sizes[0] <= 0 or sizes[0] >= len(code):
            page.fill('[data-aja-code="0"]', code)
        elif len(sizes) == len(code):
            for i, ch in enumerate(code):
                box = page.locator(f'[data-aja-code="{i}"]')
                box.click()
                box.fill(ch)
        else:
            return False
        if page.evaluate(CODE_BUTTON_JS) != 1:
            return False
        page.click('[data-aja-verify="1"]', timeout=5000)
    except Exception:
        return False
    return True


# Before the form (often right after the app made an account): "verify your email" with a code box, or a link.
ACCOUNT_VERIFY = re.compile(VERIFY_LINK.pattern + r"|verify your (account|email address)|"
                            r"(verification|confirmation|activation) (email|link)|check your (email|inbox)|"
                            r"we('ve| have)? (just )?(sent|emailed) you (an? )?(email|link|message)", re.I)


def email_step(page) -> str | None:
    """Does the page ask to verify your email? "code" (a code box is showing), "link" (it says to use the link it
    emailed), else None."""
    text = _body_text(page)
    if VERIFY_CODE.search(text) and _code_boxes(page):
        return "code"
    if ACCOUNT_VERIFY.search(text):
        return "link"
    return None


def enter_emailed_code(page, code: str, wait_ms: int = 20000) -> str:
    """After Submit the site asked for the code it emailed: type it (see type_code) and wait for the site to
    confirm. Returns "submitted" or "unconfirmed" (no box or button to use: nothing pressed; or no confirmation)."""
    seen = len(CONFIRMED.findall(_body_text(page)))
    if not type_code(page, code):
        return "unconfirmed"
    waited = 0
    while waited < wait_ms:
        page.wait_for_timeout(500)
        waited += 500
        if len(CONFIRMED.findall(_body_text(page))) > seen:
            return "submitted"
    return "unconfirmed"


def link_confirmed(tab, url: str) -> bool:
    """Open the verification link the site emailed in tab; True when the page it opens says it worked."""
    tab.goto(url, wait_until="domcontentloaded", timeout=45000)
    try:
        tab.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass  # some pages keep polling: loaded is enough
    text = _body_text(tab)
    return bool(VERIFIED.search(text) or CONFIRMED.search(text))


# ---- pages the app doesn't recognize: a short summary for Claude, and a layout fingerprint to remember ----
SNAPSHOT_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const take = (sel, n, f) => [...document.querySelectorAll(sel)].filter(visible).map(f).filter(Boolean).slice(0, n);
  const label = el => {
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return clean(l.innerText); }
    const l = el.closest('label'); if (l) return clean(l.innerText);
    return clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || '');
  };
  return {
    title: clean(document.title).slice(0, 120),
    headings: take('h1, h2, h3, [role=heading]', 8, el => clean(el.innerText).slice(0, 120)),
    buttons: [...new Set(take('button, a[href], [role=button], input[type=submit], input[type=button]', 40,
      el => clean(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label'))).slice(0, 60)))].slice(0, 20),
    inputs: take('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, select', 20,
      el => [label(el).slice(0, 80), el.tagName === 'INPUT' ? (el.type || 'text') : el.tagName.toLowerCase()]),
    text: clean(document.body ? document.body.innerText : '').slice(0, 600),
  };
}
"""
FINAL_WORDS = re.compile(r"submit|send|apply|finish|complete", re.I)


def is_final_text(text: str) -> bool:
    """A control the app must never press for C (Submit, Apply, Send, Finish, Complete)."""
    return bool(FINAL_WORDS.search(text or ""))


def page_snapshot(page) -> dict:
    """Title, headings, button texts and input labels/types of the page; never what is typed in the inputs."""
    from urllib.parse import urlparse
    snap = page.evaluate(SNAPSHOT_JS)
    snap["host"] = site_host(page.url)
    snap["path"] = urlparse(page.url).path[:120]
    return snap


def page_fingerprint(snap: dict) -> str:
    """Same layout on the same site = same fingerprint (digits, order and wording of body text don't matter)."""
    import hashlib

    def norm(t):
        return re.sub(r"\d+", "", (t or "").lower()).strip()
    parts = [snap.get("host", ""), norm((snap.get("headings") or [""])[0]),
             "|".join(sorted(norm(b) for b in snap.get("buttons") or [])),
             "|".join(sorted(t for _, t in snap.get("inputs") or []))]
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:16]


QUESTION_TEXT_MAX = 8000
QUESTION_TEXT_JS = r"""
(max) => {
  // The visible text of the application form: the open dialog, else the <form> holding the most fields, else the
  // page. innerText never includes what is typed into inputs.
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const count = el => el.querySelectorAll('input:not([type=hidden]), select, textarea, [role=combobox], [role=radio], [role=checkbox], button').length;
  let root = [...document.querySelectorAll('[role=dialog], dialog[open]')].find(d => visible(d) && count(d)) || null;
  if (!root) {
    const forms = [...document.querySelectorAll('form')].filter(visible).sort((a, b) => count(b) - count(a));
    // A <form> is the application only when it holds most of the page's controls (not a header search box).
    root = forms.length && count(forms[0]) && count(forms[0]) * 2 >= count(document.body) ? forms[0] : document.body;
  }
  return (root ? root.innerText : '').replace(/[ \t]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim().slice(0, max);
}
"""


LOCATE_JS = r"""
(q) => {
  // A question the scan missed, found by its wording: the smallest visible element whose own text is the question,
  // then the nearest enclosing block holding its controls. Marks that block data-aja-q="1".
  // -> {kind: 'inputs'} | {kind: 'buttons', options: [...]} | null
  const clean = s => (s || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const want = clean(q);
  if (!want) return null;
  document.querySelectorAll('[data-aja-q]').forEach(e => e.removeAttribute('data-aja-q'));
  const ctrl = 'input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea, [role=combobox], [role=radio], [role=checkbox]';
  const skip = /submit|send|apply|finish|complete|next|continue|back|previous|upload|add|delete|remove|cancel/i;
  const choices = box => [...box.querySelectorAll('button, [role=button]')].filter(b => visible(b) && !b.disabled)
    .map(b => (b.innerText || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim())
    .filter(t => t && t.length <= 40 && !skip.test(t));
  const own = el => clean([...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' '));
  const label = [...document.body.querySelectorAll('*')].find(el => visible(el) && !['SCRIPT', 'STYLE'].includes(el.tagName) &&
    (own(el) === want || clean(el.innerText) === want));
  if (!label) return null;
  for (let box = label, d = 0; box && box !== document.body && d < 6; box = box.parentElement, d++) {
    const inputs = [...box.querySelectorAll(ctrl)].filter(e => visible(e) || e.type === 'radio' || e.type === 'checkbox');
    if (inputs.length) { box.setAttribute('data-aja-q', '1'); return {kind: 'inputs'}; }
    const opts = choices(box);
    if (opts.length >= 2) { box.setAttribute('data-aja-q', '1'); return {kind: 'buttons', options: opts}; }
  }
  return null;
}
"""
QUESTION_BOX = '[data-aja-q="1"]'


def locate_fields(page, question: str, required: bool = False) -> list[Field]:
    """The fields of a question the scan missed, found by its wording; [] when it isn't on the page. A set of
    choice buttons (Yes / No) becomes one "buttons" field, re-found by its wording when filled."""
    got = page.evaluate(LOCATE_JS, question)
    if not got:
        return []
    if got["kind"] == "buttons":
        return [Field(QUESTION_BOX, question, "buttons", required=required, options=got["options"], context=question)]
    fields = scan_form(page, root=QUESTION_BOX)
    if len(fields) == 1:  # the one answer box of this question: ask it in the page's words
        fields[0].label, fields[0].labelled = question, True
        fields[0].required = fields[0].required or required
    return fields


def with_remembered(page, fields: list, rules: list) -> list:
    """Add the questions remembered for this site (db.question_rules) that the scan didn't find on this page."""
    have = {f.label.strip().lower() for f in fields}
    sels = {f.selector for f in fields}
    out = list(fields)
    for r in rules:
        if r["question"].strip().lower() in have:
            continue
        try:
            located = locate_fields(page, r["question"], bool(r["required"]))
        except Exception:
            continue
        for f in located:  # found, but with no words of its own: give it the remembered question
            old = next((o for o in out if o.selector == f.selector and not o.labelled), None)
            if old is not None and len(located) == 1:
                old.label, old.labelled, old.required, old.context = f.label, True, f.required, ""
        extra = [f for f in located if f.selector not in sels]
        out += extra
        sels |= {f.selector for f in extra}
    return out


PRESS_IN_JS = r"""
([sel, want]) => {
  // A question from the page map: click the option whose text is the answer (button, ARIA radio, or native radio).
  const clean = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const box = document.querySelector(sel); if (!box) return 'gone';
  // Native radios first: a radio group's box can also hold another question's buttons with the same text.
  for (const r of box.querySelectorAll('input[type=radio], input[type=checkbox]')) {
    const l = (r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) || r.closest('label');
    if (clean((l && l.innerText) || r.value) === clean(want)) { (l || r).click(); if (!r.checked) r.click(); return 'ok'; }
  }
  if (box.querySelector('input[type=radio]')) return 'none';
  for (const o of box.querySelectorAll('button, [role=button], [role=radio], [role=option]'))
    if (clean(o.innerText || o.getAttribute('aria-label')) === clean(want)) { o.click(); return 'ok'; }
  return 'none';
}
"""


def _press_choice(page, f: Field, value: str) -> None:
    if f.selector.startswith("[data-aja-id="):
        got = page.evaluate(PRESS_IN_JS, [f.selector, value])
        if got == "gone":
            raise ChoiceNotFound(f"Couldn't find “{f.label}” on the page anymore.")
        if got != "ok":
            raise ChoiceNotFound(f"“{value}” isn't one of the choices for “{f.label}”.")
        return
    if not page.evaluate(LOCATE_JS, f.context or f.label):
        raise ChoiceNotFound(f"Couldn't find “{f.label}” on the page anymore.")
    for b in page.query_selector_all(f"{QUESTION_BOX} button, {QUESTION_BOX} [role=button]"):
        if (b.inner_text() or "").strip().lower() == value.strip().lower():
            b.click(timeout=3000)
            return
    raise ChoiceNotFound(f"“{value}” isn't one of the choices for “{f.label}”.")


def question_text(page) -> str:
    """The form's visible text for Claude's missed-questions check (no input values), at most 8,000 characters."""
    return page.evaluate(QUESTION_TEXT_JS, QUESTION_TEXT_MAX)


MARK_JS = r"""
(want) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  document.querySelectorAll('[data-aja-act]').forEach(e => e.removeAttribute('data-aja-act'));
  for (const el of document.querySelectorAll('button, a[href], [role=button], input[type=submit], input[type=button]')) {
    if (!visible(el) || el.disabled) continue;
    const t = clean(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label'))).slice(0, 60);
    if (t === want) { el.setAttribute('data-aja-act', '1'); return true; }
  }
  return false;
}
"""


FILL_MARK_JS = r"""
(want) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const label = el => {
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return clean(l.innerText); }
    const l = el.closest('label'); if (l) return clean(l.innerText);
    return clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || '');
  };
  document.querySelectorAll('[data-aja-fill]').forEach(e => e.removeAttribute('data-aja-fill'));
  for (const el of document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea')) {
    if ((!visible(el) && el.type !== 'checkbox') || el.disabled) continue;  // styled checkboxes hide the real box
    if (label(el).slice(0, 80) === want) { el.setAttribute('data-aja-fill', '1'); return el.type || 'text'; }
  }
  return null;
}
"""


TICK = "!check"  # a fill value meaning "tick this checkbox"


def fill_by_label(page, fills) -> None:
    """Type each value into the visible box with that label (as page_snapshot reports it). Never a password box
    (ValueError); a label that isn't on the page is skipped."""
    for label, value in fills:
        kind = page.evaluate(FILL_MARK_JS, label)
        if kind is None:
            continue
        if kind == "password":
            raise ValueError("Won't type into a password box.")
        if (value == TICK) != (kind == "checkbox"):
            raise ValueError(f"“{label}” is a {kind} box.")
        if value == TICK:
            page.check('[data-aja-fill="1"]', force=True, timeout=5000)
        else:
            page.fill('[data-aja-fill="1"]', value, timeout=5000)


def _field_named(page, label: str):
    """The scanned field asking this question (or, failing that, found by its wording on the page)."""
    want = (label or "").strip().lower()
    for f in scan_form_anywhere(page):
        if (f.label or "").strip().lower() == want:
            return f
    found = locate_fields(page, label)
    return found[0] if found else None


def run_steps(page, steps, resume_path=None, wait_ms: int = 5000):
    """Do C's checked steps for a page: [(do, target, value)] with Profile values already looked up. A click waits
    for what it brings (following a new tab) but never presses Next on its own. Raises ValueError for anything
    unsafe or a target that isn't on the page. Returns the page (a click may open a new tab)."""
    for do, target, value in steps:
        _trace("step", do=do, target=target, page=_page_url(page))
        if do == "click":
            if is_final_text(target):
                raise ValueError(f"Won't press “{target}”: only you submit applications.")
            if not page.evaluate(MARK_JS, target):
                raise ValueError(f"There's no “{target}” button on the page.")
            before = _page_sig(page, scan_form_anywhere(page))
            pages_before = list(page.context.pages)
            page.click('[data-aja-act="1"]', force=True, timeout=5000)
            got, page, _ = _after_click(page, before, pages_before, wait_ms)
            _trace("step.click_result", target=target, result=got, page=_page_url(page))
        elif do == "tick":
            fill_by_label(page, [(target, TICK)])
        elif do == "upload_resume":
            if not resume_path:
                raise ValueError("No resume to upload.")
            kind = page.evaluate(FILL_MARK_JS, target) if target else None
            sel = '[data-aja-fill="1"]' if kind == "file" else 'input[type=file]'
            page.set_input_files(sel, str(resume_path), timeout=5000)
        elif do in ("type", "choose"):
            kind = page.evaluate(FILL_MARK_JS, target) if do == "type" else None
            if kind == "password":
                raise ValueError("Won't type into a password box.")
            if kind in ("text", "email", "tel", "url", "number", "search", "textarea"):
                page.fill('[data-aja-fill="1"]', value or "", timeout=5000)
                continue
            f = _field_named(page, target)
            if f is None:
                raise ValueError(f"There's no “{target}” on the page.")
            _set(page, f, value or "")
        else:
            raise ValueError(f"Unknown step {do!r}")
    return page


RECORD_JS = r"""
(() => {
  if (window.__ajaRec) return;
  window.__ajaRec = true;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const label = el => {
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return clean(l.innerText); }
    const l = el.closest('label'); if (l) return clean(l.innerText);
    return clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || '');
  };
  const send = e => { try { window.ajaRecord(e); } catch (_) {} };
  document.addEventListener('click', ev => {
    const el = ev.target.closest && ev.target.closest('button, a[href], [role=button], input[type=submit], input[type=button]');
    if (!el) return;
    const t = clean(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label'))).slice(0, 60);
    if (t) send({type: 'click', text: t});
  }, true);
  document.addEventListener('change', ev => {
    const el = ev.target;
    if (!el || !el.matches || !el.matches('input, textarea')) return;
    const type = el.type || 'text';
    send({type: 'input', label: label(el).slice(0, 80), input_type: type,
          value: (type === 'password' || type === 'checkbox' || type === 'radio') ? '' : (el.value || ''), checked: !!el.checked});
  }, true);
})()
"""


CAPTCHA_JS = r"""
() => {
  // A CAPTCHA C has to solve: a visible challenge frame or widget. Invisible reCAPTCHA (v3 badge) doesn't count.
  const big = el => { const r = el.getBoundingClientRect(); return r.width >= 60 && r.height >= 60; };
  const shown = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const src = /recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|arkoselabs|funcaptcha/i;
  for (const f of document.querySelectorAll('iframe')) {
    const s = f.src || '';
    if (!src.test(s) || /size=invisible/i.test(s) || f.closest('.grecaptcha-badge')) continue;
    if (big(f) && getComputedStyle(f).visibility !== 'hidden') return true;
  }
  for (const el of document.querySelectorAll('.g-recaptcha, .h-captcha, .cf-turnstile, #px-captcha')) {
    if (el.getAttribute('data-size') === 'invisible' || el.closest('.grecaptcha-badge')) continue;
    if (shown(el)) return true;
  }
  return false;
}
"""


def has_captcha(page) -> bool:
    """A CAPTCHA is showing in the tab (the app never solves one: C does)."""
    try:
        if page.evaluate(CAPTCHA_JS):
            return True
        return any(f.evaluate(CAPTCHA_JS) for f in page.frames[1:] if not f.is_detached()
                   and not re.search(r"recaptcha|hcaptcha|cloudflare|arkose", f.url or "", re.I))
    except Exception:
        return False


def click_and_follow(page, button: str, wait_ms: int = 20000):
    """Click the visible control with exactly this text, then see what comes like next_page does.
    Raises ValueError for a Submit-like control. Returns (outcome, page, fields)."""
    if is_final_text(button):
        raise ValueError(f"Won't press “{button}”: only you submit applications.")
    if not page.evaluate(MARK_JS, button):
        return "stuck", page, []
    before = _page_sig(page, scan_form_anywhere(page))
    pages_before = list(page.context.pages)
    try:
        page.click('[data-aja-act="1"]', force=True, timeout=5000)
    except Exception:
        return "stuck", page, []
    outcome, page, fields = _after_click(page, before, pages_before, wait_ms)
    if outcome != "changed":
        return outcome, page, fields
    info = _next_info(page)
    if info and info["next"]:
        return next_page(page, wait_ms=wait_ms)
    if info and info["final"]:
        return "final", page, []
    return ("none" if _still_the_form(page) else "unknown"), page, []


US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "PR": "Puerto Rico",
}
_STATE_BY_NAME = {v.lower(): k for k, v in US_STATES.items()}


def _place(profile: dict) -> tuple[str, str, str]:
    """(city, state abbreviation, country) from the profile's "City, State" location."""
    parts = [p.strip() for p in (profile.get("location") or "").split(",") if p.strip()]
    city = parts[0] if parts else ""
    state, country = "", ""
    for p in parts[1:]:
        up = p.upper().replace(".", "")
        if up in US_STATES:
            state = up
        elif p.lower() in _STATE_BY_NAME:
            state = _STATE_BY_NAME[p.lower()]
        elif re.fullmatch(r"(usa?|united states( of america)?)", p, re.I):
            country = "United States"
        else:
            country = country or p
    if state and not country:
        country = "United States"
    return city, state, country


def _profile_candidates(label: str, profile: dict) -> list[str]:
    """What the profile says for this question, most likely wording first (several spellings for dropdowns)."""
    l = label.lower()
    for key, pats in PROFILE_MAP.items():
        if not any(re.search(p, l) for p in pats):
            continue
        city, state, country = _place(profile)
        if key == "_full_name":
            v = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
            return [v] if v else []
        if key == "_city":
            return [city] if city else []
        if key == "_state":
            return [US_STATES[state], state] if state else []
        if key == "_country":
            if country == "United States":
                return ["United States", "United States of America", "USA", "US"]
            return [country] if country else []
        v = (profile.get(key) or "").strip()
        if not v:
            return []
        if key == "degree":
            return degree_candidates(v)
        return [v]
    return []


def degree_candidates(v: str) -> list[str]:
    """A degree as written plus its plain word, so "B.S." can pick "Bachelor's Degree"."""
    for pat, word in ((r"^b\.?\s?[sae]|bachelor", "Bachelor"), (r"^m\.?\s?[sabe]|master", "Master"),
                      (r"ph\.?\s?d|doctor", "Doctor"), (r"^a\.?\s?[sa]\b|associate", "Associate")):
        if re.search(pat, v, re.I):
            return [v, word]
    return [v]


_SOURCE_Q = re.compile(
    r"\b(hear|heard|learn|learned|find|found|discover|discovered)\b.{0,30}\b(about|of|this|the|us|our|role|job|"
    r"position|opportunity|posting|opening|company)\b|^\W*(referral\s+)?source\W*$|\breferral\s+source\b|"
    r"\bsource\s+of\s+(application|referral|applicant)\b|\bhow\s+did\s+you\s+(hear|learn|find)\b", re.I)


def is_source_question(text: str) -> bool:
    """'How did you hear about us?' and its kin: each company lists its own choices, so a saved answer is only the
    intent ("LinkedIn") and the closest choice on this list stands in for it."""
    return bool(_SOURCE_Q.search(" ".join((text or "").split())))


def _other_option(options) -> str | None:
    """This list's "Other" choice ("Other", "Other (please specify)", "Other > Other"), or None."""
    for o in options:
        parts = [p.strip().lower() for p in o.split(SEP)]
        if parts and re.match(r"^other\b", parts[-1]) and all(re.match(r"^other\b", p) for p in parts):
            return o
    return None


def fit_lookup(q, picker=None, closest=None, other: bool = True) -> None:
    """The form wins: a saved answer for a choice question is mapped onto this form's own choices ("LinkedIn" ->
    "Job Board > LinkedIn", "Yes" -> "Yes, I am authorized"); when the words don't match, picker(question, answer,
    choices) (Claude) may find the choice that means the same ("3.85" -> "3.75 - 4.00"); when none fits, it is
    dropped so C picks one. fitted_from keeps the saved answer, so accepting the fit confirms it.
    A "How did you hear about us?" question is different: the saved answer is the intent, so when nothing means the
    same, closest(question, answer, choices) (Claude) picks the nearest choice on this list, else (other) this
    list's "Other"; only when neither exists is it left for C. A choice not on this list is never kept."""
    import dataclasses
    lk, f = q.lookup, q.field
    if lk is None or not lk.answer or f.field_type not in CHOICE_TYPES or not f.options:
        return
    if f.field_type == "checkbox_group":  # each saved pick onto this form's boxes; picks it doesn't have are dropped
        picks = []
        for item in [x.strip() for x in lk.answer.split(MULTI_SEP.strip()) if x.strip()]:
            i = _best_option(f.options, item)
            got = f.options[i] if i is not None else None
            if got is None and picker is not None:
                try:
                    got = picker(q.text, item, f.options)
                except Exception:
                    got = None
            if got in f.options and got not in picks:
                picks.append(got)
        fitted = MULTI_SEP.join(picks) or None
        if fitted != lk.answer:
            if fitted and q.fitted_from is None:
                q.fitted_from = lk.answer
            q.lookup = dataclasses.replace(lk, answer=fitted, auto=bool(lk.auto and fitted))
        return
    if lk.answer in f.options:
        return
    v = lk.answer.strip().lower()
    in_group = [o for o in f.options if SEP in o and o.split(SEP)[0].strip().lower() == v]
    if in_group:  # saved "Website" but the form has Website > (several choices): one fits, else C picks
        fitted = in_group[0] if len(in_group) == 1 else None
    else:
        i = _best_option(f.options, lk.answer)
        fitted = f.options[i] if i is not None else None
        if fitted is None and picker is not None:
            try:
                fitted = picker(q.text, lk.answer, f.options)
            except Exception:
                fitted = None
            fitted = fitted if fitted in f.options else None
    if fitted is None and is_source_question(q.text):
        fitted = _closest_or_other(q, lk.answer, f.options, closest, other)
    if fitted != lk.answer:
        if fitted and q.fitted_from is None:
            q.fitted_from = lk.answer
        q.lookup = dataclasses.replace(lk, answer=fitted, auto=bool(lk.auto and fitted))


def _closest_or_other(q, answer, options, closest, other: bool) -> str | None:
    got = None
    if closest is not None:
        try:
            got = closest(q.text, answer, options)
        except Exception:
            got = None
    if got not in options:
        got = _other_option(options) if other else None
    return got


def _profile_value(label: str, profile: dict) -> str | None:
    c = _profile_candidates(label, profile)
    return c[0] if c else None


def _profile_choice(f, profile: dict) -> str | None:
    """A dropdown/radio choice the profile answers (State, Country, School, Degree...), or None."""
    cands = _profile_candidates(f.label, profile)
    if not cands:
        return None
    if not f.options:
        return cands[0] if f.field_type == "combobox" else None
    for c in cands:
        i = _best_option(f.options, c)
        if i is not None:
            return f.options[i]
    return None


def plan_fill(fields: list[Field], profile: dict, lookup, skip_filled: bool = True) -> FillPlan:
    """Pure: decide what is known from the profile and what must be asked. lookup(label, field_type) -> Lookup."""
    plan = FillPlan()
    unnamed = []  # file boxes that don't say what they're for ("file-input")
    for f in fields:
        if f.section:  # Education / Work Experience entry: filled from the library, not asked
            continue
        if skip_filled and f.value.strip():  # already answered on the site (resume autofill, an earlier attempt): never re-asked
            plan.already.append(f)
            continue
        if f.field_type == "file":
            words = f"{f.label} {f.context}"
            if _COVER.search(words) and not plan.cover_selector:
                plan.cover_selector = f.selector
                plan.cover_required = bool(f.required)
            elif _RESUME.search(words) and not plan.resume_selector:
                plan.resume_selector = f.selector
            elif not _COVER.search(words):
                unnamed.append(f)
            continue
        if f.field_type != "checkbox":
            v = _profile_choice(f, profile) if f.field_type in CHOICE_TYPES else _profile_value(f.label, profile)
            if v:
                plan.known[f.selector] = v
                plan.known_fields.append(f)
                continue
        if not f.labelled and not f.context:
            from .answers import Lookup, rule_kind
            plan.questions.append(PlanQuestion(f, Lookup(None, rule_kind(f.label, f.field_type), None, False),
                                               no_memory=True))
            continue
        plan.questions.append(PlanQuestion(f, lookup(f.label, f.field_type)))
    if not plan.resume_selector and unnamed:  # an application's only unnamed file box takes the resume
        plan.resume_selector = next((f.selector for f in unnamed if f.required), unnamed[0].selector)
    return plan


def _set(page, f: Field, value: str) -> None:
    if f.field_type == "select":
        try:
            page.select_option(f.selector, label=value, timeout=3000)
        except Exception:
            page.select_option(f.selector, value=value, timeout=3000)
    elif f.field_type == "radio":
        for r in page.query_selector_all(f.selector):
            text = r.evaluate("e => ((e.closest('label') || (e.id && document.querySelector(`label[for=\"${CSS.escape(e.id)}\"]`)) || {}).innerText || e.value).trim()")
            if text.lower() == value.strip().lower() or (r.get_attribute("value") or "").lower() == value.strip().lower():
                try:
                    r.check(timeout=2000)
                except Exception:  # styled radio: the input is hidden behind its label, so click it directly
                    r.evaluate("e => { const l = e.id && document.querySelector(`label[for=\"${CSS.escape(e.id)}\"]`); "
                               "(l || e).click(); if (!e.checked) e.click(); }")
                return
    elif f.field_type in DROPDOWNS:
        _choose(page, f, value)
    elif f.field_type == "buttons":
        _press_choice(page, f, value)
    elif f.field_type == "checkbox_group":
        _tick_group(page, f, value)
    elif f.field_type in ("date", "month", "date_parts"):
        _fill_date(page, f, value)
    elif f.field_type == "checkbox":
        want = value.strip().lower() in ("yes", "true", "checked", "1", "on")
        try:
            page.set_checked(f.selector, want, timeout=2000)
        except Exception:  # styled checkbox hidden behind its label
            page.eval_on_selector(f.selector, "(e, want) => { if (e.checked !== want) e.click(); }", want)
    elif f.field_type == "number" and fieldfix.is_date_answer(value):  # "December 2027" in "End date year": its year
        page.fill(f.selector, str(parse_date(value)[2]), timeout=5000)
    else:
        page.fill(f.selector, value, timeout=5000)  # a box that's gone fails in seconds, not half a minute


SHOWN_CHOICE_JS = r"""
(sel) => {
  // What a dropdown shows as picked now; null when the page doesn't say in a way the app can read.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const el = document.querySelector(sel);
  if (!el) return null;
  const blank = t => /^(select( an?)?( one| option)?|choose( one)?|please (select|choose)( one)?|)$/i.test(
    String(t || '').replace(/[^a-z ]/gi, ' ').replace(/\s+/g, ' ').trim());
  if (el.tagName === 'BUTTON' || (el.getAttribute('role') === 'combobox' && el.tagName !== 'INPUT')) {
    const t = clean(el.innerText); return blank(t) ? '' : t;
  }
  if (el.tagName === 'INPUT') {  // a search box: a Workday chip or react-select's single value beside it
    // react-select v5 (Greenhouse) wraps the input in "select__input-container"; what it shows sits beside that
    const rs = el.closest('[class*="select__control"], [class*="-control"]');
    if (rs && rs.querySelector('[class*="placeholder"], [class*="single-value"], [class*="singleValue"], [class*="multi-value"], [class*="multiValue"]')) {
      const chips = [...rs.querySelectorAll('[class*="multi-value__label"], [class*="multiValue"] > div:first-child')]
        .map(e => clean(e.innerText)).filter(Boolean);
      if (chips.length) return chips.join('; ');
      const one = rs.querySelector('[class*="single-value"], [class*="singleValue"]');
      return one ? clean(one.innerText) : '';  // only the placeholder: nothing picked
    }
    const box = el.closest('[data-automation-id^="formField"], [class*="select__control"], [class*="container"]') || el.parentElement;
    const shown = box && box.querySelector('[data-automation-id=selectedItem], [class*="single-value"], [class*="singleValue"]');
    if (shown) return clean(shown.innerText);
    return el.value ? clean(el.value) : null;
  }
  return null;
}
"""


def _kept(page, f: Field, value: str) -> bool | None:
    """Does the dropdown show the pick? None: it can't be told from the page (left unchecked)."""
    try:
        shown = page.evaluate(SHOWN_CHOICE_JS, f.selector)
    except Exception:
        return None
    if shown is None:
        return None
    picked = _last_pick.get("text") or value.split(SEP)[-1]  # the site's wording of the pick (ai_pick may reword)
    want = re.sub(r"[^a-z0-9]+", "", picked.lower())
    got = re.sub(r"[^a-z0-9]+", "", shown.lower())
    return bool(got) and (want in got or got in want)


def fill(page, plan: FillPlan, answers: dict, resume_path=None, cover_letter_path=None,
         drafted: set | None = None) -> list[str]:
    """Fill known profile values and C's answers; upload files; never click submit.
    Returns what couldn't be filled (dropdowns mostly), for the Review page."""
    problems = []
    by_sel = {f.selector: f for f in plan.known_fields}
    by_sel.update({q.field.selector: q.field for q in plan.questions})
    for sel, value in {**plan.known, **answers}.items():
        f = by_sel.get(sel)
        if f and value not in (None, ""):
            try:
                _last_pick["text"] = None
                problem = fieldfix.set_checked(page, f, str(value), _set)  # saved fix, else Claude's pick, saved
                if not problem and f.field_type in DROPDOWNS and _kept(page, f, str(value)) is False:
                    _close_dropdown(page)
                    _set(page, f, str(value))  # the site lost the pick (its menu closed under the click): once more
                    if _kept(page, f, str(value)) is False:
                        problem = (f"Picked “{value}” for “{f.label}”, but the site didn't keep it. "
                                   "Choose it in the tab yourself.")
                if problem:
                    problems.append(problem)
            except ChoiceNotFound as e:
                problems.append(f"Couldn't pick “{value}” for “{f.label}” ({e}). Choose it in the tab yourself."
                                + (f" A copy of the page was saved to {e.saved} if you want to send it in." if e.saved else ""))
            except Exception as e:  # best effort; C sees the empty field and fills it
                if f.field_type in DROPDOWNS:
                    _close_dropdown(page)
                    why = (str(e).strip().splitlines() or [""])[0][:120]
                    saved = snapshot(page, f"dropdown-{f.label}")
                    problems.append(f"Couldn't pick “{value}” for “{f.label}” ({e.__class__.__name__}: {why}). "
                                    "Choose it in the tab yourself."
                                    + (f" A copy of the page was saved to {saved} if you want to send it in." if saved else ""))
    if resume_path and plan.resume_selector:
        page.set_input_files(plan.resume_selector, str(resume_path))
    if cover_letter_path and plan.cover_selector:
        page.set_input_files(plan.cover_selector, str(cover_letter_path))
    for sel in drafted or ():
        page.eval_on_selector(sel, "e => { e.style.outline = '3px solid #ffcc00'; "
                                   "e.title = 'Drafted by the job applier: check before submitting'; }")
    return problems




def prefill_values(plan: FillPlan) -> dict:
    """What can be typed in before C reviews: profile, auto answers, saved answers on text fields, and the
    previous answer to each writing question. Unconfirmed choice fields wait for the review (they can't be cleared)."""
    out = dict(plan.known)
    for q in plan.questions:
        lk = q.lookup
        if q.no_memory or lk is None or not lk.answer:
            continue
        if lk.auto or q.guess_note or q.changed_rule or q.field.field_type not in CHOICE_TYPES:
            out[q.field.selector] = lk.answer  # Claude's guesses go in too: you see them flagged on Review
    return out


def read_values(page, fields: list) -> dict:
    out = {}
    for f in fields:
        if f.field_type in ("radio", "checkbox", "file", "listbox", "checkbox_group", "buttons"):
            continue
        if f.field_type == "date_parts":
            out.update(read_current(page, [f]))
            continue
        try:
            out[f.selector] = page.input_value(f.selector, timeout=3000)
        except Exception:
            out[f.selector] = ""
    return out


def clear_values(page, fields: list) -> None:
    for f in fields:
        if f.field_type == "date_parts":  # each section, by key (Workday throws away a pasted "")
            for i, _ in enumerate(page.evaluate(DATE_PARTS_JS, f.selector)):
                try:
                    _press(page, f'[data-aja-dp="{i}"]')
                    page.keyboard.press("ControlOrMeta+A")
                    page.keyboard.press("Backspace")
                except Exception:
                    pass
            continue
        if f.field_type not in CHOICE_TYPES and f.field_type != "file":
            try:
                page.fill(f.selector, "", timeout=3000)
            except Exception:
                pass


TAB_CLOSED = "The tab was closed. Prepare it again."


def is_manual(job) -> bool:
    url = job["apply_url"] or job["url"]
    return bool(is_blocked(url) or (dict(job).get("apply_mode") == "manual"))


# ---- toolbar on LinkedIn, Handshake, Indeed and Glassdoor pages (see app/onsite.py) ----
_TOOLBAR_JS = r"""
(() => {
  if (window.top !== window || window.__ajaToolbar) return;
  const hosts = __HOSTS__;
  const h = location.hostname;
  if (hosts && !hosts.some(d => h === d || h.endsWith('.' + d))) return;
  window.__ajaToolbar = true;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  window.__ajaStatus = t => { const m = document.getElementById('aja-msg'); if (m) m.textContent = t; };
  const build = () => {
    if (document.getElementById('aja-bar')) return;
    const bar = document.createElement('div');
    bar.id = 'aja-bar';
    bar.style.cssText = 'position:fixed;right:12px;bottom:12px;z-index:2147483647;background:#fff;border:1px solid #888;' +
      'border-radius:8px;padding:6px 8px;font:13px sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.25);max-width:320px';
    const btn = (id, label, fn) => { const b = document.createElement('button'); b.id = id; b.type = 'button';
      b.textContent = label; b.style.cssText = 'margin-right:4px;cursor:pointer';
      b.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); window.__ajaStatus('Working…'); fn(); }); bar.appendChild(b); };
    btn('aja-fill', 'Fill this step', () => window.ajaFill());
    btn('aja-add', 'Add this job', () => window.ajaAdd());
    btn('aja-save', 'Save page', () => window.ajaSave());
    const msg = document.createElement('div'); msg.id = 'aja-msg'; msg.style.marginTop = '4px'; bar.appendChild(msg);
    document.body.appendChild(bar);
  };
  if (document.body) build(); else document.addEventListener('DOMContentLoaded', build);
  // When C clicks Next / Review / Submit on a step the app filled, read that step's answers before it goes away.
  const read = __READ__;
  window.__ajaRead = fs => { const o = {}; for (const f of fs) { const v = read(f); if (v !== null) o[f.selector] = v; } return o; };
  document.addEventListener('click', e => {
    const fields = window.__ajaFields;
    if (!fields || !e.target.closest) return;
    const b = e.target.closest('button, [role=button], input[type=submit]');
    if (!b || b.closest('#aja-bar')) return;
    const text = clean(b.tagName === 'INPUT' ? b.value : (b.innerText || b.getAttribute('aria-label')));
    if (!/^(next|continue|review|submit)\b/i.test(text)) return;
    const root = document.querySelector('[data-aja-root]');
    if (root && !root.contains(b)) return;
    // __ajaFields stays set: if the site rejects the step, C fixes it and clicks Next again.
    window.ajaNext(window.__ajaRead(fields));
  }, true);
})();
"""


# One field's current value as C would answer it ({selector, type} -> text), or null if it isn't on the page.
# Radios give the checked option's label, checkboxes "Yes" or "", selects the chosen option's text, checkbox groups
# the ticked options joined by "; " (drawn rows only), split dates "15/05/2027" in the box's own order.
READ_JS = r"""
(f) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  try {
    if (f.type === 'radio') {
      if (!document.querySelector(f.selector)) return null;
      const c = document.querySelector(f.selector + ':checked');
      const l = c && ((c.id && document.querySelector(`label[for="${CSS.escape(c.id)}"]`)) || c.closest('label'));
      return c ? clean((l || {}).innerText || c.value) : '';
    }
    const el = document.querySelector(f.selector);
    if (!el) return null;
    if (f.type === 'checkbox') return el.checked ? 'Yes' : '';
    if (f.type === 'buttons') { const b = el.querySelector('[aria-pressed=true], [role=radio][aria-checked=true]'); return b ? clean(b.innerText) : ''; }
    if (f.type === 'checkbox_group') return Array.from(el.querySelectorAll('input[type=checkbox]')).filter(c => c.checked)
      .map(c => clean(((c.id && document.querySelector(`label[for="${CSS.escape(c.id)}"]`)) || c.closest('label') || {}).innerText || c.value)).join('; ');
    if (f.type === 'date_parts') {
      const wrap = el.closest('[data-automation-id="dateInputWrapper"]') || el.parentElement;
      const parts = Array.from(wrap.querySelectorAll('input')).filter(x => /^dateSection(Day|Month|Year)-input$/.test(x.getAttribute('data-automation-id') || ''));
      return parts.every(x => x.value) ? parts.map(x => x.value).join('/') : '';
    }
    if (el.tagName === 'SELECT') {
      const o = el.options[el.selectedIndex];
      if (!o || el.value === '' || (el.selectedIndex === 0 && /^(select|choose|--|please)/i.test(clean(o.text)))) return '';
      return clean(o.text);
    }
    return el.value;
  } catch (e) { return null; }
}
"""


def toolbar_script(hosts: list[str] | None) -> str:
    """The init script for the in-page toolbar. hosts=None shows it on every page (tests)."""
    import json
    return _TOOLBAR_JS.replace("__HOSTS__", json.dumps(hosts)).replace("__READ__", READ_JS.strip())


def read_current(page, fields) -> dict:
    """What each field holds now, choice fields included (see READ_JS)."""
    spec = [{"selector": f.selector, "type": f.field_type} for f in fields if f.field_type != "file"]
    vals = page.evaluate("fs => fs.map(f => [f.selector, (" + READ_JS.strip() + ")(f)])", spec)
    out = {sel: v for sel, v in vals if v is not None}
    for f in fields:  # a virtual list only draws some rows: walk it for ticks further down
        if f.field_type == "checkbox_group" and f.selector in out:
            try:
                out[f.selector] = MULTI_SEP.join(r["text"] for r in _walk_group(page, f) if r["checked"])
            except Exception:
                pass
    return out


def mark_for_review(page, selectors) -> None:
    for sel in selectors:
        try:
            page.eval_on_selector(sel, "e => { e.style.outline = '3px solid #ffcc00'; "
                                       "e.title = 'Check this before you continue'; }")
        except Exception:
            pass


def mark_flagged(page, notes: dict) -> None:
    """Claude's answers C should check (guesses, drafts, doubts, changed rules): orange, the reason on hover."""
    for sel, note in (notes or {}).items():
        try:
            page.eval_on_selector(sel, "(e, t) => { e.style.outline = '3px solid #ff8800'; e.title = t; }", note)
        except Exception:
            pass


# ---- visible browser, owned by one worker thread (Playwright sync objects are thread-bound) ----
MINIMIZED_ARGS = ["--start-minimized"]  # the window stays out of C's way; Show tab on Review brings it forward


def _default_launcher(p, profile_dir: str):
    kw = {"headless": False, "args": MINIMIZED_ARGS}
    try:
        return p.chromium.launch_persistent_context(profile_dir, channel="chrome", **kw)
    except Exception:
        exe = shutil.which("google-chrome") or shutil.which("chromium")
        if exe:
            try:
                return p.chromium.launch_persistent_context(profile_dir, executable_path=exe, **kw)
            except Exception:
                pass
        return p.chromium.launch_persistent_context(profile_dir, **kw)


def _restore_window(page) -> None:
    """Un-minimize the browser window holding this page. Best effort: never raises."""
    try:
        cdp = page.context.new_cdp_session(page)
        try:
            win = cdp.send("Browser.getWindowForTarget")["windowId"]
            cdp.send("Browser.setWindowBounds", {"windowId": win, "bounds": {"windowState": "normal"}})
        finally:
            cdp.detach()
    except Exception:
        pass


def _with_sections(page, problems, sections):
    if sections is None:
        return problems
    from .sections import SectionReport, fill_sections
    try:
        return problems, fill_sections(page, *sections)
    except Exception as e:  # never lose the rest of the page's fill over the sections
        return problems, SectionReport(problems=[f"Couldn't fill Education / Work Experience ({e.__class__.__name__}). "
                                                 "Fill them in the tab yourself."])


class BrowserSession:
    """Runs every browser action on one thread. Relaunches the browser if it was closed or failed to start."""

    def __init__(self, launcher=_default_launcher, assistant=None, hosts="default"):
        self._launcher = launcher
        self._assistant = assistant  # onsite.OnsiteAssistant: handles the toolbar's buttons
        if hosts == "default":
            from .onsite import ONSITE_HOSTS
            hosts = ONSITE_HOSTS
        self._hosts = hosts
        self._q: queue.Queue = queue.Queue()
        self._pages: dict[int, object] = {}
        self._recs: dict[int, list] = {}  # what C did on a paused page (watch_page / recorded)
        self._watching: set[int] = set()
        self._closed = True
        self._fatal: Exception | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _mark_closed(self, *_):
        self._closed = True

    def _run(self):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                ctx = None
                while True:
                    try:
                        fn, fut = self._q.get(timeout=0.25)
                    except queue.Empty:
                        self._pump(ctx)
                        continue
                    if fn is None:
                        break
                    try:
                        if ctx is None or self._closed:
                            self._pages.clear()
                            ctx = self._launcher(p, str(data_dir() / "browser"))
                            self._closed = False
                            ctx.on("close", self._mark_closed)
                            self._install(ctx)
                        fut.set_result(fn(ctx))
                    except Exception as e:
                        fut.set_exception(e)
                if ctx is not None and not self._closed:
                    ctx.close()
        except Exception as e:  # Playwright itself unusable: fail every waiting and future call
            self._fatal = e
            while not self._q.empty():
                _, fut = self._q.get_nowait()
                if fut:
                    fut.set_exception(e)

    def _pump(self, ctx) -> None:
        """Sync Playwright only delivers toolbar clicks while this thread is inside a Playwright call."""
        if self._assistant is None or ctx is None or self._closed:
            return
        try:
            pages = ctx.pages
            if pages:
                pages[0].wait_for_timeout(1)
        except Exception:
            pass

    def _install(self, ctx) -> None:
        a = self._assistant
        if a is None:
            return
        script = toolbar_script(self._hosts)
        ctx.expose_binding("ajaFill", lambda source: a.fill(source["page"]))
        ctx.expose_binding("ajaAdd", lambda source: a.add(source["page"]))
        ctx.expose_binding("ajaSave", lambda source: a.save(source["page"]))
        ctx.expose_binding("ajaNext", lambda source, values: a.next(source["page"], values))
        ctx.add_init_script(script)
        for pg in ctx.pages:  # pages already open when the browser started
            try:
                pg.evaluate(script)
            except Exception:
                pass

    def open_site(self, url: str) -> None:
        """Open a page C asked for (LinkedIn or Handshake jobs) in a new tab."""
        def go(ctx):
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded")
            _restore_window(page)
            page.bring_to_front()
        self.call(go)

    def alive(self) -> bool:
        return self._thread.is_alive() and self._fatal is None

    def call(self, fn, timeout=90):
        if self._fatal:
            raise RuntimeError(f"Browser unavailable: {self._fatal}")
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result(timeout=timeout)

    def close(self):
        self._q.put((None, None))

    def open_job(self, job, prefer_autofill: bool = False) -> list[Field] | None:
        """Open the application; return its fields, or None when C must fill it by hand.

        A job marked "_continue" (the Continue button) picks up from its tab as C left it, e.g. after fixing an
        error or verifying their email, signing in again if needed; only when that tab shows no form does it
        start over from the job's link."""
        url = job["apply_url"] or job["url"]
        cont = bool(dict(job).get("_continue"))

        def go(ctx):
            page = self._pages.get(job["id"])
            if is_manual(job):
                if page is None or page.is_closed():
                    page = self._pages[job["id"]] = ctx.new_page()
                page.goto(url)  # opened for C to use by hand; nothing is read or filled
                return None
            if cont and page is not None and not page.is_closed() and not is_blocked(page.url):
                page, fields = self._advance(page, job, wait_ms=3000, prefer_autofill=prefer_autofill)
                if looks_like_application(fields) or needs_sign_in(fields):
                    return fields
            if page is None or page.is_closed():
                page = self._pages[job["id"]] = ctx.new_page()
            _trace("goto.job", job=job["id"], url=_trace_url(url), cont=cont,
                   was=_page_url(page) if page is not None else "")
            page.goto(url, wait_until="domcontentloaded")
            if is_blocked(page.url):  # redirected to a site that forbids automation
                return None
            page.wait_for_timeout(1500)
            page, fields = self._advance(page, job, prefer_autofill=prefer_autofill)
            if is_blocked(page.url):
                return None
            return fields

        def go_and_read_choices(ctx):
            fields = go(ctx)
            if fields and not needs_sign_in(fields):
                fields = self._remembered(self._pages[job["id"]], fields)
                enrich_options(self._pages[job["id"]], fields)
            return fields
        return self.call(go_and_read_choices, timeout=300)

    def _advance(self, page, job, wait_ms: int = 10000, prefer_autofill: bool = False):
        """From where the tab is: click through to the form and sign in when asked. Keeps self._pages current."""
        page, fields = reach_form(page, wait_ms=wait_ms, prefer_autofill=prefer_autofill)
        email = account_email() if needs_sign_in(fields) else ""
        if email:
            host = site_host(page.url)
            made = has_account(host)
            page, fields = sign_in(page, email, known_passwords(host),
                                   None if made else (lambda pw: remember_account(host, email, pw, job["id"])),
                                   wait_ms=wait_ms)
        if self._pages.get(job["id"]) is not page:  # Apply opened the form in a new tab: use that one
            old = self._pages.get(job["id"])
            self._pages[job["id"]] = page
            if old is not None and not old.is_closed():
                old.close()
        return page, fields

    def signed_out(self, job_id: int) -> bool:
        """Does the job's tab show a sign-in form (a password box) instead of the application? Sites sign you out
        after a while without activity, and the next click or Save lands on their sign-in page."""
        def go(ctx):
            page = self._page(job_id)
            for _ in range(3):
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                    return needs_sign_in(scan_form_anywhere(page))
                except Exception:  # still navigating
                    page.wait_for_timeout(1500)
            return False
        return self.call(go, timeout=60)

    def sign_back_in(self, job) -> list:
        """Signed out: sign in again on the job's tab with the account the app knows for the site (never a new
        one), and get back to the application (clicking Apply again if the site went back to the posting). Returns
        the fields that then show (a password box among them: signing in didn't work)."""
        def go(ctx):
            page = self._page(job["id"])
            page, fields = reach_form(page, wait_ms=5000)
            if needs_sign_in(fields):
                email, pws = account_email(), known_passwords(site_host(page.url))
                if not (email and pws):
                    return fields
                page, fields = sign_in(page, email, pws, None)
            old = self._pages.get(job["id"])
            if old is not page:
                self._pages[job["id"]] = page
                if old is not None and not old.is_closed():
                    old.close()
            if fields and not needs_sign_in(fields):
                fields = self._remembered(page, fields)
                enrich_options(page, fields)
            return fields
        return self.call(go, timeout=300)

    def fill_job(self, job_id: int, plan: FillPlan, answers: dict, resume_path, cover_letter_path=None,
                 drafted=None, sections=None):
        """Returns problems, or (problems, SectionReport) when sections=(education, work) is given."""
        def go(ctx):
            page = self._pages.get(job_id)
            if page is None or page.is_closed():
                raise RuntimeError(TAB_CLOSED)
            return _with_sections(page, fill(page, plan, answers, resume_path, cover_letter_path, drafted), sections)
        return self.call(go, timeout=300)

    def _page(self, job_id):
        page = self._pages.get(job_id)
        if page is None or page.is_closed():
            raise RuntimeError(TAB_CLOSED)
        return page

    def prefill_job(self, job_id: int, plan: FillPlan, values: dict, resume_path, sections=None):
        """Type in what is already known (see prefill_values) and upload the resume. Never submits.
        With sections=(education, work), also fills those entries and returns (problems, SectionReport)."""
        def go(ctx):
            page = self._page(job_id)
            return _with_sections(page, fill(page, plan, values, resume_path), sections)
        return self.call(go, timeout=300)

    def submit(self, job_id: int) -> str:
        """Press the final Submit once (trusted jobs only; see submit_application)."""
        return self.call(lambda ctx: submit_application(self._page(job_id)), timeout=120)

    def submit_baseline(self, job_id: int) -> tuple:
        """What the job's last page says before Submit (see submit_baseline)."""
        return self.call(lambda ctx: submit_baseline(self._page(job_id)), timeout=30)

    def submit_state(self, job_id: int, before) -> str:
        """Whether the job's tab shows that Submit went through (see submit_state)."""
        return self.call(lambda ctx: submit_state(self._page(job_id), before), timeout=30)

    def submit_code(self, job_id: int, code: str) -> str:
        """After Submit the site asked for the emailed code: type it and send it (see enter_emailed_code)."""
        return self.call(lambda ctx: enter_emailed_code(self._page(job_id), code), timeout=120)

    def email_step(self, job_id: int) -> str | None:
        """Whether the job's tab asks to verify your email: "code", "link" or None (see email_step)."""
        return self.call(lambda ctx: email_step(self._page(job_id)), timeout=30)

    def finish_email_step(self, job, code: str | None = None, link: str | None = None):
        """Before the form, the site asked to verify your email: type the emailed code (or open the emailed link in a
        new tab of the same browser, then reload the job's tab), then go on to the form like open_job, signing in
        again when asked. Returns the fields there (empty when no form showed)."""
        if link is not None and urlsplit(link).scheme not in ("http", "https", "file"):
            raise ValueError("Only web links are opened.")

        def go(ctx):
            page = self._page(job["id"])
            if code is not None:
                if not type_code(page, code):
                    return []
                page.wait_for_timeout(2500)
            else:
                tab = ctx.new_page()
                try:
                    link_confirmed(tab, link)
                finally:
                    tab.close()
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
            page, fields = self._advance(page, job, wait_ms=5000)
            if fields and not needs_sign_in(fields):
                fields = self._remembered(page, fields)
                enrich_options(page, fields)
            return fields
        return self.call(go, timeout=300)

    def confirm_link(self, job_id: int, url: str) -> str:
        """After Submit the site emailed a link to confirm the application: open it in a new tab of the same browser
        and close the tab. "submitted" when the page it opened says it worked, else "unconfirmed". The job's tab is
        left as it is (reloading the page that Submit led to could send the application again)."""
        if urlsplit(url or "").scheme not in ("http", "https", "file"):
            raise ValueError("Only web links are opened.")

        def go(ctx):
            self._page(job_id)
            tab = ctx.new_page()
            try:
                return "submitted" if link_confirmed(tab, url) else "unconfirmed"
            finally:
                tab.close()
        return self.call(go, timeout=120)

    def fix_site_errors(self, job_id: int, items, fixer=None):
        """Next was refused: fix what the site flagged where a safe fix exists (see fieldfix.fix_flagged)."""
        def go(ctx):
            page = self._page(job_id)
            pending, flagged = fieldfix.fix_flagged(page, items, fixer)
            return pending, flagged, fieldfix.page_alerts(page)
        return self.call(go, timeout=300)

    def next_page(self, job_id: int):
        """Move the job's tab to the application's next page. Returns (outcome, fields): see next_page()."""
        def go(ctx):
            page = self._page(job_id)
            outcome, page, fields = next_page(page)
            if self._pages.get(job_id) is not page:
                self._pages[job_id] = page
            if outcome == "next":
                fields = self._remembered(page, fields)
                enrich_options(page, fields)
            return outcome, fields
        return self.call(go, timeout=300)

    def snapshot_page(self, job_id: int) -> dict:
        """A short summary of the job's tab for Claude (see page_snapshot)."""
        return self.call(lambda ctx: page_snapshot(self._page(job_id)))

    def page_html(self, job_id: int) -> str:
        """The job's tab as HTML, kept with a failure for Diagnose and fix (redacted before Claude reads it)."""
        return self.call(lambda ctx: self._page(job_id).content(), timeout=10)

    def locate_question(self, job_id: int, question: str) -> str | None:
        """Whether a question Claude says the scan missed can be found on the tab by its wording: the site's host
        when it can (so it can be remembered for that site), else None."""
        def go(ctx):
            page = self._page(job_id)
            return site_host(page.url) if locate_fields(page, question) else None  # "" for a local file
        return self.call(go)

    def _remembered(self, page, fields: list) -> list:
        """The scan plus the questions remembered for this site."""
        from . import db
        try:
            rules = db.question_rules(site_host(page.url))
        except Exception:
            return fields
        return with_remembered(page, fields, rules) if rules else fields

    def page_map(self, job_id: int, fields: list) -> tuple:
        """The tab's page map (see pagemap.page_map) and which map control each scanned field belongs to."""
        from . import pagemap

        def go(ctx):
            page = self._page(job_id)
            pm = pagemap.page_map(page)
            return pm, pagemap.link_fields(page, fields)
        return self.call(go)

    def fill_more(self, job_id: int, plan: FillPlan, values: dict) -> list:
        """Fill values for questions found after the first fill (follow-ups). No uploads; never submits."""
        return self.call(lambda ctx: fill(self._page(job_id), plan, values), timeout=300)

    def act_on_page(self, job_id: int, action: str, button: str | None = None, fills=(), on_create=None):
        """Do what was decided for an unrecognized page. Returns (outcome, fields) like next_page.
        "click": type fills [(label, value)] (never into a password box), then press the control with that exact
        text (never a Submit-like one, ValueError).
        "sign_in": sign in with a password the app already saved for this site.
        "create_account": like sign_in, but creates the account when no saved password works; on_create(password)
        saves the generated password before the click, as at Apply time."""
        if action == "click" and is_final_text(button or ""):
            raise ValueError(f"Won't press “{button}”: only you submit applications.")

        def go(ctx):
            page = self._page(job_id)
            if action == "click":
                fill_by_label(page, fills)
                outcome, page, fields = click_and_follow(page, button or "")
            elif action in ("sign_in", "create_account"):
                host, email = site_host(page.url), account_email()
                pws = known_passwords(host)
                creating = action == "create_account" and on_create is not None
                if not email or not (pws or creating):
                    return "stuck", []
                page, fields = sign_in(page, email, pws, on_create if creating else None)
                outcome = "next" if fields and not needs_sign_in(fields) else "stuck"
            else:
                raise ValueError(f"Unknown action {action!r}")
            self._pages[job_id] = page
            if outcome == "next":
                fields = self._remembered(page, fields)
                enrich_options(page, fields)
            return outcome, fields
        return self.call(go, timeout=300)

    def open_link(self, job_id: int, url: str):
        """Open a verification link from C's email in a new tab of the same browser (so the site sees the same
        sign-in), close that tab once it has loaded, then reload the job's tab and read it like read_tab."""
        if urlsplit(url or "").scheme not in ("http", "https", "file"):
            raise ValueError("Only web links are opened.")

        def go(ctx):
            page = self._page(job_id)
            tab = ctx.new_page()
            try:
                tab.goto(url, wait_until="domcontentloaded", timeout=45000)
                try:
                    tab.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass  # some pages keep polling: loaded is enough
            finally:
                tab.close()
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            return self._read_now(page)
        return self.call(go, timeout=120)

    def do_steps(self, job_id: int, steps, resume_path=None):
        """Run C's checked steps (see run_steps) in the job's tab, then read it like read_tab."""
        def go(ctx):
            page = run_steps(self._page(job_id), steps, resume_path)
            self._pages[job_id] = page
            return self._read_now(page)
        return self.call(go, timeout=300)

    def _read_now(self, page):
        """What the tab shows now: "next" with questions to prepare, "final" for the Submit-only page, else
        "unknown" (a sign-in page included, whatever its button says)."""
        fields = scan_form_anywhere(page)
        if fields:
            fields = wait_until_stable(page, scan_form_anywhere(page))
        if fields and not is_gate(fields) and not needs_sign_in(fields):
            fields = self._remembered(page, fields)
            enrich_options(page, fields)
            return "next", fields
        if needs_sign_in(fields):  # a sign-in form's button is often worded "Submit": never the last page
            return "unknown", []
        info = _next_info(page)
        if info and info["final"] and not info["next"]:
            return "final", []
        return "unknown", []

    def read_tab(self, job_id: int):
        """After C handled a page in the tab: what is there now. Returns (outcome, fields) like next_page:
        "next" with questions to prepare, "final" for the Submit-only page, else "unknown"."""
        return self.call(lambda ctx: self._read_now(self._page(job_id)), timeout=120)

    def posting_closed(self, job_id: int) -> bool:
        """The job's tab says the posting no longer takes applications."""
        return self.call(lambda ctx: says_closed(self._page(job_id).evaluate(
            "() => document.body ? document.body.innerText : ''")))

    def site_blocked(self, job_id: int) -> bool:
        """The job's tab shows the site's "Access Denied" page (a bot wall) instead of the job."""
        return self.call(lambda ctx: says_blocked(self._page(job_id).evaluate(
            "() => document.body ? document.body.innerText : ''")))

    def captcha_shown(self, job_id: int) -> bool:
        return self.call(lambda ctx: has_captcha(self._page(job_id)))

    def show_tab(self, job_id: int) -> None:
        """C pressed Show tab: restore the window and bring the job's tab to the front. Only C's action does this."""
        def go(ctx):
            page = self._page(job_id)
            _restore_window(page)
            page.bring_to_front()
        self.call(go)

    def watch_page(self, job_id: int) -> None:
        """While C handles a paused page in the tab: record their clicks and what they type (never passwords),
        across page loads, until recorded() reads it."""
        def go(ctx):
            page = self._page(job_id)
            self._recs[job_id] = []
            if job_id not in self._watching:
                self._watching.add(job_id)
                page.expose_function("ajaRecord", lambda e: self._recs.setdefault(job_id, []).append(e))
                page.add_init_script(RECORD_JS)
            page.evaluate(RECORD_JS)
        self.call(go)

    def recorded(self, job_id: int) -> list[dict]:
        """What C did in the tab since watch_page; read once."""
        def go(ctx):
            page = self._pages.get(job_id)
            if page is not None and not page.is_closed():
                try:
                    page.wait_for_timeout(100)  # deliver events still on their way
                except Exception:
                    pass
            return self._recs.pop(job_id, [])
        return self.call(go)

    def rescan(self, job_id: int) -> list:
        """The job's tab's fields once the page stops changing, dropdown choices included."""
        def go(ctx):
            page = self._page(job_id)
            return enrich_options(page, self._remembered(page, wait_until_stable(page, scan_form_anywhere(page))))  # late pieces too
        return self.call(go, timeout=300)

    def read_job(self, job_id: int, fields: list) -> dict:
        return self.call(lambda ctx: read_values(self._page(job_id), fields))

    def clear_job(self, job_id: int, fields: list) -> None:
        self.call(lambda ctx: clear_values(self._page(job_id), fields))


_session: BrowserSession | None = None


def session() -> BrowserSession:
    global _session
    if _session is None or not _session.alive():
        from .onsite import OnsiteAssistant
        _session = BrowserSession(assistant=OnsiteAssistant(session_getter=session))
    return _session
