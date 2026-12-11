"""Cover letter box on the review form: drafted by Claude, saved as a PDF, attached on Save and fill."""
from pypdf import PdfReader

from app import coverpdf


def _text(p):
    return "\n".join(pg.extract_text() for pg in PdfReader(str(p)).pages)


def test_pdf_has_text(tmp_path):
    p = coverpdf.write_pdf("Dear Hiring Team,\n\nI built a Flask app used by 40 students.", tmp_path / "c.pdf")
    assert p.exists() and "Flask app used by 40 students" in _text(p)


def test_pdf_handles_unicode_punctuation(tmp_path):
    p = coverpdf.write_pdf("I “love” it — really • truly… café 中", tmp_path / "c.pdf")
    t = _text(p)
    assert '"love"' in t and "really" in t and "café" in t


def test_pdf_long_text_wraps_pages(tmp_path):
    p = coverpdf.write_pdf(("word " * 300 + "\n") * 10, tmp_path / "c.pdf")
    assert len(PdfReader(str(p)).pages) >= 2


def test_file_name():
    assert coverpdf.file_name({"first_name": "Ada", "last_name": "Lo"}) == "Ada Lo Cover Letter.pdf"
    assert coverpdf.file_name({}) == "Cover Letter.pdf"
    assert coverpdf.file_name({"first_name": "A/B"}) == "AB Cover Letter.pdf"
