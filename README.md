# Auto Job Applier

A dashboard that runs on your own computer. It finds jobs, tells you how to tailor your resume for each one, remembers your answers to application questions, and fills in applications for you to review and submit.

**It never presses Submit.** You review every application and submit it yourself.

## What it does

- **Finds jobs** from:
  - companies' own career pages (Greenhouse, Lever, Ashby, Workable and SmartRecruiters boards are detected automatically; other pages are read for posted jobs)
  - Simplify's internship and new-grad lists
  - Remotive, Arbeitnow, The Muse and RemoteOK
  - any link you paste
- **Scores fit** (0–100) against your default resume with Claude. Up to 50 new jobs are scored per "Find jobs" click; you can change the cap on the Profile page.
- **Resume feedback** for each job:
  - what to cut
  - what to replace, and with what
  - what to add from your experience library
  - things you could go do to close real gaps
- **Cover letters** you can edit.
- **Answer memory:**
  - short answers fill themselves after you confirm them 3 times in a row; changing or skipping one resets the count
  - writing answers always show your previous answer and ask before reusing it, and every version is kept
- **Quick lane** opens your best-scoring jobs in batches of tabs, already filled in.

LinkedIn, Indeed, Handshake and Glassdoor don't allow automated tools, so the app never reads those sites:
- To add one of their jobs, paste the title and description.
- If their Apply button goes to the company's own site, paste that link too and the filler works as normal.
- Otherwise the app opens the page for you and shows your saved answers so you can copy them in.

## Setup (once)

You need Python 3.11+ and Google Chrome.

```bash
git clone <your repo url> auto-job-applier
cd auto-job-applier
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium        # only needed if Google Chrome isn't installed
```

Claude access: sign in with `ant auth login`, or set an API key:

```bash
ant auth login   # or set ANTHROPIC_API_KEY
```

## Run

```bash
./run.sh          # Windows: run.bat
```

Then open http://localhost:8000.

## First run

1. **Profile:** fill in your contact details and search filters. Leave keywords blank to see any role.
2. **Resumes:** upload your resume (PDF, DOCX or TXT). Claude drafts experience-library entries from it.
3. **Experience library:** review those drafts, then add anything that isn't on your resume (projects, clubs, coursework).
4. **Companies:** paste the careers pages of companies you like.
5. **Jobs:** click **Find jobs**.
6. Open a job, then use **Resume feedback**, **Write cover letter** and **Fill application**.
7. The browser window opens with the form filled in. Check it, press Submit there, then click **I submitted it** in the dashboard.

Your data stays in `data/` on your computer. That folder is not committed to git.

## Development

```bash
pytest -q
python scripts/capture_fixtures.py   # refresh test fixtures from the live job APIs
```
