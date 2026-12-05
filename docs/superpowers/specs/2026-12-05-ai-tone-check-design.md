# AI tone check for the resume (short design)

**Why:** C has heard that many HR teams screen out applications that read as AI-written. C wants a check on
their resume, in the general resume advice only (not per job, not on cover letters or drafted answers).

**Goals:** a "Check AI tone" button on the Resumes page, next to "General resume feedback". It reads the
default resume through the existing Claude connection and shared call limit, and shows:
- a rough level (low / medium / high) and one line on why;
- each line that reads as AI-written, quoted exactly, with its tell (buzzword stack, vague claim with no
  number, repeated sentence shape, etc.) and a rewrite that keeps the same facts.

**Non-goals:** checking cover letters, drafted answers or per-job feedback; automatic checks.

**Anti-goals:** inventing facts or metrics in rewrites (HONESTY rule applies); claiming certainty. The card
always says AI detectors are unreliable and this only checks whether it sounds generic.

**Approaches:** (1) own button and own saved result (chosen: rerun after edits without redoing the full
feedback); (2) fold into General feedback (one call, but every feedback run pays for it and the job-page
feedback schema changes).

**Decided:** result saved as feedback kind `ai_tone` with the resume id. The Resumes page shows it only for
the current default resume; replacing that resume's file deletes its check.

**Builder's calls:** exact prompt wording; tells list in the prompt; level as a Literal.
