"""Apply links hidden in page elements (Pinterest: the application is an embedded Greenhouse frame, not a link)."""
import shutil
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from app import filler

FORMS = Path(__file__).parent / "fixtures" / "forms"
FORM = (FORMS / "greenhouse.html").read_text()
OTHER_JOB = "<html><body><h1>Some other job</h1><p>Posting text only.</p></body></html>"
SEARCH = '<form><label for="q">Search jobs</label><input id="q" name="q" type="text"></form>'
CAREERS = "https://careers.example.com/jobs/123"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        exe = shutil.which("google-chrome") or shutil.which("chromium")
        b = p.chromium.launch(headless=True, executable_path=exe) if exe else p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def page(browser):
    pg = browser.new_page()
    seen = []

    def job_site(route):
        seen.append(route.request.url)
        body = OTHER_JOB if "other" in route.request.url else FORM
        route.fulfill(status=200, content_type="text/html", body=body)
    for host in ("**://boards.greenhouse.io/**", "**://job-boards.greenhouse.io/**", "**://jobs.lever.co/**"):
        pg.route(host, job_site)
    pg.seen = seen
    yield pg
    pg.close()


def open_careers(page, body, url=CAREERS):
    page.route(url.split("?")[0] + "*", lambda r: r.fulfill(status=200, content_type="text/html",
                                                           body="<html><body>%s</body></html>" % body))
    page.goto(url)
    page.wait_for_timeout(300)


def names(fields):
    return [f.label for f in fields]


def test_iframe_form_found_even_with_search_box(page):
    open_careers(page, "<h1>Engineer</h1>" + SEARCH +
                 '<iframe src="https://job-boards.greenhouse.io/embed/job_app?for=acme&token=1" width=800 height=900></iframe>')
    fields = filler.scan_form_anywhere(page)
    assert any("First Name" in n for n in names(fields))
    assert "greenhouse.io" in page.url


def test_lazy_iframe_not_loaded_yet_is_followed_by_src(page):
    # far below the fold with loading=lazy: Chrome hasn't loaded it, so it isn't among page.frames' loaded forms
    open_careers(page, '<div style="height:20000px">' + SEARCH + '</div>'
                 '<iframe loading="lazy" src="https://job-boards.greenhouse.io/embed/job_app?for=acme&token=2"></iframe>')
    page2, fields = filler.reach_form(page, wait_ms=300)
    assert any("First Name" in n for n in names(fields))


@pytest.mark.parametrize("element", [
    '<div class="apply-card" data-href="https://boards.greenhouse.io/acme/jobs/3"><img alt="" src="x.png" width=300 height=200></div>',
    '<div role="img" onclick="window.open(\'https://boards.greenhouse.io/acme/jobs/4\')" style="width:300px;height:200px;background:#eee"></div>',
    '<a href="https://jobs.lever.co/acme/5/apply"><img alt="" src="x.png" width=300 height=200></a>',
    '<embed type="text/html" src="https://boards.greenhouse.io/embed/job_app?for=acme&token=6" width=800 height=900>',
])
def test_reach_form_follows_hidden_link(page, element):
    open_careers(page, "<h1>Engineer</h1><p>About the role.</p>" + element)
    page2, fields = filler.reach_form(page, wait_ms=500)
    assert any("First Name" in n for n in names(fields))


def test_real_apply_button_beats_link_in_attribute(page):
    open_careers(page, '<h1>Engineer</h1><a href="https://boards.greenhouse.io/acme/jobs/7">Apply</a>'
                 '<ul><li data-url="https://boards.greenhouse.io/acme/jobs/other-8">Similar job</li></ul>')
    cands = filler._apply_candidates(page, set())
    assert cands[0]["text"] == "Apply"
    assert any("other-8" in c["href"] for c in cands[1:])


def test_frame_beats_apply_button(page):
    # an "Apply" anchor that only scrolls down to the embedded form must not be the first thing tried
    open_careers(page, '<h1>Engineer</h1><button onclick="location.hash=\'app\'">Apply</button>'
                 '<div id="app"><iframe loading="lazy" style="margin-top:20000px" '
                 'src="https://job-boards.greenhouse.io/embed/job_app?for=acme&token=9"></iframe></div>')
    cands = filler._apply_candidates(page, set())
    assert "greenhouse.io" in cands[0]["href"]


def test_unrelated_hosts_ignored(page):
    open_careers(page, '<h1>Engineer</h1><div data-href="https://www.youtube.com/watch?v=x"></div>'
                 '<iframe src="about:blank"></iframe><a href="https://example.com/x"><img src="x.png"></a>')
    assert filler._apply_candidates(page, set()) == []


def test_greenhouse_embed_script_builds_frame_url(page):
    # The Greenhouse embed script draws the frame from ?gh_jid=; build its address even before it is drawn.
    open_careers(page, '<h1>Engineer</h1><div id="grnhse_app"></div>'
                 '<script src="https://boards.greenhouse.io/embed/job_board/js?for=pinterest"></script>',
                 url=CAREERS + "?gh_jid=7654321")
    cands = filler._apply_candidates(page, set())
    assert cands and cands[0]["href"] == "https://boards.greenhouse.io/embed/job_app?for=pinterest&token=7654321"
    page2, fields = filler.reach_form(page, wait_ms=500)
    assert any("First Name" in n for n in names(fields))


def test_hidden_link_tried_once(page):
    open_careers(page, '<div data-href="https://boards.greenhouse.io/acme/jobs/other-10"></div>')
    page2, fields = filler.reach_form(page, wait_ms=300)
    assert not filler.looks_like_application(fields)
    assert len([u for u in page.seen if "other-10" in u]) == 1


def test_list_of_other_jobs_is_not_followed(page):
    jobs = "".join('<li data-href="https://boards.greenhouse.io/acme/jobs/other-%d">Job %d</li>' % (i, i) for i in range(5))
    open_careers(page, "<h1>Engineer</h1><ul>%s</ul>" % jobs)
    assert filler._apply_candidates(page, set()) == []


# ---- C's page log (2026-12-08 04:28, OCLC on Workday): 2 s after the posting loaded, before Workday drew its Apply
# button, the app followed the logo link (an image link to the careers home) and landed on the list of other jobs ----
WD = "https://oclc.wd1.myworkdayjobs.com/en-US/OCLC_Careers/job/Dublin-OH--Hybrid/Software-Engineer-Summer-Intern_R1"
LATE_APPLY = ('<a href="https://oclc.wd1.myworkdayjobs.com/en-US/OCLC_Careers"><img alt="" width=40 height=20></a>'
              '<h1>Software Engineer Summer Intern</h1><div id="slot"></div>'
              '<script>setTimeout(() => { const a = document.createElement("a"); a.href = location.href + "/apply"; '
              'a.textContent = "Apply"; document.getElementById("slot").appendChild(a); }, 1500)</script>')


def test_hidden_links_dont_cut_short_the_wait_for_a_late_apply_button(page):
    page.route("https://oclc.wd1.myworkdayjobs.com/**", lambda r: r.fulfill(
        status=200, content_type="text/html", body="<html><body>%s</body></html>" % (
            LATE_APPLY if r.request.url == WD else "<h1>%s</h1>" % r.request.url)))
    page.goto(WD)
    page, _ = filler.reach_form(page, tries=1, wait_ms=5000)
    assert page.url == WD + "/apply"


def test_a_link_back_up_to_the_careers_home_is_never_an_apply_link(page):
    open_careers(page, '<a href="https://oclc.wd1.myworkdayjobs.com/en-US/OCLC_Careers"><img alt=""></a><h1>Job</h1>',
                 url=WD)
    assert filler._hidden_candidates(page) == []
