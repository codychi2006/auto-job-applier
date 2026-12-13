from app import privacy

PROFILE = {"first_name": "Cody", "last_name": "Chiwell", "email": "cody.c@example.edu", "phone": "(631) 555-0199",
           "linkedin": "https://www.linkedin.com/in/codyc", "github": "https://github.com/codyc",
           "website": "https://codyc.dev", "school": "Stony Brook University", "gpa": "3.85", "location": "Stony Brook, NY"}

RESUME = ("Cody Chiwell\ncody.c@example.edu | 631.555.0199 | linkedin.com/in/codyc | github.com/codyc | codyc.dev\n"
          "Stony Brook University, B.S. Computer Science, GPA 3.85, May 2027 (2027-05)\n"
          "Algorithms tutor. Cody led a team; Chiwell Lab intern. Other contact: jane@x.org, +1 212-555-0101")


def test_redact_profile_values():
    out = privacy.redact(RESUME, PROFILE)
    for leak in ("Cody", "Chiwell", "cody.c@example.edu", "631.555.0199", "linkedin.com/in/codyc", "github.com/codyc",
                 "codyc.dev", "jane@x.org", "212-555-0101"):
        assert leak not in out, leak
    for kept in ("Stony Brook University", "3.85", "2027-05", "May 2027", "Algorithms", "Computer Science"):
        assert kept in out, kept
    assert "[name]" in out and "[email]" in out and "[phone]" in out and "[linkedin]" in out and "[github]" in out


def test_redact_without_profile_still_scrubs_patterns():
    out = privacy.redact("reach me at a.b@c.io or (516) 555-0123; GPA 3.9", None)
    assert "a.b@c.io" not in out and "555-0123" not in out and "3.9" in out


def test_first_name_whole_word_case_sensitive():
    out = privacy.redact("Al wrote Algorithms; also algae", {"first_name": "Al", "last_name": "Xu"})
    assert out.startswith("[name] wrote Algorithms; also algae")


def test_restore_name():
    assert privacy.restore("Sincerely,\n[name]", PROFILE) == "Sincerely,\nCody Chiwell"
    assert privacy.restore("Sincerely, [name]", {}) == "Sincerely, [name]"


def test_sensitive_questions():
    for q in ("Gender", "What are your pronouns?", "Race", "Ethnicity", "Are you Hispanic or Latino?",
              "Veteran status", "Do you have a disability?", "Sexual orientation", "Date of birth", "Age range",
              "Religion", "Marital status", "Do you identify as transgender?"):
        assert privacy.sensitive(q), q
    for q in ("Are you authorized to work in the US?", "GPA", "School", "Will you require sponsorship?",
              "Why this company?", "Page"):
        assert not privacy.sensitive(q), q
