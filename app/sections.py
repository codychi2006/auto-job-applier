"""Repeatable Education and Work Experience sections, filled from the experience library.

Pure helpers first (dates, degree titles, matching, which entries), then the browser part (find the sections,
press Add, fill each entry block).
"""
import re
from dataclasses import dataclass, field

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_month_year(text: str) -> tuple[int | None, int | None, bool]:
    """(month, year, present) from resume dates: "May 2026", "05/2026", "2026-05", "2026", "Present"."""
    t = (text or "").strip().lower()
    if not t:
        return None, None, False
    if re.search(r"\b(present|current|now|ongoing)\b", t):
        return None, None, True
    m = re.search(r"\b(\d{4})-(\d{1,2})\b", t)
    if m:
        return int(m.group(2)), int(m.group(1)), False
    m = re.search(r"\b(\d{1,2})/(\d{4})\b", t)
    if m:
        return int(m.group(1)), int(m.group(2)), False
    year = re.search(r"\b(19|20)\d{2}\b", t)
    month = next((n for name, n in MONTHS.items() if re.search(rf"\b{name}[a-z]*\.?", t)), None)
    return (month if year else None), (int(year.group(0)) if year else None), False


_DEGREE = re.compile(
    r"^\s*((?:bachelor|master|doctor|associate)(?:'?s)?(?: of [a-z]+(?: (?!in\b|of\b)[a-z]+(?=\s+in\b))?)?|"
    r"ph\.?\s?d\.?|m\.?\s?b\.?\s?a\.?|[bma]\.?\s?[sa]\.?(?:\s?e\.?)?|b\.?\s?eng\.?|m\.?\s?eng\.?)(?=[\s,]|$)", re.I)


def split_degree(title: str) -> tuple[str, str]:
    """("B.S.", "Computer Science") from "B.S. Computer Science"; ("", title) when no degree word leads."""
    t = (title or "").strip()
    m = _DEGREE.match(t)
    if not m:
        return "", t
    degree = m.group(1).strip()
    rest = re.sub(r"^[\s,:-]*(?:in|of)?\s+", "", t[m.end():]).strip(" ,")
    return degree, rest


_ABBR = {"eng": "engineering", "engr": "engineering", "sw": "software", "univ": "university", "dev": "developer",
         "mgr": "manager", "intl": "international", "corp": "", "inc": "", "llc": "", "co": "", "the": "",
         "of": "", "at": "", "and": ""}


def _words(s: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (s or "").lower().replace(".", "")):
        w = _ABBR.get(w, w)
        if w:
            out.add(w)
    return out


def similarity(a: str, b: str) -> float:
    """Shared words over the larger word set, with common abbreviations expanded (0..1)."""
    A, B = _words(a), _words(b)
    if not A or not B:
        return 0.0
    return len(A & B) / max(len(A), len(B))


MATCH = 0.6


@dataclass
class Entry:
    kind: str                 # "education" or "work"
    values: dict              # education: school, degree, field, gpa, start, end; work: title, company, location,
    present: bool = False     #   start, end, description
    label: str = ""           # shown on the Review page
    note: str | None = None   # e.g. Company was set to "Personal Project"
    id: int | None = None


def _bullets(b) -> str:
    if isinstance(b, (list, tuple)):
        return "\n".join(x for x in b if x)
    return (b or "").strip()


def _education(e) -> Entry:
    degree, fld = (e["degree"] or "").strip(), (e["field_of_study"] or "").strip()
    if not degree and not fld:
        degree, fld = split_degree(e["title"])
    v = {"school": e["org"] or "", "degree": degree, "field": fld, "gpa": (e["gpa"] or "").strip(),
         "start": e["start"] or "", "end": e["end"] or ""}
    when = "–".join(x for x in (e["start"], e["end"]) if x)
    return Entry("education", v, False, ", ".join(x for x in (e["title"], e["org"], when) if x), id=e["id"])


def _work(e) -> Entry:
    note = None
    company = e["org"] or ""
    if not company and e["kind"] in ("project", "leadership"):
        company = "Personal Project" if e["kind"] == "project" else e["title"]
        note = f"Company set to “{company}” for “{e['title']}” (it has no organization)."
    v = {"title": e["title"] or "", "company": company, "location": (e["location"] or "").strip(),
         "start": e["start"] or "", "end": e["end"] or "", "description": _bullets(e["bullets"])}
    present = parse_month_year(e["end"] or "")[2]
    when = "–".join(x for x in (e["start"], e["end"]) if x)
    return Entry("work", v, present, ", ".join(x for x in (e["title"], company, when) if x), note, e["id"])


def entries_for(exps, extras: set) -> tuple[list[Entry], list[Entry], list[dict]]:
    """(education, work, offerable extras) from library rows on the resume. Work = jobs + ticked extras."""
    rows = [dict(e) for e in exps if e["on_resume"]]
    for r in rows:
        for k in ("degree", "field_of_study", "gpa", "location"):
            r.setdefault(k, "")
    edu = [_education(e) for e in rows if e["kind"] == "education"]
    work = [_work(e) for e in rows if e["kind"] == "work"]
    offer = [e for e in rows if e["kind"] in ("project", "leadership")]
    work += [_work(e) for e in offer if e["id"] in extras]
    return edu, work, offer


def skills_for(exps) -> list[str]:
    """Skills from the resume: the library's Skills entry ("Languages: Python, Java" lines included), or, when there
    is none, the skills listed on the resume's other entries. De-duplicated, in order."""
    rows = [dict(e) for e in exps if e["on_resume"]]

    def split(text):
        out = []
        for line in (text or "").splitlines():
            line = line.split(":", 1)[1] if ":" in line else line
            out += [x.strip(" .-•\t") for x in re.split(r"[,;|]", line)]
        return [x for x in out if x]
    found = []
    for r in rows:
        if r["kind"] == "skill":
            found += split(r.get("skills")) + split(_bullets(r.get("bullets")))
    if not found:
        for r in rows:
            found += split(r.get("skills"))
    seen, out = set(), []
    for x in found:
        if x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


# ---- browser: find the sections, press Add, fill each entry block ----
@dataclass
class SectionReport:
    filled: list = field(default_factory=list)     # entries put into empty blocks
    fixed: list = field(default_factory=list)      # entries already on the form (close match): empty fields filled
    unmatched: list = field(default_factory=list)  # blocks on the form that match nothing in the library
    problems: list = field(default_factory=list)   # what couldn't be filled
    notes: list = field(default_factory=list)      # e.g. Company set to "Personal Project"
    kinds: list = field(default_factory=list)      # sections on the page: "education", "work", "skills"
    skills_added: list = field(default_factory=list)
    skills_missing: list = field(default_factory=list)  # the site had no choice with that exact name

    def any(self) -> bool:
        return bool(self.kinds or self.filled or self.fixed or self.unmatched or self.problems or self.notes
                    or self.skills_added or self.skills_missing)


SECTION_ATTR = "data-aja-section"

FIND_JS = r"""
() => {
  // Marks each section container (data-aja-sec), its entry blocks (data-aja-block="kind-i") and the fields inside
  // each block (data-aja-f="kind-i-key"; dates split into key_m / key_y). Returns what each block holds now.
  const clean = s => (s || '').replace(/[*\s]+/g, ' ').trim();
  const shown = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const AID = {work: 'workExperienceSection', education: 'educationSection'};
  const HEAD = {work: /^(work experience|employment( history)?|experience)$/i, education: /^education$/i, websites: /^(websites?|links)$/i};
  const BLOCK_HEAD = {work: /^(work experience|employment|experience)\s*\d+$/i, education: /^education\s*\d+$/i, websites: /^(websites?|links?)\s*\d+$/i};
  const KEYS = {
    websites: [['url', 'url', /url|website|link/i]],
    work: [['title', 'jobTitle', /job title|position title|^title|^position/i], ['company', 'company|companyName', /company|employer|organization/i],
           ['location', 'location', /location|city/i], ['current', 'currentlyWorkHere', /currently work/i],
           ['start', 'startDate', /^from|start date/i], ['end', 'endDate', /^to\b|end date/i],
           ['description', 'description|roleDescription', /description|responsibilit|summary/i]],
    education: [['school', 'school|schoolName', /school|university|college|institution/i], ['degree', 'degree', /^degree/i],
                ['field', 'fieldOfStudy', /field of study|major|discipline/i], ['gpa', 'gpa|gradeAverage', /gpa|overall result|grade/i],
                ['start', 'firstYearAttended', /^from|start|first year/i], ['end', 'lastYearAttended', /^to\b|end|last year|graduat/i]]};
  const addBtn = box => Array.from(box.querySelectorAll('button, [role=button]')).find(b =>
    shown(b) && (/^add( another)?$/i.test(clean(b.innerText || b.getAttribute('aria-label'))) || b.getAttribute('data-automation-id') === 'Add'));
  document.querySelectorAll('[data-aja-sec],[data-aja-block],[data-aja-f],[data-aja-add]').forEach(e => {
    ['data-aja-sec', 'data-aja-block', 'data-aja-f', 'data-aja-add'].forEach(a => e.removeAttribute(a)); });
  const out = {};
  for (const kind of ['work', 'education', 'websites']) {
    let box = AID[kind] ? document.querySelector(`[data-automation-id="${AID[kind]}"]`) : null;
    const byId = !!box;
    let h = null;
    if (!box) {
      h = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,legend,[role=heading]')).find(x => shown(x) && HEAD[kind].test(clean(x.innerText)));
      let up = 0;  // a few levels only: never the whole page
      for (let p = h && h.parentElement; p && p !== document.body && up < 4; p = p.parentElement, up++) if (addBtn(p)) { box = p; break; }
    }
    if (!box || !shown(box)) continue;
    box.setAttribute('data-aja-sec', kind);
    let blocks = kind === 'websites' ? [] : Array.from(box.querySelectorAll(kind === 'work' ? '[data-automation-id^="workExperience-"]' : '[data-automation-id^="education-"]'));
    if (!blocks.length) {  // no automation ids: the panel around each "Work Experience 1" style heading
      blocks = Array.from(box.querySelectorAll('h1,h2,h3,h4,h5,h6,legend,[role=heading]')).filter(x => BLOCK_HEAD[kind].test(clean(x.innerText)))
        .map(h => { let p = h.parentElement; while (p && p !== box && !p.querySelector('input,textarea,select,button[aria-haspopup]')) p = p.parentElement; return p; })
        .filter((p, i, a) => p && p !== box && a.indexOf(p) === i);
    }
    // A heading alone isn't a section, unless it heads its own group with an Add button (Workday's empty sections).
    const ownGroup = h && h.id && box.matches('[role=group]') && box.getAttribute('aria-labelledby') === h.id;
    if (!byId && !blocks.length && !ownGroup) { box.removeAttribute('data-aja-sec'); continue; }
    const labelOf = el => {
      if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return clean(l.innerText); }
      const w = el.closest('label'); if (w) return clean(w.innerText);
      const f = el.closest('[data-automation-id^="formField"]'); const fl = f && f.querySelector('label'); if (fl) return clean(fl.innerText);
      return clean(el.getAttribute('aria-label'));
    };
    const info = blocks.map((b, i) => {
      b.setAttribute('data-aja-block', `${kind}-${i}`);
      const fields = {};
      const ctrls = Array.from(b.querySelectorAll('input:not([type=hidden]), textarea, select, button[aria-haspopup=listbox]'));
      for (const [key, aid, re] of KEYS[kind]) {
        let wrap = b.querySelector(aid.split('|').map(a => `[data-automation-id="${a}"], [data-automation-id="formField-${a}"]`).join(', '));
        let el = wrap && (wrap.matches('input,textarea,select,button') ? wrap : null);
        if (!el && !wrap) el = ctrls.find(c => re.test(labelOf(c)) && !c.hasAttribute('data-aja-f'));
        const tag = (e, k) => { e.setAttribute('data-aja-f', `${kind}-${i}-${k}`); };
        const chips = e => { const c = e.closest('[data-automation-id^="formField"], [data-automation-id="multiSelectContainer"]');
          return c ? Array.from(c.querySelectorAll('[data-automation-id=selectedItem]')).map(x => clean(x.innerText)).filter(Boolean).join(', ') : ''; };
        const val = e => chips(e) || (e.type === 'checkbox' ? (e.checked ? 'on' : '') :
          (e.tagName === 'BUTTON' ? (/^select one$/i.test(clean(e.innerText)) ? '' : clean(e.innerText)) : (e.value || '')));
        const kindOf = e => e.type === 'checkbox' ? 'checkbox' : e.tagName === 'BUTTON' ? 'listbox' :
          (e.getAttribute('role') === 'combobox' || e.getAttribute('data-automation-id') === 'searchBox' ||
           e.closest('[data-automation-id="multiSelectContainer"]')) ? 'combobox' : (e.type === 'month' || e.type === 'date' ? e.type : 'text');
        if (key === 'start' || key === 'end') {
          const scope = wrap || (el && el.closest('[data-automation-id^="formField"], div'));
          const m = scope && scope.querySelector('[data-automation-id="dateSectionMonth-input"]');
          const y = scope && scope.querySelector('[data-automation-id="dateSectionYear-input"]');
          if (y) { if (m) { tag(m, key + '_m'); fields[key + '_m'] = {type: 'text', value: m.value || ''}; }
                   tag(y, key + '_y'); fields[key + '_y'] = {type: 'text', value: y.value || ''}; continue; }
          if (!el && wrap) el = wrap.querySelector('input');
        } else if (!el && wrap) el = wrap.querySelector('input, textarea, select, button[aria-haspopup=listbox]');
        if (!el) continue;
        tag(el, key);
        fields[key] = {type: kindOf(el), value: val(el)};
      }
      return fields;
    });
    out[kind] = {blocks: info, add: !!addBtn(box)};
    const a = addBtn(box); if (a) a.setAttribute('data-aja-add', kind);
  }
  return out;
}
"""

TAG_JS = r"""
(attr) => {
  document.querySelectorAll('[data-aja-sec]').forEach(box => {  // only fields inside recognised entry blocks
    box.querySelectorAll('[data-aja-block] :is(input, textarea, select, button[aria-haspopup=listbox], [role=combobox])').forEach(e => e.setAttribute(attr, box.getAttribute('data-aja-sec')));
  });
}
"""


SKILLS_JS = r"""
(attr) => {
  // The Skills box: Workday's search-and-click chips (formField-skills), or a plain text box labelled Skills.
  // Marks it data-aja-skill and tags it so it isn't asked as a question. -> {type, chips, value} or null.
  const clean = s => (s || '').replace(/[*\s]+/g, ' ').trim();
  const shown = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const LABEL = /^(((technical|key|relevant) )?skills( ?set)?|type to add skills)$/i;
  document.querySelectorAll('[data-aja-skill]').forEach(e => e.removeAttribute('data-aja-skill'));
  let el = null;
  const wd = document.querySelector('[data-automation-id="formField-skills"]');
  if (wd && shown(wd)) el = wd.querySelector('input:not([type=hidden]), textarea');
  if (!el) for (const c of document.querySelectorAll('input[type=text], input:not([type]), textarea')) {
    if (!shown(c)) continue;
    const l = (c.id && document.querySelector(`label[for="${CSS.escape(c.id)}"]`)) || c.closest('label') ||
              (c.closest('[data-automation-id^="formField"]') || {querySelector: () => null}).querySelector('label');
    if (l && LABEL.test(clean(l.innerText))) { el = c; break; }
  }
  if (!el) return null;
  el.setAttribute('data-aja-skill', '1'); el.setAttribute(attr, 'skills');
  const box = el.closest('[data-automation-id^="formField"], [data-automation-id="multiSelectContainer"]');
  const chipEls = box ? Array.from(box.querySelectorAll('[data-automation-id=selectedItem]')) : [];
  const chips = el.getAttribute('data-automation-id') === 'searchBox' || !!el.closest('[data-automation-id="multiSelectContainer"]');
  return {type: chips ? 'chips' : 'text', chips: chipEls.map(x => clean(x.innerText)), value: el.value || ''};
}
"""


def _skills_box(page):
    try:
        return page.evaluate(SKILLS_JS, SECTION_ATTR)
    except Exception:
        return None


_GENERIC = {"programming", "language", "languages", "framework", "library", "software", "development", "tool"}


def _skill_tokens(t: str) -> frozenset:
    """Words of a skill name, ignoring order, punctuation, a ".js" ending and words like "Programming Language".
    "C++" and "C#" keep their symbols, so they never equal "C"."""
    t = re.sub(r"[()]", " ", re.sub(r"\.js\b", "", (t or "").lower()))
    words = re.findall(r"[a-z0-9][a-z0-9+#]*(?:\.[a-z0-9+#]+)*", t)
    return frozenset(w for w in words if w not in _GENERIC)


def same_skill(mine: str, theirs: str) -> bool:
    """Whether a site's skill choice means the resume's skill ("C++" = "C++ Programming Language",
    "HTML/CSS" = "CSS HTML", "Express" = "Express.js"); "Java" is never "JavaScript"."""
    a, b = _skill_tokens(mine), _skill_tokens(theirs)
    return bool(a) and a == b


def _norm_skill(t: str) -> str:
    return re.sub(r"[\s.]+$", "", (t or "").strip().lower())


def _search_skill(page, sel: str, sk: str) -> list:
    """Type sk and press Enter, then wait for a fresh result list. Workday can leave the last skill's list open
    after a pick; Enter then only closes it instead of searching, which used to skip every other skill. So when no
    new results show, press Enter once more."""
    from .filler import OPTIONS_JS, _wait_for_options
    page.fill(sel, sk, timeout=3000)
    for _ in range(2):
        before = [o["text"] for o in page.evaluate(OPTIONS_JS)]
        page.press(sel, "Enter")
        opts = _wait_for_options(page, before, max_ms=2000)
        if opts and [o["text"] for o in opts] != before:
            return opts
    return opts


def fill_skills(page, skills: list, report) -> None:
    """Add each skill not on the page yet. Search-and-click boxes: type it, press Enter, click the result whose name
    means the same ("C++" picks "C++ Programming Language"; "Java" never picks "JavaScript"). A plain text box is filled only when empty."""
    from .filler import OPTIONS_JS, _click_option, _close_dropdown, ai_pick
    box = _skills_box(page)
    if not box or not skills:
        return
    report.kinds.append("skills")
    sel = '[data-aja-skill="1"]'
    if box["type"] == "text":
        if not box["value"].strip():
            page.fill(sel, ", ".join(skills), timeout=3000)
            report.skills_added += list(skills)
        return
    have = list(box["chips"])
    for sk in skills:
        if any(same_skill(sk, c) for c in have):
            continue
        try:
            opts = _search_skill(page, sel, sk)
            i = next((o_i for o_i, o in enumerate(opts) if _norm_skill(o["text"]) == _norm_skill(sk)), None)
            if i is None:  # same skill under the site's own name
                i = next((o_i for o_i, o in enumerate(opts) if same_skill(sk, o["text"])), None)
            if i is None and opts:  # Claude: the same skill under a name the words don't show ("Postgres" -> "PostgreSQL")
                pick = ai_pick("Skill", sk, [o["text"] for o in opts], strict=True)
                i = next((o_i for o_i, o in enumerate(opts) if o["text"] == pick), None) if pick else None
            if i is None:
                report.skills_missing.append(sk)
                _close_dropdown(page)
                page.fill(sel, "", timeout=3000)
                continue
            _click_option(page, i)
            page.wait_for_timeout(400)
            if page.evaluate(OPTIONS_JS):  # a multi-select list stays open
                _close_dropdown(page)
            now = _skills_box(page) or {"chips": []}
            got = [c for c in now["chips"] if c not in have]
            if got:
                report.skills_added.append(sk if same_skill(sk, got[0]) and _norm_skill(sk) == _norm_skill(got[0])
                                           else f"{sk} (as “{got[0]}”)")
                have += got
            else:
                report.skills_missing.append(sk)
        except Exception:
            report.skills_missing.append(sk)
            _close_dropdown(page)


def _find(page) -> dict:
    try:
        return page.evaluate(FIND_JS)
    except Exception:
        return {}


def tag_sections(page) -> None:
    """Mark every field inside an Education / Work Experience section, and the Skills box, so they aren't asked
    as normal questions."""
    if _find(page):
        page.evaluate(TAG_JS, SECTION_ATTR)
    _skills_box(page)


_IDENT = {"work": ("title", "company"), "education": ("school", "degree", "field"), "websites": ("url",)}


def _ident(kind, get) -> str:
    """Text an entry is matched by. A degree counts by its plain word ("B.S." and "Bachelor's Degree" -> Bachelor)."""
    from .filler import degree_candidates
    parts = []
    for k in _IDENT[kind]:
        v = get(k)
        if k == "degree" and v:
            v = degree_candidates(v)[-1]
        parts.append(v)
    return " ".join(parts).strip()


def _block_text(kind, fields) -> str:
    return _ident(kind, lambda k: fields.get(k, {}).get("value", ""))


def _entry_text(e: Entry) -> str:
    return _ident(e.kind, lambda k: e.values.get(k, ""))


def _date_text(month, year, typ) -> str:
    if typ == "month":
        return f"{year:04d}-{month or 1:02d}"
    if typ == "date":
        return f"{year:04d}-{month or 1:02d}-01"
    return f"{month:02d}/{year}" if month else str(year)


def _fill_block(page, kind: str, i: int, fields: dict, e: Entry, problems: list) -> None:
    """Fill the block's empty fields from the entry. Filled fields are never touched."""
    from .filler import ChoiceNotFound, Field, _choose, degree_candidates, type_into
    sel = lambda k: f'[data-aja-f="{kind}-{i}-{k}"]'
    for key, f in fields.items():
        if f["value"]:
            continue
        base = key.split("_")[0]
        try:
            if base in ("start", "end"):
                if base == "end" and e.present:
                    continue
                month, year, _ = parse_month_year(e.values.get(base, ""))
                if not year:
                    continue
                if key.endswith("_m"):
                    if month:
                        type_into(page, sel(key), f"{month:02d}")  # Workday throws away pasted dates
                elif key.endswith("_y"):
                    type_into(page, sel(key), str(year))
                else:
                    page.fill(sel(key), _date_text(month, year, f["type"]), timeout=3000)
                continue
            if base == "current":
                if e.present:
                    page.set_checked(sel(key), True, timeout=3000)
                continue
            value = e.values.get(base, "")
            if not value:
                continue
            if f["type"] in ("listbox", "combobox"):
                tries = degree_candidates(value) if base == "degree" else [value]
                for n, v in enumerate(tries):
                    try:
                        _choose(page, Field(sel(key), base, f["type"]), v)
                        break
                    except ChoiceNotFound:
                        if n == len(tries) - 1:
                            raise
            else:
                page.fill(sel(key), value, timeout=3000)
        except Exception as ex:
            problems.append(f"Couldn't fill {base.replace('_', ' ')} for “{e.label}” ({ex.__class__.__name__}). "
                            "Fill it in the tab yourself.")


def _url(u: str) -> str:
    return re.sub(r"^(https?://)?(www\.)?", "", (u or "").strip().lower()).rstrip("/")


def _score(kind, text, e, fields=None) -> float:
    """How well a block on the form matches a library entry. A block missing some of what it's matched by (Workday's
    resume autofill can read the company but not the job title) is compared on what it has."""
    if kind == "websites":  # links are the same only when they point to the same page
        return 1.0 if _url(text) == _url(e.values.get("url", "")) else 0.0
    if fields is not None:
        have = [k for k in _IDENT[kind] if fields.get(k, {}).get("value")]
        if have and len(have) < len([k for k in _IDENT[kind] if k in fields]):
            return similarity(text, _ident(kind, lambda k: e.values.get(k, "") if k in have else ""))
    return similarity(text, _entry_text(e))


_MUST = {"work": ("title", "Job Title"), "education": ("school", "School")}


def websites_for(profile: dict) -> list:
    """LinkedIn, GitHub and personal website from the profile, as Websites entries."""
    return [Entry("websites", {"url": u}, label=u) for u in
            ((profile.get(k) or "").strip() for k in ("linkedin", "github", "website")) if u]


def fill_sections(page, education: list, work: list, skills: list | None = None,
                  websites: list | None = None) -> SectionReport:
    """Fill the sections (see _fill_pass). Workday draws them late after Autofill with Resume and can redraw a block
    once its data loads, wiping what was typed: wait up to 2s for them, and check the fill held."""
    wanted = {k for k, v in (("education", education), ("work", work), ("websites", websites)) if v}
    for _ in range(4):  # until every section there are entries for is drawn, at most 2s
        if wanted <= set(_find(page)):
            break
        page.wait_for_timeout(500)
    report = _fill_pass(page, education, work, skills, websites)
    if report.filled or report.fixed:
        page.wait_for_timeout(1200)
        again = _fill_pass(page, education, work, None, websites)
        report.filled += [x for x in again.filled if x not in report.filled]
        report.problems += [x for x in again.problems if x not in report.problems]
    return report


def _fill_pass(page, education: list, work: list, skills: list | None = None,
               websites: list | None = None) -> SectionReport:
    """Fill the page's Education and Work Experience sections: fix entries already there (close match), list ones
    that match nothing, and press Add for the rest. Never deletes, never overwrites a filled field."""
    report = SectionReport()
    found = _find(page)
    report.kinds = [k for k in ("education", "work", "websites") if found.get(k)]
    for kind, entries in (("education", education), ("work", work), ("websites", websites or [])):
        sec = found.get(kind)
        if sec and not entries and kind != "websites":
            name = {"education": "Education", "work": "Work Experience"}[kind]
            report.notes.append(f"Found a {name} section, but your library has no {name} entries marked “on resume” "
                                f"for your current resume, so nothing was added. Check the Library page (entries come "
                                f"from the newest or default resume).")
        if not sec or not entries:
            continue
        left = list(entries)
        empty = []
        for i, fields in enumerate(sec["blocks"]):
            text = _block_text(kind, fields)
            if not text:
                empty.append(i)
                continue
            best = max(left, key=lambda e: _score(kind, text, e, fields), default=None)
            if best is not None and _score(kind, text, best, fields) >= MATCH:
                left.remove(best)
                before = {k: v["value"] for k, v in fields.items()}
                _fill_block(page, kind, i, fields, best, report.problems)
                after = _find(page).get(kind, {"blocks": []})["blocks"]
                if i < len(after) and {k: v["value"] for k, v in after[i].items()} != before:
                    report.fixed.append(best.label)
            elif best is None or all(_score(kind, text, e, fields) < MATCH for e in entries):
                name = ", ".join(fields[k]["value"] for k in _IDENT[kind][:2] if fields.get(k, {}).get("value"))
                report.unmatched.append(name)
                key, label = _MUST.get(kind, (None, None))
                if key in fields and not fields[key]["value"]:  # the site won't move on with it empty
                    report.problems.append(f"The entry “{name}” on the form has no {label} and isn't in your "
                                           f"library: fill it in or delete the entry in the tab yourself.")
        for e in left:
            if not empty:
                if not sec["add"]:
                    report.problems.append(f"No Add button for {kind.replace('work', 'Work Experience').title()}: "
                                           f"add “{e.label}” in the tab yourself.")
                    continue
                n = len(sec["blocks"])
                try:
                    page.click(f'[data-aja-add="{kind}"]', timeout=3000)
                except Exception:
                    report.problems.append(f"Couldn't press Add for “{e.label}”: add it in the tab yourself.")
                    continue
                for _ in range(12):
                    page.wait_for_timeout(250)
                    sec = _find(page).get(kind, sec)
                    if len(sec["blocks"]) > n:
                        break
                empty = [j for j in range(n, len(sec["blocks"]))]
                if not empty:
                    report.problems.append(f"Pressing Add didn't make a new entry for “{e.label}”.")
                    continue
            i = empty.pop(0)
            sec = _find(page).get(kind, sec)
            _fill_block(page, kind, i, sec["blocks"][i], e, report.problems)
            report.filled.append(e.label)
            if e.note:
                report.notes.append(e.note)
    fill_skills(page, skills or [], report)
    return report
