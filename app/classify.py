"""Season (term), role (category) and job type for each job, derived for free from data we already have.

Simplify listings carry "Category:" and "Terms:" lines in the stored description; everything else is read
from the title.
"""
import re

CATEGORIES = ["Software", "AI/ML/Data", "Hardware", "Product", "Quant", "Other"]
SEASONS = ["Spring", "Summer", "Fall", "Winter"]

_SIMPLIFY_CATS = {
    "software": "Software", "software engineering": "Software",
    "ai/ml/data": "AI/ML/Data", "data science, ai & machine learning": "AI/ML/Data",
    "hardware": "Hardware", "hardware engineering": "Hardware",
    "product": "Product", "product management": "Product",
    "quant": "Quant", "quantitative finance": "Quant",
}

_NOT_A_ROLE = r"\bdata cent(er|re)s?\b"  # removed before matching ("data center technician" isn't a data role)

_TITLE_RULES = [  # checked in order; first match wins
    ("Quant", r"\bquant(?!um)\w*|\btrading\b|\btrader\b"),
    ("AI/ML/Data", r"\bmachine learning\b|\bml\b|\bai\b|\bdata\b|\bresearch scientist\b|\bartificial intelligence\b"),
    ("Hardware", r"\bhardware\b|\bembedded\b|\bfpga\b|\basic\b|\belectrical\b|\bfirmware\b|\bmechanical\b|"
                 r"\bquantum\b|\bsilicon\b|\bchip\b|\bvlsi\b|\brf\b"),
    ("Product", r"\bproduct manag\w*|\bproduct owner\b|\bassociate product\b|\bproduct pm\b"),
    ("Other", r"\b(sales|civil|chemical|manufacturing|process|structural|environmental|field|"
              r"industrial|biomedical|petroleum|mining|nuclear|aerospace) engineer"),
    ("Software", r"\bsoftware\b|\bdeveloper\b|\bengineer\w*|\bswe\b|\bback[- ]?end\b|\bfront[- ]?end\b|"
                 r"\bfull[- ]?stack\b|\bmobile\b|\bdevops\b|\bprogrammer\b"),
]

_TERM_RE = re.compile(r"\b(spring|summer|fall|autumn|winter)\s*'?\s*(20)?(\d{2})\b", re.I)
_TERM_NORM = re.compile(r"^(spring|summer|fall|autumn|winter)\s+(\d{4})$", re.I)


def _get(job, key):
    try:
        return job[key] or ""
    except (KeyError, IndexError):
        return ""


def _meta(job, name):
    m = re.search(rf"^{name}:\s*(.*)$", _get(job, "description"), re.M)
    return m.group(1).strip() if m else None


def _season(word):
    w = word.lower()
    return "Fall" if w == "autumn" else w.capitalize()


def terms_for(job) -> list[str]:
    listed = _meta(job, "Terms")
    out = []
    if listed is not None and str(_get(job, "source")).startswith("simplify"):
        for t in listed.split(","):
            m = _TERM_NORM.match(t.strip())
            if m:
                out.append(f"{_season(m.group(1))} {m.group(2)}")
        if out:
            return out
    for m in _TERM_RE.finditer(_get(job, "title")):
        term = f"{_season(m.group(1))} 20{m.group(3)}"
        if term not in out:
            out.append(term)
    return out


def job_type_for(job) -> str:
    t = _get(job, "title").lower()
    if re.search(r"\bco-?op\b|\bco op\b", t):
        return "Co-op"
    if re.search(r"\bintern\b|\binternship\b|\binterns\b", t) or _get(job, "source") == "simplify_intern":
        return "Internship"
    return "Full-time"


def category_for(job) -> str:
    cat = _meta(job, "Category")
    if cat and str(_get(job, "source")).startswith("simplify"):
        mapped = _SIMPLIFY_CATS.get(cat.lower())
        if mapped:
            return mapped
    t = re.sub(_NOT_A_ROLE, " ", _get(job, "title").lower())
    for name, pat in _TITLE_RULES:
        if re.search(pat, t):
            return name
    return "Other"


def classify(job) -> dict:
    return {"term": ", ".join(terms_for(job)), "category": category_for(job), "job_type": job_type_for(job)}
