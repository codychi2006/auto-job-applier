# Cover letter box on the review form, and grading written answers (short design)

**Why:** C wants applications that need a cover letter to get one without leaving the review form, and a way to
check that written answers (and the cover letter) are good before submitting. "cvs" in the request was read as
cover letters: the app only drafts cover letters with Claude, never resumes.

**Today:** a cover letter is written from the job page only; the review form has an "Attach cover letter"
checkbox that saves it as .docx, and only if one was written first. Nothing grades written answers (the AI tone
check covers the resume only).

**Goals**
1. When a page has a cover letter upload, the review form shows a textbox prefilled with the job's cover letter:
   the saved one if any, otherwise a Claude draft made while the page is prepared (or a "Draft with Claude"
   button if the draft isn't there yet). On Save and fill, the text is saved as the job's cover letter, turned
   into a PDF named "First Last Cover Letter.pdf", and uploaded. An empty box attaches nothing.
2. A "Grade it" button under every written answer and the cover letter box (review form and job page). Claude
   returns a letter grade A-F, one line on what works, up to three specific fixes, and lines that sound generic
   or AI-written with a rewrite. Never automatic, never blocks saving.

**Non-goals:** the own-Chrome extension path (no cover letter upload there today); automatic grading.

**Anti-goals:** inventing facts in drafts or rewrites (HONESTY rule); claiming certainty about AI detection.

**Approaches:** (1) draft in the background when the page is planned, box on the review form (chosen: the box is
usually prefilled by the time C opens the form); (2) draft only when C presses a button (one fewer Claude call
per job, but C waits every time). Grading: button (chosen) vs automatic after every draft (adds a Claude call per
answer and slows the run).

**Decided:** PDF via fpdf2 (new dependency), core Helvetica with common Unicode punctuation mapped to ASCII. An
auto-continued page with an optional cover upload attaches the saved letter if there is one; a page whose cover
upload is required stops for review when no letter is saved. The grade is not stored.

**Builder's calls:** prompt wording; where the PDF is written (upload dir, per job); JSON endpoints for draft and
grade like the existing "Draft with Claude".
