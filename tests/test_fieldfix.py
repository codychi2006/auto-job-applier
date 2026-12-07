from app import fieldfix


def test_phone_mask_counts_as_stuck():
    assert fieldfix.stuck("tel", "6315550100", "(631) 555-0100") is True
    assert fieldfix.stuck("tel", "6315550100", "") is False


def test_text_compares_letters_and_digits():
    assert fieldfix.stuck("text", "they/them", "They / them") is True
    assert fieldfix.stuck("text", "they/them", "the") is False
    assert fieldfix.stuck("textarea", "Line one\nLine two", "Line one\r\nLine two") is True


def test_dates_compare_by_date():
    assert fieldfix.stuck("date", "05/15/2027", "2027-05-15") is True
    assert fieldfix.stuck("text", "May 2027", "05/2027") is True
    assert fieldfix.stuck("text", "05/2027", "") is False
    assert fieldfix.stuck("month", "2027-05", "2027-06") is False


def test_checkbox_and_unchecked_types():
    assert fieldfix.stuck("checkbox", "Yes", "Yes") is True
    assert fieldfix.stuck("checkbox", "Yes", "") is False
    assert fieldfix.stuck("checkbox", "No", "") is True
    for t in ("select", "radio", "combobox", "listbox", "buttons", "checkbox_group", "file"):
        assert fieldfix.stuck(t, "x", "") is None


def test_format_date():
    assert fieldfix.format_date("May 2027", "MM/YYYY") == "05/2027"
    assert fieldfix.format_date("2027-05-15", "DD.MM.YY") == "15.05.27"
    assert fieldfix.format_date("2027-05-15", "MMM D, YYYY") == "May 15, 2027"
    assert fieldfix.format_date("2027-05-15", "MMMM YYYY") == "May 2027"
    assert fieldfix.format_date("5/3/2027", "M/D/YYYY") == "5/3/2027"
    assert fieldfix.format_date("soon", "MM/YYYY") is None


def test_saved_fix_roundtrip(tmp_db):
    fieldfix.save_fix("jobs.x.com", "Start date *", "text", {"fix": "format", "pattern": "MM/YYYY"})
    assert fieldfix.saved_fix("jobs.x.com", "start date", "text") == {"fix": "format", "pattern": "MM/YYYY"}
    assert fieldfix.saved_fix("other.com", "start date", "text") is None
    row = fieldfix.field_fixes()[0]
    assert row["host"] == "jobs.x.com" and row["fix"]["pattern"] == "MM/YYYY"
    fieldfix.used_fix("jobs.x.com", "Start date", "text")
    assert fieldfix.field_fixes()[0]["uses"] == 1
    fieldfix.forget_fix("jobs.x.com", row["label_norm"], "text")
    assert fieldfix.field_fixes() == []


def test_fix_field_sends_only_this_field(tmp_db):
    from app import ai
    from app.ai_models import FieldFix
    from tests.fakeai import FakeClient
    fake = FakeClient(default=FieldFix(fix="format", pattern="MM/YYYY", note="masked month box"))
    info = {"label": "Start date", "field_type": "text", "placeholder": "MM/YYYY", "html": "<input id=sd>",
            "error": "Enter a valid date", "intended": "May 2027", "current": ""}
    got = ai.fix_field(info, client=fake)
    assert got.fix == "format" and got.pattern == "MM/YYYY"
    sent = fake.calls[0]["messages"][0]["content"]
    for want in ("Start date", "MM/YYYY", "May 2027", "<input id=sd>", "Enter a valid date"):
        assert want in sent
    assert fake.calls[0]["model"] == ai.score_model()
