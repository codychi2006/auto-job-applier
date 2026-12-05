import docx
import pytest

from app.resume import ResumeError, extract_text
from tests.pdfgen import make_pdf

LINES = ["Jordan Doe", "Software Engineering Intern, Acme Corp, Summer 2026",
         "Built a Python data pipeline processing 2M rows per day",
         "Stony Brook University, B.S. Computer Science, 2027",
         "Skills: Python, SQL, React, Docker, AWS, Git, Linux"]


def test_docx_text(tmp_path):
    d = docx.Document()
    for l in LINES:
        d.add_paragraph(l)
    p = tmp_path / "r.docx"
    d.save(p)
    assert "Python data pipeline" in extract_text(p)


def test_pdf_text(tmp_path):
    p = tmp_path / "r.pdf"
    make_pdf(p, LINES)
    assert "Stony Brook University" in extract_text(p)


def test_txt_text(tmp_path):
    p = tmp_path / "r.txt"
    p.write_text("\n".join(LINES))
    assert "Jordan Doe" in extract_text(p)


def test_empty_pdf_rejected(tmp_path):
    p = tmp_path / "scan.pdf"
    make_pdf(p, [])
    with pytest.raises(ResumeError, match="scanned PDF"):
        extract_text(p)


def test_bad_extension(tmp_path):
    p = tmp_path / "r.png"
    p.write_bytes(b"x")
    with pytest.raises(ResumeError):
        extract_text(p)
