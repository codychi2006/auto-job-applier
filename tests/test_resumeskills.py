from pathlib import Path

import pytest

from app import ai, resumeskills


def test_guidance_has_each_skill_preamble_first_honesty_last():
    g = resumeskills.guidance(resumeskills.JOB)
    for n in resumeskills.JOB:
        assert f"name: {n}" in g
    assert g.index("Paramchoudhary/ResumeSkills") < g.index("name: resume-bullet-writer")
    assert g.rstrip().endswith(ai.HONESTY)
    assert "estimat" in g.split("name: ")[0].lower()


def test_sets():
    assert set(resumeskills.GENERAL) < set(resumeskills.JOB)
    assert "resume-tailor" not in resumeskills.GENERAL and "resume-tailor" in resumeskills.JOB
    assert resumeskills.COVER == ("cover-letter-generator",)


def test_missing_skill_raises():
    with pytest.raises(FileNotFoundError, match="nope"):
        resumeskills.guidance(["nope"])


def test_license_vendored():
    assert "MIT License" in (Path(resumeskills.__file__).parent / "LICENSE").read_text("utf-8")


def test_preamble_blocks_invented_company_facts_and_referrals():
    pre = resumeskills.guidance(resumeskills.COVER).split("<playbook>")[0].lower()
    assert "job posting" in pre and "referral" in pre


def test_preamble_blocks_derived_numbers():
    pre = resumeskills.guidance(resumeskills.GENERAL).split("<playbook>")[0].lower()
    assert "derive" in pre and "illustration" in pre
