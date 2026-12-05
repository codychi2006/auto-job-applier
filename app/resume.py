"""Resume text extraction."""
from pathlib import Path

import docx
from pypdf import PdfReader

MIN_CHARS = 200


class ResumeError(Exception):
    pass


def extract_text(path: Path) -> str:
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            text = "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
        elif ext == ".docx":
            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                parts += [c.text for row in t.rows for c in row.cells]
            text = "\n".join(parts)
        elif ext == ".txt":
            text = path.read_text(errors="replace")
        else:
            raise ResumeError("Upload a PDF, DOCX or TXT resume.")
    except ResumeError:
        raise
    except Exception as e:
        raise ResumeError(f"Couldn't read that file ({e.__class__.__name__}).") from e
    text = text.strip()
    if len(text) < MIN_CHARS:
        raise ResumeError("No text found — is this a scanned PDF? Upload a text PDF or DOCX.")
    return text
