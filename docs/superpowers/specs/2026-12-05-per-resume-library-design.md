# Per-resume experience library — design

## Intent
Each resume owns its own set of experience-library entries. The person fixes up a resume outside the app,
replaces the file in the dashboard, re-runs extraction, and the entries linked to that resume are rewritten.

## Goals
- Run experience extraction on any chosen resume (not only at upload).
- Store experiences per resume (`experiences.resume_id`); hand-added entries have no resume.
- Replace an existing resume's file in place (same resume id, new file and text).
- After a replace, re-run extraction automatically; saving the reviewed drafts rewrites that resume's entries.

## Non-goals
- Deleting resumes, versioning old files, diffing old vs new entries.
- Any change to the filler / apply queue code (another branch works there).

## Decisions
- **Edits on re-run (person's pick): "Replace all, after review."** Drafts are reviewed on the Library page as
  today. Saving them deletes every entry linked to that resume (hand edits included) and inserts the kept drafts.
  Entries with no resume (hand-added) are never touched.
- Existing entries in older databases get `resume_id = NULL` (treated as hand-added).
- Claude prompts (feedback, cover letter, answer drafts) and the local pre-score use the *active library*:
  the default resume's entries plus hand-added ones. The Library page shows everything, with a "From" column.
- Replacing a file clears `scored_resume_id` for jobs scored against that resume, so batch scoring re-scores
  them; pre-scores are recomputed. The old file is deleted from disk after the new one is stored.
- A replace that fails text extraction leaves the resume unchanged and deletes the new upload.
- Editing an entry through the Library form keeps its resume link.

## Approaches considered
1. Column on `experiences` (chosen): smallest change, fits the existing single-table storage.
2. Join table resume↔experience: allows sharing an entry across resumes, but sharing conflicts with
   "rewrite the experiences connected to that resume".
3. Copy library per resume as JSON on the resume row: breaks the existing edit/delete UI.

## Left to the builder
Exact button wording and layout on the Resumes and Library pages.
