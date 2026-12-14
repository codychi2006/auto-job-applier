"""SQLite storage. The only state the app keeps."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
    ats TEXT, ats_token TEXT, added_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, external_id TEXT NOT NULL,
    title TEXT NOT NULL, company TEXT, location TEXT, remote INTEGER DEFAULT 0,
    url TEXT, apply_url TEXT, description TEXT, posted_at TEXT, found_at TEXT,
    fingerprint TEXT, url_key TEXT,
    status TEXT DEFAULT 'new',
    fit_score INTEGER, fit_summary TEXT, scored_resume_id INTEGER, pre_score INTEGER, prep_error TEXT,
    term TEXT, category TEXT, job_type TEXT, interest_score INTEGER, interest_summary TEXT, closed_at TEXT,
    apply_mode TEXT DEFAULT 'auto',
    notes TEXT, applied_at TEXT, signin_host TEXT,
    UNIQUE(source, external_id)
);
CREATE TABLE IF NOT EXISTS onsite_seen (
    id INTEGER PRIMARY KEY, site TEXT NOT NULL, external_id TEXT NOT NULL, job_id INTEGER,
    already_known INTEGER DEFAULT 0, seen_at TEXT, UNIQUE(site, external_id)
);
CREATE TABLE IF NOT EXISTS profile (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS site_accounts (
    host TEXT PRIMARY KEY, email TEXT, password TEXT, created_at TEXT, job_id INTEGER, made_by TEXT DEFAULT 'app'
);
CREATE TABLE IF NOT EXISTS page_patterns (
    host TEXT NOT NULL, fingerprint TEXT NOT NULL, kind TEXT, action TEXT, button TEXT, note TEXT,
    uses INTEGER DEFAULT 0, created_at TEXT, PRIMARY KEY (host, fingerprint)
);
CREATE TABLE IF NOT EXISTS question_rules (
    host TEXT NOT NULL, question TEXT NOT NULL, required INTEGER DEFAULT 0, created_at TEXT,
    PRIMARY KEY (host, question)
);
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY, kind TEXT DEFAULT 'work', title TEXT NOT NULL, org TEXT,
    start TEXT, end TEXT, bullets TEXT, skills TEXT, on_resume INTEGER DEFAULT 1, resume_id INTEGER,
    degree TEXT DEFAULT '', field_of_study TEXT DEFAULT '', gpa TEXT DEFAULT '', location TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS resumes (
    id INTEGER PRIMARY KEY, filename TEXT, path TEXT, text TEXT, uploaded_at TEXT,
    is_default INTEGER DEFAULT 0, replaced_at TEXT, replaced_from TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY, job_id INTEGER, resume_id INTEGER, kind TEXT,
    payload TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY, norm_text TEXT NOT NULL, text TEXT NOT NULL,
    kind TEXT NOT NULL, answer TEXT, confirm_streak INTEGER DEFAULT 0,
    auto INTEGER DEFAULT 0, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS questions_norm ON questions(norm_text);
CREATE TABLE IF NOT EXISTS question_aliases (
    norm_raw TEXT PRIMARY KEY, plain TEXT NOT NULL, kind TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS choice_matches (
    norm_answer TEXT NOT NULL, options_sig TEXT NOT NULL, strict INTEGER NOT NULL DEFAULT 0, choice TEXT,
    question TEXT, uses INTEGER DEFAULT 0, created_at TEXT, PRIMARY KEY (norm_answer, options_sig, strict)
);
CREATE TABLE IF NOT EXISTS question_matches (
    norm_text TEXT PRIMARY KEY, text TEXT, question_id INTEGER, kind TEXT, cands INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS rule_exceptions (
    host TEXT NOT NULL, question_norm TEXT NOT NULL, rule_kind TEXT NOT NULL, question TEXT, better TEXT,
    better_kind TEXT, reason TEXT, uses INTEGER DEFAULT 0, created_at TEXT,
    PRIMARY KEY (host, question_norm, rule_kind)
);
CREATE TABLE IF NOT EXISTS choice_lists (
    key TEXT PRIMARY KEY, options TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS read_pages (
    host TEXT NOT NULL, sig TEXT NOT NULL, created_at TEXT, PRIMARY KEY (host, sig)
);
CREATE TABLE IF NOT EXISTS field_fixes (
    host TEXT NOT NULL, label_norm TEXT NOT NULL, field_type TEXT NOT NULL, fix TEXT NOT NULL,
    uses INTEGER DEFAULT 0, created_at TEXT, PRIMARY KEY (host, label_norm, field_type)
);
CREATE TABLE IF NOT EXISTS question_log (
    id INTEGER PRIMARY KEY, question_id INTEGER, job_id INTEGER, answer TEXT,
    action TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS eval_labels (
    job_id INTEGER PRIMARY KEY, label TEXT, picked_at TEXT, rated_at TEXT
);
CREATE TABLE IF NOT EXISTS eval_writing (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, job_id INTEGER, question TEXT NOT NULL, text TEXT NOT NULL,
    label TEXT, picked_at TEXT, rated_at TEXT, UNIQUE (kind, job_id, question)
);
CREATE TABLE IF NOT EXISTS sources_status (
    source TEXT PRIMARY KEY, last_run TEXT, ok INTEGER, message TEXT
);
CREATE TABLE IF NOT EXISTS ai_calls (
    id INTEGER PRIMARY KEY, at TEXT, purpose TEXT, model TEXT, backend TEXT, prompt_version TEXT, job_id INTEGER,
    input_tokens INTEGER, output_tokens INTEGER, cache_write_tokens INTEGER, cache_read_tokens INTEGER,
    cost_usd REAL, latency_ms INTEGER, ok INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS prompt_versions (
    version TEXT PRIMARY KEY, purpose TEXT, text TEXT, first_seen TEXT
);
CREATE TABLE IF NOT EXISTS failures (
    id INTEGER PRIMARY KEY, job_id INTEGER, at TEXT, host TEXT, fingerprint TEXT, message TEXT, note TEXT,
    signature TEXT, auto INTEGER DEFAULT 0, status TEXT DEFAULT 'new', summary TEXT, branch TEXT, pr_url TEXT,
    merge_sha TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS app_runs (
    id INTEGER PRIMARY KEY, job_id INTEGER, started_at TEXT, ready_at TEXT, finished_at TEXT,
    review_s REAL DEFAULT 0, pages INTEGER, auto_pages INTEGER, outcome TEXT
);
"""

PROFILE_FIELDS = [
    ("first_name", "First name"), ("last_name", "Last name"), ("email", "Email"),
    ("phone", "Phone"), ("location", "City, State"), ("linkedin", "LinkedIn URL"),
    ("github", "GitHub URL"), ("website", "Portfolio / website"),
    ("school", "School"), ("degree", "Degree"), ("major", "Major"),
    ("grad_date", "Graduation date"), ("gpa", "GPA"),
]
FILTER_FIELDS = [
    ("keywords", "Search keywords (comma separated, blank = any role)"),
    ("locations", "Preferred locations (comma separated, blank = anywhere; include 'remote' to keep remote jobs)"),
    ("exclude", "Skip titles containing (comma separated)"),
    ("remote_only", "Remote only? (yes/no)"),
]
STATUSES = ["new", "saved", "skipped", "ready", "applied", "interviewing", "offer", "rejected"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_shared = threading.local()


def _connect():
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db():
    conn = getattr(_shared, "conn", None)
    if conn is not None:  # inside batch(): same connection, but each block still commits on its own
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


@contextmanager
def batch():
    """Let this thread's db() calls share one connection, for loops that make thousands of small calls.
    Writes are still committed block by block, so nothing is held locked for the whole loop."""
    if getattr(_shared, "conn", None) is not None:
        yield
        return
    _shared.conn = _connect()
    try:
        yield
    finally:
        _shared.conn.close()
        _shared.conn = None


MIGRATIONS = [("eval_writing", "target", "TEXT"), ("jobs", "fingerprint", "TEXT"), ("jobs", "url_key", "TEXT"), ("jobs", "pre_score", "INTEGER"),
              ("jobs", "prep_error", "TEXT"), ("experiences", "resume_id", "INTEGER"),
              ("resumes", "replaced_at", "TEXT"), ("resumes", "replaced_from", "TEXT"),
              ("jobs", "term", "TEXT"), ("jobs", "category", "TEXT"), ("jobs", "job_type", "TEXT"),
              ("jobs", "interest_score", "INTEGER"), ("jobs", "interest_summary", "TEXT"),
              ("jobs", "closed_at", "TEXT"),
              # "page": the job's own page said it's closed, so a feed still listing it doesn't reopen it
              ("jobs", "closed_by", "TEXT"), ("jobs", "checked_at", "TEXT"),
              ("experiences", "degree", "TEXT DEFAULT ''"), ("experiences", "field_of_study", "TEXT DEFAULT ''"),
              ("experiences", "gpa", "TEXT DEFAULT ''"), ("experiences", "location", "TEXT DEFAULT ''"),
              ("question_aliases", "is_question", "INTEGER DEFAULT 1"), ("question_aliases", "answer_type", "TEXT"),
              ("page_patterns", "fills", "TEXT DEFAULT '[]'"), ("page_patterns", "source", "TEXT DEFAULT 'claude'"),
              ("page_patterns", "steps", "TEXT DEFAULT '[]'"),
              # a rule C had Claude fix: C's note (reset when the app learns the rule again)
              ("page_patterns", "fixed", "TEXT DEFAULT ''"), ("question_rules", "fixed", "TEXT DEFAULT ''"),
              ("question_aliases", "fixed", "TEXT DEFAULT ''"), ("question_matches", "fixed", "TEXT DEFAULT ''"),
              ("choice_matches", "fixed", "TEXT DEFAULT ''"), ("field_fixes", "fixed", "TEXT DEFAULT ''"),
              ("choice_matches", "options", "TEXT DEFAULT '[]'"),
              ("jobs", "signin_host", "TEXT"), ("site_accounts", "made_by", "TEXT DEFAULT 'app'")]
INDEXES = """
CREATE INDEX IF NOT EXISTS jobs_fp ON jobs(fingerprint);
CREATE INDEX IF NOT EXISTS jobs_urlkey ON jobs(url_key);
"""


def init_db() -> None:
    with db() as c:
        c.executescript(SCHEMA)
        for table, col, typ in MIGRATIONS:  # add columns to databases created by older versions
            cols = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        c.executescript(INDEXES)
        _backfill_classification(c)


def _backfill_classification(c) -> None:
    """Fill season/role/type for rows saved before those columns existed (or by older versions)."""
    from .classify import classify
    for r in c.execute("SELECT * FROM jobs WHERE category IS NULL").fetchall():
        f = classify(r)
        c.execute("UPDATE jobs SET term=?, category=?, job_type=? WHERE id=?",
                  (f["term"], f["category"], f["job_type"], r["id"]))


# ---- key/value ----
def _get_kv(table, key, default):
    with db() as c:
        row = c.execute(f"SELECT value FROM {table} WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def _set_kv(table, values: dict):
    with db() as c:
        for k, v in values.items():
            c.execute(f"INSERT INTO {table}(key, value) VALUES(?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))


def get_setting(key: str, default: str) -> str:
    return _get_kv("settings", key, default)


def set_setting(key: str, value: str) -> None:
    _set_kv("settings", {key: value})


def get_profile() -> dict:
    with db() as c:
        return {r["key"]: r["value"] or "" for r in c.execute("SELECT key, value FROM profile")}


def save_profile(values: dict) -> None:
    _set_kv("profile", values)


# ---- job site accounts the app created (Workday etc.): shown to C on the Profile and Review pages ----
def save_site_account(host: str, email: str, password: str, job_id=None, made_by: str = "app") -> None:
    """made_by: "app" (an account the app created) or "you" (a sign-in C typed in for the site)."""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO site_accounts (host, email, password, created_at, job_id, made_by) "
                  "VALUES (?,?,?,?,?,?)", (host, email, password, now(), job_id, made_by))


def delete_site_account(host: str) -> None:
    with db() as c:
        c.execute("DELETE FROM site_accounts WHERE host = ?", (host,))


def site_account(host: str) -> dict | None:
    with db() as c:
        r = c.execute("SELECT * FROM site_accounts WHERE host = ?", (host,)).fetchone()
        return dict(r) if r else None


def site_account_for_job(job_id: int) -> dict | None:
    with db() as c:
        r = c.execute("SELECT * FROM site_accounts WHERE job_id = ? ORDER BY created_at DESC", (job_id,)).fetchone()
        return dict(r) if r else None


def site_accounts() -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM site_accounts ORDER BY created_at DESC")]


# ---- pages the app didn't recognize, and what was decided for them (per site and page layout) ----
def save_page_pattern(host: str, fingerprint: str, kind: str, action: str, button, note: str, fills=None,
                      source: str = "claude", steps=None) -> None:
    """fills: [[input label, profile key], ...]; source: "claude", "you" (learned from what C did) or "told" (C
    told Claude what to do); steps (action "steps"): [{do, target, value, profile_key}, ...]."""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO page_patterns (host, fingerprint, kind, action, button, note, uses, "
                  "created_at, fills, source, steps) VALUES (?,?,?,?,?,?,0,?,?,?,?)",
                  (host, fingerprint, kind, action, button, note, now(), json.dumps(fills or []), source,
                   json.dumps(steps or [])))


def _pattern(r) -> dict:
    d = dict(r)
    d["fills"] = json.loads(d.get("fills") or "[]")
    d["source"] = d.get("source") or "claude"
    d["steps"] = json.loads(d.get("steps") or "[]")
    return d


def page_pattern(host: str, fingerprint: str) -> dict | None:
    with db() as c:
        r = c.execute("SELECT * FROM page_patterns WHERE host = ? AND fingerprint = ?", (host, fingerprint)).fetchone()
        return _pattern(r) if r else None


def save_question_rule(host: str, question: str, required: bool) -> None:
    """A question the scan missed on this site: looked for by its wording on every page of the site from now on."""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO question_rules (host, question, required, created_at) VALUES (?,?,?,?)",
                  (host, question, int(bool(required)), now()))


def question_rules(host: str | None = None) -> list[dict]:
    with db() as c:
        if host is None:
            return [dict(r) for r in c.execute("SELECT * FROM question_rules ORDER BY host, created_at")]
        return [dict(r) for r in c.execute("SELECT * FROM question_rules WHERE host = ? ORDER BY created_at", (host,))]


def forget_question_rule(host: str, question: str) -> None:
    with db() as c:
        c.execute("DELETE FROM question_rules WHERE host = ? AND question = ?", (host, question))


def page_patterns() -> list[dict]:
    with db() as c:
        return [_pattern(r) for r in c.execute("SELECT * FROM page_patterns ORDER BY host, created_at DESC")]


def use_page_pattern(host: str, fingerprint: str) -> None:
    with db() as c:
        c.execute("UPDATE page_patterns SET uses = uses + 1 WHERE host = ? AND fingerprint = ?", (host, fingerprint))


def forget_page_pattern(host: str, fingerprint: str) -> None:
    with db() as c:
        c.execute("DELETE FROM page_patterns WHERE host = ? AND fingerprint = ?", (host, fingerprint))


# ---- jobs ----
JOB_COLS = ["source", "external_id", "title", "company", "location", "remote", "url",
            "apply_url", "description", "posted_at", "fingerprint", "url_key", "apply_mode",
            "term", "category", "job_type"]


def upsert_job(job: dict) -> bool:
    """Insert a job; False if it already exists by (source, external_id), fingerprint, or the same URL
    from a different source (e.g. Simplify linking to a Greenhouse posting we already have)."""
    row = {k: job.get(k) for k in JOB_COLS}
    row["remote"] = 1 if job.get("remote") else 0
    row["apply_mode"] = job.get("apply_mode") or "auto"
    from .classify import classify
    row.update(classify(row))
    with db() as c:
        if row["fingerprint"] and c.execute("SELECT 1 FROM jobs WHERE fingerprint=?",
                                            (row["fingerprint"],)).fetchone():
            return False
        if row["url_key"] and c.execute("SELECT 1 FROM jobs WHERE url_key=? AND source<>?",
                                        (row["url_key"], row["source"])).fetchone():
            return False
        cur = c.execute(
            f"INSERT OR IGNORE INTO jobs({', '.join(JOB_COLS)}, found_at) "
            f"VALUES({', '.join(':' + k for k in JOB_COLS)}, :found_at)",
            {**row, "found_at": now()})
        return cur.rowcount > 0


def job_id_for(source: str, external_id: str) -> int | None:
    with db() as c:
        r = c.execute("SELECT id FROM jobs WHERE source=? AND external_id=?", (source, external_id)).fetchone()
    return r["id"] if r else None


def get_job(job_id: int):
    with db() as c:
        return c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def season_clause(terms) -> tuple[str, list]:
    """Jobs in any of `terms`, plus internships/co-ops that list no season (they could be for it)."""
    if not terms:
        return "", []
    parts = " OR ".join("(',' || REPLACE(COALESCE(term,''), ', ', ',') || ',') LIKE ?" for _ in terms)
    sql = (f" AND (({parts}) OR (COALESCE(term,'') = '' AND job_type IN ('Internship','Co-op')))")
    return sql, [f"%,{t},%" for t in terms]


KEEP_VISIBLE = ("applied", "interviewing", "offer")  # never hidden, even when the posting closed
APPLIED_STATUSES = ("applied", "interviewing", "offer", "rejected")  # hidden from the Jobs list by default


def _jobs_where(status=None, q=None, min_score=None, terms=None, categories=None, show_closed=False,
                big_only=False, hide_applied=False) -> tuple[str, list]:
    """The WHERE part shared by list_jobs and count_jobs, so the list and its count never disagree."""
    sql, args = " WHERE 1=1", []
    if hide_applied:
        sql += f" AND status NOT IN ({', '.join('?' for _ in APPLIED_STATUSES)})"
        args += list(APPLIED_STATUSES)
    if big_only:
        sql += " AND is_big(company)"
    if not show_closed:
        sql += f" AND (closed_at IS NULL OR status IN ({', '.join('?' for _ in KEEP_VISIBLE)}))"
        args += list(KEEP_VISIBLE)
    if status:
        sql += " AND status=?"
        args.append(status)
    if q:
        sql += " AND (title LIKE ? OR company LIKE ? OR location LIKE ?)"
        args += [f"%{q}%"] * 3
    if min_score is not None:
        sql += " AND fit_score >= ?"
        args.append(min_score)
    s_sql, s_args = season_clause(terms)
    sql += s_sql
    args += s_args
    if categories:
        sql += f" AND category IN ({', '.join('?' for _ in categories)})"
        args += list(categories)
    return sql, args


def _register_is_big(c) -> None:
    from . import bigco
    normed = bigco.normed_names()
    c.create_function("is_big", 1, lambda name: int(bigco.matches(name or "", normed)), deterministic=True)


def list_jobs(status=None, q=None, min_score=None, limit=500, terms=None, categories=None, sort="fit",
              show_closed=False, big_only=False, hide_applied=False, offset=0):
    where, args = _jobs_where(status, q, min_score, terms, categories, show_closed, big_only, hide_applied)
    # Among equal scores: top companies, then the newest postings (undated last), then newest found.
    order = ("COALESCE(fit_score, -1) DESC, COALESCE(pre_score, -1) DESC, is_big(company) DESC, "
             "COALESCE(posted_at, '') DESC, found_at DESC, id DESC")
    if sort == "interest":
        order = "COALESCE(interest_score, -1) DESC, " + order
    sql = f"SELECT * FROM jobs{where} ORDER BY {order} LIMIT ? OFFSET ?"
    with db() as c:
        _register_is_big(c)
        return c.execute(sql, [*args, limit, max(0, offset)]).fetchall()


def count_jobs(status=None, q=None, min_score=None, terms=None, categories=None, show_closed=False,
               big_only=False, hide_applied=False) -> int:
    where, args = _jobs_where(status, q, min_score, terms, categories, show_closed, big_only, hide_applied)
    with db() as c:
        _register_is_big(c)
        return c.execute(f"SELECT COUNT(*) FROM jobs{where}", args).fetchone()[0]


_SEASON_ORDER = {"Fall": 0, "Summer": 1, "Spring": 2, "Winter": 3}  # newest first: Winter 2027 is January


def term_options() -> list[str]:
    with db() as c:
        raw = [r[0] for r in c.execute("SELECT DISTINCT term FROM jobs WHERE COALESCE(term,'') <> ''")]
    terms = {t.strip() for r in raw for t in r.split(",") if t.strip()}

    def key(t):
        season, _, year = t.partition(" ")
        return (-int(year) if year.isdigit() else 0, _SEASON_ORDER.get(season, 9))
    return sorted(terms, key=key)


def update_job(job_id: int, **fields) -> None:
    if fields:
        with db() as c:
            c.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in fields)} WHERE id=?",
                      (*fields.values(), job_id))


_POSTING_FIELDS = ("title", "location", "description", "url", "apply_url", "posted_at")


def update_posting(source: str, external_id: str, job: dict) -> str | None:
    """Refresh a stored job from its source. Returns 'updated', 'reopened', 'same', or None if not stored."""
    from .classify import classify
    with db() as c:
        row = c.execute("SELECT * FROM jobs WHERE source=? AND external_id=?", (source, str(external_id))).fetchone()
        if row is None:
            return None
        new = {k: job.get(k) for k in _POSTING_FIELDS if job.get(k) not in (None, "")}
        new.update(classify({**dict(row), **new}))
        changes = {k: v for k, v in new.items() if (row[k] or "") != (v or "")}
        if "description" in changes:
            changes["scored_resume_id"] = None  # requirements changed: score again
        result = "updated" if changes else "same"
        if row["closed_at"] and row["closed_by"] != "page":
            changes["closed_at"] = changes["closed_by"] = None
            result = "reopened"
        if changes:
            c.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in changes)} WHERE id=?",
                      (*changes.values(), row["id"]))
        return result


def close_job(job_id: int, by: str = "page") -> None:
    with db() as c:
        c.execute("UPDATE jobs SET closed_at=?, closed_by=? WHERE id=? AND closed_at IS NULL", (now(), by, job_id))


def close_unseen(source: str, seen_ids: set) -> int:
    """Close open jobs of `source` that no feed listed this run (seen_ids are row ids)."""
    with db() as c:
        rows = c.execute("SELECT id FROM jobs WHERE source=? AND closed_at IS NULL", (source,)).fetchall()
        gone = [r["id"] for r in rows if r["id"] not in seen_ids]
        for i in gone:
            c.execute("UPDATE jobs SET closed_at=?, closed_by='feed' WHERE id=?", (now(), i))
    return len(gone)


def find_duplicate(job: dict) -> int | None:
    """The stored row a fetched job duplicates (same fingerprint, or same URL from another source)."""
    with db() as c:
        for col in ("fingerprint", "url_key"):
            if job.get(col):
                r = c.execute(f"SELECT id FROM jobs WHERE {col}=? ORDER BY id LIMIT 1", (job[col],)).fetchone()
                if r:
                    return r["id"]
    return None


def reopen(job_id: int) -> bool:
    with db() as c:
        return c.execute("UPDATE jobs SET closed_at=NULL, closed_by=NULL WHERE id=? AND closed_at IS NOT NULL"
                         " AND COALESCE(closed_by, '') != 'page'", (job_id,)).rowcount > 0


def clear_scored_marks(interest_too: bool = False) -> None:
    with db() as c:
        c.execute("UPDATE jobs SET scored_resume_id=NULL")
        if interest_too:  # judged against text the user replaced
            c.execute("UPDATE jobs SET interest_score=NULL, interest_summary=NULL")


def count_filtered(terms=None, categories=None, statuses=("new", "saved"), scored_resume_id=None) -> int:
    sql, args = "SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL", []
    if statuses:
        sql += f" AND status IN ({', '.join('?' for _ in statuses)})"
        args += list(statuses)
    s_sql, s_args = season_clause(terms)
    sql += s_sql
    args += s_args
    if categories:
        sql += f" AND category IN ({', '.join('?' for _ in categories)})"
        args += list(categories)
    if scored_resume_id is not None:
        sql += " AND scored_resume_id = ?"
        args.append(scored_resume_id)
    with db() as c:
        return c.execute(sql, args).fetchone()[0]


def status_counts() -> dict:
    with db() as c:
        return {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}


# ---- companies ----
def add_company(name, url, ats, token) -> None:
    with db() as c:
        c.execute("INSERT OR IGNORE INTO companies(name, url, ats, ats_token, added_at) VALUES(?,?,?,?,?)",
                  (name, url, ats, token, now()))


def list_companies():
    with db() as c:
        return c.execute("SELECT * FROM companies ORDER BY name").fetchall()


def delete_company(cid: int) -> None:
    with db() as c:
        c.execute("DELETE FROM companies WHERE id=?", (cid,))


# ---- experiences ----
EXP_COLS = ["kind", "title", "org", "start", "end", "bullets", "skills", "on_resume",
            "degree", "field_of_study", "gpa", "location"]
_EXP_OPTIONAL = ("degree", "field_of_study", "gpa", "location")
_EXP_ORDER = " ORDER BY e.kind, COALESCE(e.end, '9999') DESC"


def list_experiences():
    """Every entry, with the filename of the resume it came from (None = added by hand)."""
    with db() as c:
        return c.execute("SELECT e.*, r.filename AS resume_filename FROM experiences e "
                         "LEFT JOIN resumes r ON r.id = e.resume_id" + _EXP_ORDER).fetchall()


def active_experiences():
    """What Claude and the pre-score see: hand-added entries plus the default resume's."""
    with db() as c:
        default = c.execute("SELECT id FROM resumes ORDER BY is_default DESC, id DESC LIMIT 1").fetchone()
        return c.execute("SELECT e.* FROM experiences e WHERE e.resume_id IS NULL OR e.resume_id = ?" + _EXP_ORDER,
                         (default["id"] if default else None,)).fetchall()


def _insert_experience(c, data: dict, resume_id=None) -> int:
    cols = EXP_COLS + ["resume_id"]
    vals = [data.get(k, "" if k in _EXP_OPTIONAL else None) for k in EXP_COLS] + [resume_id]
    return c.execute(f"INSERT INTO experiences({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                     vals).lastrowid


def save_experience(data: dict, exp_id: int | None = None) -> int:
    """Insert (linked to data['resume_id'] if given) or update; an update never changes the resume link."""
    with db() as c:
        if exp_id:
            c.execute(f"UPDATE experiences SET {', '.join(k + '=?' for k in EXP_COLS)} WHERE id=?",
                      (*[data.get(k, "" if k in _EXP_OPTIONAL else None) for k in EXP_COLS], exp_id))
            return exp_id
        return _insert_experience(c, data, data.get("resume_id"))


def replace_resume_experiences(resume_id: int, items: list[dict]) -> int:
    """Rewrite every entry linked to this resume. Hand-added and other resumes' entries are untouched."""
    with db() as c:
        c.execute("DELETE FROM experiences WHERE resume_id=?", (resume_id,))
        for it in items:
            _insert_experience(c, it, resume_id)
    return len(items)


def delete_experience(exp_id: int) -> None:
    with db() as c:
        c.execute("DELETE FROM experiences WHERE id=?", (exp_id,))


# ---- resumes ----
def add_resume(filename, path, text) -> int:
    with db() as c:
        has_default = c.execute("SELECT 1 FROM resumes WHERE is_default=1").fetchone()
        cur = c.execute("INSERT INTO resumes(filename, path, text, uploaded_at, is_default) VALUES(?,?,?,?,?)",
                        (filename, path, text, now(), 0 if has_default else 1))
        return cur.lastrowid


def list_resumes():
    with db() as c:
        return c.execute("SELECT * FROM resumes ORDER BY id DESC").fetchall()


def get_resume(resume_id: int | None = None):
    with db() as c:
        if resume_id:
            return c.execute("SELECT * FROM resumes WHERE id=?", (resume_id,)).fetchone()
        return c.execute("SELECT * FROM resumes ORDER BY is_default DESC, id DESC LIMIT 1").fetchone()


def replace_resume_file(resume_id: int, filename, path, text) -> str | None:
    """Swap a resume's file in place; jobs scored against it need re-scoring. Returns the old file path."""
    with db() as c:
        old = c.execute("SELECT path, filename FROM resumes WHERE id=?", (resume_id,)).fetchone()
        c.execute("UPDATE resumes SET filename=?, path=?, text=?, replaced_at=?, replaced_from=? WHERE id=?",
                  (filename, path, text, now(), old["filename"] if old else None, resume_id))
        c.execute("UPDATE jobs SET scored_resume_id=NULL WHERE scored_resume_id=?", (resume_id,))
        c.execute("DELETE FROM feedback WHERE kind IN ('resume_summary', 'ai_tone') AND resume_id=?", (resume_id,))
    return old["path"] if old else None


def set_default_resume(resume_id: int) -> None:
    with db() as c:
        c.execute("UPDATE resumes SET is_default = (id = ?)", (resume_id,))


# ---- feedback ----
def save_feedback(kind, payload: dict, job_id=None, resume_id=None) -> int:
    with db() as c:
        cur = c.execute("INSERT INTO feedback(job_id, resume_id, kind, payload, created_at) VALUES(?,?,?,?,?)",
                        (job_id, resume_id, kind, json.dumps(payload), now()))
        return cur.lastrowid


def latest_feedback(kind, job_id=None):
    with db() as c:
        if job_id is None:
            row = c.execute("SELECT payload FROM feedback WHERE kind=? AND job_id IS NULL ORDER BY id DESC LIMIT 1",
                            (kind,)).fetchone()
        else:
            row = c.execute("SELECT payload FROM feedback WHERE kind=? AND job_id=? ORDER BY id DESC LIMIT 1",
                            (kind, job_id)).fetchone()
    return json.loads(row["payload"]) if row else None


def latest_feedback_for_resume(kind, resume_id):
    with db() as c:
        row = c.execute("SELECT payload FROM feedback WHERE kind=? AND resume_id=? ORDER BY id DESC LIMIT 1",
                        (kind, resume_id)).fetchone()
    return json.loads(row["payload"]) if row else None


# ---- source status ----
def set_source_status(source: str, ok: bool, message: str) -> None:
    with db() as c:
        c.execute("INSERT INTO sources_status(source, last_run, ok, message) VALUES(?,?,?,?) "
                  "ON CONFLICT(source) DO UPDATE SET last_run=excluded.last_run, ok=excluded.ok, "
                  "message=excluded.message", (source, now(), int(ok), message))


def list_source_status():
    with db() as c:
        return c.execute("SELECT * FROM sources_status ORDER BY source").fetchall()


# ---- eval labels: C's own Strong / Maybe / Poor calls, for measuring fit scores ----
EVAL_LABELS = ("strong", "maybe", "poor")


def pick_eval_jobs(n: int) -> int:
    """Add up to n open jobs with a description, spread evenly over the free estimate (low to high)."""
    with db() as c:
        rows = c.execute("SELECT id FROM jobs WHERE closed_at IS NULL AND TRIM(COALESCE(description, '')) != '' "
                         "AND id NOT IN (SELECT job_id FROM eval_labels) "
                         "ORDER BY COALESCE(pre_score, -1), id").fetchall()
        if not rows or n <= 0:
            return 0
        step = len(rows) / min(n, len(rows))
        chosen = [rows[int(i * step)]["id"] for i in range(min(n, len(rows)))]
        for jid in chosen:
            c.execute("INSERT INTO eval_labels(job_id, picked_at) VALUES(?, ?)", (jid, now()))
    return len(chosen)


def set_eval_label(job_id: int, label: str) -> None:
    if label not in EVAL_LABELS:
        raise ValueError(f"label must be one of {EVAL_LABELS}")
    with db() as c:
        c.execute("UPDATE eval_labels SET label=?, rated_at=? WHERE job_id=?", (label, now(), job_id))


def eval_jobs():
    with db() as c:
        return c.execute("SELECT e.job_id, e.label, j.title, j.company, j.location, j.description FROM eval_labels e "
                         "JOIN jobs j ON j.id = e.job_id ORDER BY e.picked_at, e.rowid").fetchall()


def eval_labeled():
    return [r for r in eval_jobs() if r["label"]]


# ---- eval writing: C's own A-F grades on saved writing, for measuring the writing grader ----
EVAL_GRADES = ("A", "B", "C", "D", "F")


def _writing_candidates(c) -> list[dict]:
    """The latest cover letter per job and the latest written answer per question and job, newest first."""
    out = []
    for r in c.execute("SELECT f.job_id, f.payload, f.created_at FROM feedback f WHERE f.kind='cover_letter' "
                       "AND f.job_id IS NOT NULL AND f.id = (SELECT MAX(id) FROM feedback g WHERE g.kind='cover_letter' "
                       "AND g.job_id = f.job_id)").fetchall():
        text = (json.loads(r["payload"]).get("text") or "").strip()
        if text:
            out.append({"kind": "cover_letter", "job_id": r["job_id"], "question": "Cover letter", "text": text,
                        "at": r["created_at"]})
    for r in c.execute("SELECT q.text AS question, l.job_id, l.answer, l.at FROM question_log l "
                       "JOIN questions q ON q.id = l.question_id WHERE q.kind='writing' AND l.job_id IS NOT NULL "
                       "AND l.action IN ('new', 'changed') AND TRIM(COALESCE(l.answer, '')) != '' "
                       "AND l.id = (SELECT MAX(id) FROM question_log m WHERE m.question_id = l.question_id "
                       "AND m.job_id = l.job_id AND m.action IN ('new', 'changed'))").fetchall():
        out.append({"kind": "answer", "job_id": r["job_id"], "question": r["question"], "text": r["answer"].strip(),
                    "at": r["at"]})
    return sorted(out, key=lambda x: x["at"] or "", reverse=True)


def pick_eval_writing(n: int) -> int:
    """Copy up to n saved writing pieces not picked yet (a copy, so later edits don't change what was graded)."""
    with db() as c:
        seen = {(r["kind"], r["job_id"], r["question"]) for r in c.execute("SELECT kind, job_id, question FROM eval_writing")}
        fresh = [p for p in _writing_candidates(c) if (p["kind"], p["job_id"], p["question"]) not in seen][:max(n, 0)]
        for p in fresh:
            c.execute("INSERT INTO eval_writing(kind, job_id, question, text, picked_at) VALUES(?,?,?,?,?)",
                      (p["kind"], p["job_id"], p["question"], p["text"], now()))
    return len(fresh)


def add_eval_writing(kind: str, job_id: int, question: str, text: str, target: str | None = None) -> bool:
    """A practice piece written on purpose at level target (kept hidden from the Rate writing page)."""
    with db() as c:
        cur = c.execute("INSERT OR IGNORE INTO eval_writing(kind, job_id, question, text, target, picked_at) "
                        "VALUES(?,?,?,?,?,?)", (kind, job_id, question, text, target, now()))
        return cur.rowcount == 1


def set_writing_label(piece_id: int, grade: str) -> None:
    if grade not in EVAL_GRADES:
        raise ValueError(f"grade must be one of {EVAL_GRADES}")
    with db() as c:
        c.execute("UPDATE eval_writing SET label=?, rated_at=? WHERE id=?", (grade, now(), piece_id))


def eval_writing_rows():
    with db() as c:
        return c.execute("SELECT w.*, j.title, j.company FROM eval_writing w LEFT JOIN jobs j ON j.id = w.job_id "
                         "ORDER BY w.picked_at, w.id").fetchall()


def eval_writing_labeled():
    return [r for r in eval_writing_rows() if r["label"]]
