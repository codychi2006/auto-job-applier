from app import leaks

PROFILE = {"first_name": "Jordan", "last_name": "Rivera", "email": "jordan.rivera@real.edu", "phone": "6315550199",
           "linkedin": "https://www.linkedin.com/in/jrivera-real", "github": "", "website": ""}
RESUME = ("Built a distributed scheduling service for campus shuttles that cut average wait times by forty percent "
          "across three routes.")


def test_flags_profile_values():
    assert any("email" in r for r in leaks.find('x = "jordan.rivera@real.edu"', PROFILE, []))
    assert any("phone" in r for r in leaks.find('phone = "(631) 555-0199"', PROFILE, []))
    assert any("LinkedIn" in r for r in leaks.find("see linkedin.com/in/jrivera-real", PROFILE, []))
    assert any("name" in r for r in leaks.find("Applicant: Jordan Rivera", PROFILE, []))
    assert any("name" in r for r in leaks.find('last = "Rivera"', PROFILE, []))


def test_allows_made_up_values():
    text = 'email = "me@x.com"\nother = "c@example.com"\nphone = "555-123-4567"\nname = "Ada Lovelace"\n'
    assert leaks.find(text, PROFILE, [("your resume", RESUME)]) == []


def test_flags_copied_resume_text():
    text = 'desc = "Built a distributed scheduling service for campus shuttles that cut average wait"\n'
    reasons = leaks.find(text, PROFILE, [("your resume", RESUME)])
    assert reasons and "your resume" in reasons[0]


def test_short_copies_are_fine():
    assert leaks.find('label = "campus shuttles"', PROFILE, [("your resume", RESUME)]) == []


def test_empty_profile_and_short_names():
    code = "def fill(page):\n    return page.locator('#al').fill('x')\n"
    assert leaks.find(code, {}, []) == []
    assert leaks.find(code + "always = True\n", {"first_name": "Al", "last_name": "Li"}, []) == []


def test_reason_hides_value():
    reasons = leaks.find('x = "jordan.rivera@real.edu"', PROFILE, [])
    assert reasons and all("jordan" not in r.lower() for r in reasons)


def test_added_lines_only_plus_lines():
    diff = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old = 1\n+new = 2\n context\n"
    assert leaks.added_lines(diff) == "new = 2"


def test_private_texts_reads_resume_and_long_answers(tmp_db):
    tmp_db.add_resume("r.pdf", "/tmp/r.pdf", RESUME)
    with tmp_db.db() as c:
        c.execute("INSERT INTO questions(norm_text, text, kind, answer) VALUES('why','Why?','writing',?)",
                  ("I want to build tools that help riders get where they are going on time.",))
        c.execute("INSERT INTO questions(norm_text, text, kind, answer) VALUES('c','Color?','short','blue')")
    labels = [l for l, _ in leaks.private_texts()]
    assert labels == ["your resume", "one of your saved answers"]


def test_common_word_last_name_only_flagged_in_strings():
    p = {"first_name": "Sam", "last_name": "Field"}
    assert leaks.find("field = page.locator(x)\nfor f in fields: pass", p, []) == []
    assert leaks.find('name = "Field"', p, []) != []


def test_full_name_needs_word_boundaries():
    assert leaks.find("normal\n    lines = 1", {"first_name": "Al", "last_name": "Li"}, []) == []
    assert leaks.find('x = "Al Li"', {"first_name": "Al", "last_name": "Li"}, []) != []
