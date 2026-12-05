"""Free, local fit estimate: how many of the skills a job mentions does C have? No Claude involved."""
import re

from . import db

KNOWN_SKILLS = {
    # languages
    "python", "java", "javascript", "typescript", "c", "c++", "c#", "go", "golang", "rust", "ruby", "php", "swift",
    "kotlin", "scala", "r", "matlab", "sql", "bash", "html", "css", "dart", "julia", "perl",
    # frameworks / libraries
    "react", "angular", "vue", "next.js", "node", "node.js", "express", "django", "flask", "fastapi", "spring",
    ".net", "rails", "flutter", "pandas", "numpy", "pytorch", "tensorflow", "scikit-learn", "spark", "hadoop",
    "tableau", "power bi", "excel", "graphql", "rest", "redux", "jquery", "unity", "opencv", "keras",
    # infra / tools
    "aws", "azure", "gcp", "docker", "kubernetes", "terraform", "linux", "git", "jenkins", "ci/cd", "postgres",
    "postgresql", "mysql", "mongodb", "redis", "kafka", "snowflake", "airflow", "figma", "jira", "salesforce",
    "sap", "autocad", "solidworks", "labview", "verilog", "vhdl", "fpga", "arduino",
    # fields / methods
    "machine learning", "deep learning", "nlp", "computer vision", "data analysis", "statistics", "llm",
    "agile", "scrum", "embedded", "networking", "security", "cybersecurity", "devops", "etl", "a/b testing",
    "financial modeling", "accounting", "marketing", "seo", "ux", "ui", "product management", "research",
}


def _norm(s: str) -> str:
    return (s or "").lower()


def _has(text: str, term: str) -> bool:
    return re.search(r"(?<![a-z0-9+#.])" + re.escape(term) + r"(?![a-z0-9+#])", text) is not None


def skill_terms(resume_text: str, library) -> set[str]:
    terms = set()
    for e in library or []:
        for s in (dict(e).get("skills") or "").split(","):
            if s.strip():
                terms.add(s.strip().lower())
    text = _norm(resume_text) + " " + " ".join(_norm(dict(e).get("bullets") or "") for e in library or [])
    terms |= {k for k in KNOWN_SKILLS if _has(text, k)}
    return terms


def pre_score(job, terms: set[str], keywords: list[str]) -> int:
    text = _norm(f"{job['title']}\n{job['description'] or ''}")
    mentioned = {k for k in KNOWN_SKILLS | terms if _has(text, k)}
    title = _norm(job["title"])
    kw = [k.strip().lower() for k in keywords if k.strip()]
    kw_part = 1.0 if (not kw or any(k in title for k in kw)) else 0.0
    if not mentioned:
        return round(30 * kw_part + 20)  # unknown fit: middle-low, keyword hit lifts it
    skill_part = len(mentioned & terms) / len(mentioned)
    return round(70 * skill_part + 30 * kw_part)


def rescore_all() -> int:
    resume = db.get_resume()
    terms = skill_terms(resume["text"] if resume else "", db.active_experiences())
    keywords = (db.get_profile().get("keywords") or "").split(",")
    n = 0
    with db.db() as c:
        for j in c.execute("SELECT id, title, description FROM jobs").fetchall():
            c.execute("UPDATE jobs SET pre_score=? WHERE id=?", (pre_score(j, terms, keywords), j["id"]))
            n += 1
    return n
