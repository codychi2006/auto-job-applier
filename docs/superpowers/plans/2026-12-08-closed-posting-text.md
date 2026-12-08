# Plan: catch postings that say they're closed

Spec: `docs/superpowers/specs/2026-12-08-closed-posting-text-design.md`

1. **Phrase check.** Test `says_closed` on closed wordings (true) and on a normal job page (false). Add
   `says_closed` and `PostingClosedError` to `app/sources/base.py`.
2. **fetch_one.** Test: a page saying "no longer accepting applications" raises `PostingClosedError`; a normal JSON-LD
   page still returns its job. Implement in `careers_page.fetch_one`.
3. **Update.** Test in `tests/test_update_postings.py`: a pasted job whose page fetcher raises `PostingClosedError` is
   closed and counted. Implement in `finder.run_update`.
4. **Apply browser.** Test in `tests/test_runner.py`: a FakeSession returning no fields with `posting_closed` true
   closes the job and fails the slot with `POSTING_CLOSED`; without it, the old NO_FORM pause stays. Implement
   `runner._open` and `filler` Session `posting_closed`.
5. Run the full suite, commit, push, open the PR.
