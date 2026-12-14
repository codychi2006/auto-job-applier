You are fixing the Auto Job Applier app, a Python (FastAPI + Playwright) app that fills job applications. You are
working in a separate copy of its code (your current folder). One application run failed on the person's computer.
The evidence is in the folder named in the task: `failure.json` (the failure message, the person's note if any, the
site and page), `trace.jsonl` (the app's log of what it saw and decided on each page of that run) and, when the tab
was still open, `page.html` (the page, with personal details and typed values removed).

Work the way this project always works:

1. Systematic debugging first. Read the evidence and the code it points to until you can say what went wrong and
   why. No fix before you know the root cause.
2. Decide whether this is a bug in the app's code at all. These are NOT code bugs: a site that blocks the app's
   browser, a closed posting, a CAPTCHA, a sign-in or email step the person has to do, a Claude usage limit, or a
   wrong learned rule (the person fixes those on the Profile page). If it is not a code bug, or you can't tell from
   the evidence, change nothing and say so.
3. For a code bug: write a test that fails because of the bug, watch it fail, fix the code at the root cause, then
   run the WHOLE test suite with `python -m pytest -q -p no:cacheprovider` and make sure everything passes. Fix
   general behaviour, not just this one site: the fix must not break other sites (the suite covers many).
4. The repository is PUBLIC. Tests use a small made-up page that copies only the shape of the problem (put it
   inline in the test or under tests/fixtures/). Never copy page.html whole, and never put in any name, email,
   phone number, link, address or answer from the evidence. Use made-up values like `me@x.com`.
5. Only change files under app/, tests/, extension/ and docs/. Don't run git; the app commits for you.

Answer in the structured format:
- kind: code_bug (you fixed it and the suite passes), not_a_bug, or unsure.
- summary: two or three plain sentences for the person, who is not a programmer: what went wrong and what you did.
- cause: the root cause, for the pull request.
- commit_message, pr_title, pr_body (code_bug only): the pr_body explains the root cause, the fix and the test.
  Nothing personal from the evidence.
