from app import finder
from app.sources.base import SourceError, make_job


def J(**kw):
    base = dict(source="s", external_id="1", title="Software Engineer", company="Acme",
                location="New York, NY", description="Python")
    base.update(kw)
    return make_job(**base)


def test_filters_blank_profile_accepts_all():
    assert finder.passes_filters(J(), {})


def test_filters_keywords_match_title_or_description():
    assert finder.passes_filters(J(), {"keywords": "rust, python"})
    assert not finder.passes_filters(J(), {"keywords": "nurse"})


def test_filters_exclude_senior():
    assert not finder.passes_filters(J(title="Senior Software Engineer"), {"exclude": "senior, staff"})


def test_filters_locations():
    p = {"locations": "boston, remote"}
    assert not finder.passes_filters(J(), p)
    assert finder.passes_filters(J(location="Remote - US"), p)
    assert finder.passes_filters(J(location="Boston, MA"), p)


def test_filters_remote_only():
    assert not finder.passes_filters(J(), {"remote_only": "yes"})
    assert finder.passes_filters(J(location="Remote"), {"remote_only": "yes"})


def test_run_find_source_failure_isolated(tmp_db):
    lists = lambda c: {"good": [J(external_id="1", title="A"), J(external_id="2", title="B")],
                       "bad": SourceError("bad.test: HTTP 500")}
    report = finder.run_find(client=object(), list_fetcher=lists, company_fetcher=lambda u, c: [])
    assert report["new"] == 2
    assert report["per_source"]["bad"] == "bad.test: HTTP 500"
    status = {r["source"]: r["ok"] for r in tmp_db.list_source_status()}
    assert status == {"good": 1, "bad": 0}


def test_run_find_dedups_across_sources(tmp_db):
    a = J(source="simplify_intern", external_id="x")
    b = J(source="greenhouse:acme", external_id="99")
    tmp_db.add_company("Acme", "https://boards.greenhouse.io/acme", "greenhouse", "acme")
    report = finder.run_find(client=object(), list_fetcher=lambda c: {"simplify_intern": [a]},
                             company_fetcher=lambda u, c: [b])
    assert report["new"] == 1
    assert len(tmp_db.list_jobs()) == 1


def test_run_find_company_error_isolated(tmp_db):
    tmp_db.add_company("Acme", "https://acme.example/careers", "careers_page", None)
    def boom(u, c):
        raise SourceError("acme.example: HTTP 403")
    report = finder.run_find(client=object(), list_fetcher=lambda c: {}, company_fetcher=boom)
    assert report["per_source"]["Acme"] == "acme.example: HTTP 403"


def test_run_find_calls_scorer_with_new_ids(tmp_db):
    got = []
    finder.run_find(client=object(), list_fetcher=lambda c: {"g": [J()]}, company_fetcher=lambda u, c: [],
                    scorer=got.append)
    assert len(got) == 1 and len(got[0]) == 1
