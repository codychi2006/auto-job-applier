# Plan: big-company filter, hide applied, drop Find jobs

Spec: `docs/superpowers/specs/2026-12-08-big-company-filter-design.md`. TDD each task; run `pytest -q` at the end.

1. **bigco module** (`app/bigco.py`, `tests/test_bigco.py`): tests for `norm`, `matches` (suffix forms match, prefix-of-word does not), `names()` default vs saved setting. Implement.
2. **list_jobs flags** (`app/db.py`, `tests/test_bigco.py`): tests that `big_only=True` keeps only listed companies and `hide_applied=True` drops applied/interviewing/offer/rejected but keeps new/saved/ready. Implement via `create_function("is_big", ...)`.
3. **Jobs page** (`app/main.py`, `jobs.html`, `tests/test_bigco.py`, update `tests/test_filters.py`): applied hidden by default, shown with `show_applied=1` or `status=applied`; `big=1` filters and is remembered in `last_filter`.
4. **Profile list** (`app/main.py`, `profile.html`): textarea saves `big_companies`; empty restores default. Test.
5. **Drop Find jobs** (`app/main.py`, `jobs.html`, README, `profile.html` cap label, tests): test that `/` has no Find button and `POST /find` is gone; move the last-filter scoring test to `_do_update`.
6. Full suite, commit, push, PR.
