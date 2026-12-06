"""Education and Work Experience sections: helpers (pure) and filling (browser)."""
import pytest

from app import sections


@pytest.mark.parametrize("text,want", [
    ("May 2026", (5, 2026, False)), ("05/2026", (5, 2026, False)), ("2026-05", (5, 2026, False)),
    ("2026", (None, 2026, False)), ("Present", (None, None, True)), ("Expected May 2027", (5, 2027, False)),
    ("", (None, None, False)), ("Sept. 2023", (9, 2023, False)), ("current", (None, None, True)),
])
def test_parse_month_year(text, want):
    assert sections.parse_month_year(text) == want


@pytest.mark.parametrize("title,want", [
    ("B.S. Computer Science", ("B.S.", "Computer Science")),
    ("Bachelor of Science in Computer Science", ("Bachelor of Science", "Computer Science")),
    ("Ph.D., Physics", ("Ph.D.", "Physics")),
    ("Computer Science", ("", "Computer Science")),
    ("BA in Economics", ("BA", "Economics")),
])
def test_split_degree(title, want):
    assert sections.split_degree(title) == want


def test_match_close_wording():
    assert sections.similarity("Software Eng. Intern Acme", "Software Engineering Intern Acme Corp") >= 0.6
    assert sections.similarity("Barista Starbucks", "Software Engineering Intern Acme") < 0.6
    assert sections.similarity("", "anything") == 0


def _e(i, kind, title, org="", start="", end="", bullets="", on=1, **kw):
    return {"id": i, "kind": kind, "title": title, "org": org, "start": start, "end": end, "bullets": bullets,
            "skills": "", "on_resume": on, "degree": "", "field_of_study": "", "gpa": "", "location": "", **kw}


def test_entries_for():
    exps = [_e(1, "education", "B.S. Computer Science", "Stony Brook University", "Aug 2023", "May 2027", gpa="3.8"),
            _e(2, "education", "M.S. Data Science", "SBU", degree="Master of Science", field_of_study="Data Science"),
            _e(3, "work", "Software Intern", "Acme", "Jun 2025", "Present", "Built x\nShipped y", location="NYC"),
            _e(4, "work", "Old job", "Gone", on=0),
            _e(5, "project", "Job applier", ""),
            _e(6, "leadership", "President", "", ),
            _e(7, "skill", "Python")]
    edu, work, offer = sections.entries_for(exps, extras=set())
    assert [e.values["degree"] for e in edu] == ["B.S.", "Master of Science"]
    assert edu[0].values == {"school": "Stony Brook University", "degree": "B.S.", "field": "Computer Science",
                             "gpa": "3.8", "start": "Aug 2023", "end": "May 2027"}
    assert [e.values["title"] for e in work] == ["Software Intern"]
    assert work[0].present and work[0].values["description"] == "Built x\nShipped y"
    assert work[0].values["location"] == "NYC"
    assert [o["id"] for o in offer] == [5, 6]
    _, work2, _ = sections.entries_for(exps, extras={5, 6})
    proj, lead = work2[1], work2[2]
    assert proj.values["company"] == "Personal Project" and proj.note and "Personal Project" in proj.note
    assert lead.values["company"] == "President" and lead.note
