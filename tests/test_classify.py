import sqlite3

from app import classify
from tests.conftest import make_job


def J(title="Engineer", description="", source="greenhouse:acme"):
    return {"title": title, "description": description, "source": source}


def test_simplify_terms_and_short_category():
    j = J("Data Intern", "Category: AI/ML/Data\nTerms: Summer 2027, Fall 2027\nDegrees: BS", "simplify_intern")
    assert classify.terms_for(j) == ["Summer 2027", "Fall 2027"]
    assert classify.category_for(j) == "AI/ML/Data"


def test_simplify_long_category_names():
    for long, short in [("Software Engineering", "Software"), ("Data Science, AI & Machine Learning", "AI/ML/Data"),
                        ("Quantitative Finance", "Quant"), ("Product Management", "Product"),
                        ("Hardware Engineering", "Hardware")]:
        assert classify.category_for(J("Intern", f"Category: {long}\nTerms: N/A", "simplify_intern")) == short


def test_na_term_is_empty():
    assert classify.terms_for(J("Intern", "Category: Software\nTerms: N/A", "simplify_intern")) == []


def test_unknown_simplify_category_falls_back_to_title():
    assert classify.category_for(J("Quant Trader Intern", "Category: Weird\nTerms: ", "simplify_intern")) == "Quant"


def test_terms_from_title():
    assert classify.terms_for(J("Software Intern - Winter '27")) == ["Winter 2027"]
    assert classify.terms_for(J("Autumn 2026 Co-op")) == ["Fall 2026"]
    assert classify.terms_for(J("Engineer")) == []


def test_job_type():
    assert classify.job_type_for(J("SWE Intern")) == "Internship"
    assert classify.job_type_for(J("Co-op Engineer")) == "Co-op"
    assert classify.job_type_for(J("Engineer", source="simplify_intern")) == "Internship"
    assert classify.job_type_for(J("Engineer")) == "Full-time"
    assert classify.job_type_for(J("International Sales Engineer")) == "Full-time"


def test_title_category_rules():
    cases = {"Machine Learning Engineer": "AI/ML/Data", "FPGA Engineer": "Hardware",
             "Associate Product Manager": "Product", "Backend Developer": "Software", "Recruiter": "Other",
             "Quantitative Researcher": "Quant", "Data Analyst Intern": "AI/ML/Data"}
    for title, cat in cases.items():
        assert classify.category_for(J(title)) == cat, title


def test_upsert_stores_classification(tmp_db):
    tmp_db.upsert_job(make_job(title="Software Engineer Intern - Winter 2027"))
    row = tmp_db.list_jobs()[0]
    assert (row["term"], row["category"], row["job_type"]) == ("Winter 2027", "Software", "Internship")


def test_backfill_existing_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    from app import db
    db.init_db()
    with db.db() as c:
        c.execute("INSERT INTO jobs(source, external_id, title, description) VALUES(?,?,?,?)",
                  ("simplify_intern", "x1", "Hardware Intern", "Category: Hardware\nTerms: Winter 2027"))
        c.execute("UPDATE jobs SET term=NULL, category=NULL, job_type=NULL")
    db.init_db()
    row = db.list_jobs()[0]
    assert (row["term"], row["category"], row["job_type"]) == ("Winter 2027", "Hardware", "Internship")


def test_title_rules_avoid_common_misfiles():
    cases = {"Mechanical Engineer": "Hardware", "Sales Engineer": "Other", "Quantum Hardware Engineer": "Hardware",
             "Data Center Technician": "Other", "Autonomous Vehicle Operator - PM Shift": "Other",
             "Civil Engineer Intern": "Other", "Software Engineer": "Software", "Product Manager Intern": "Product",
             "Quant Developer": "Quant", "Data Engineer": "AI/ML/Data"}
    for title, cat in cases.items():
        assert classify.category_for(J(title)) == cat, title
