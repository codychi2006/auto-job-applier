"""A cover letter's text as a plain one-column PDF, for the site's cover letter upload."""
import re
from pathlib import Path

from fpdf import FPDF

# Claude's typography, mapped to what the PDF's built-in font (Latin-1) can show
_ASCII = {"‘": "'", "’": "'", "‚": "'", "“": '"', "”": '"', "„": '"',
          "–": "-", "—": " - ", "‒": "-", "−": "-", "•": "-", "…": "...",
          " ": " ", " ": " ", "​": ""}


def _latin1(text: str) -> str:
    text = "".join(_ASCII.get(ch, ch) for ch in text)
    return text.encode("latin-1", "replace").decode("latin-1")


def file_name(profile: dict) -> str:
    name = f"{profile.get('first_name', '') or ''} {profile.get('last_name', '') or ''}".strip()
    name = re.sub(r'[\\/:*?"<>|]', "", name)
    return f"{name} Cover Letter.pdf" if name else "Cover Letter.pdf"


def write_pdf(text: str, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = FPDF(format="Letter")
    pdf.set_margins(25, 25, 25)
    pdf.set_auto_page_break(True, margin=25)
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    for para in _latin1(text.replace("\r\n", "\n")).split("\n"):
        if para.strip():
            pdf.multi_cell(0, 5.5, para.strip(), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(5.5)
    pdf.output(str(path))
    return path


def for_job(job_id: int, text: str | None = None, profile: dict | None = None) -> Path | None:
    """The job's cover letter as a PDF to upload: the given text, else the latest saved one. None when empty."""
    from . import db
    from .config import upload_dir
    if text is None:
        text = (db.latest_feedback("cover_letter", job_id) or {}).get("text") or ""
    if not text.strip():
        return None
    return write_pdf(text, upload_dir() / "cover_letters" / str(job_id) / file_name(profile if profile is not None else db.get_profile()))
