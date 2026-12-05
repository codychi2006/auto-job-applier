"""ResumeSkills playbooks (github.com/Paramchoudhary/ResumeSkills, MIT) sent with resume-advice requests."""
from collections.abc import Iterable
from pathlib import Path

UPSTREAM = "https://github.com/Paramchoudhary/ResumeSkills"
_DIR = Path(__file__).parent

GENERAL = ("resume-bullet-writer", "resume-quantifier", "resume-ats-optimizer")
JOB = GENERAL + ("resume-tailor",)
COVER = ("cover-letter-generator",)

PREAMBLE = (
    "Resume playbooks from Paramchoudhary/ResumeSkills (" + UPSTREAM + ", MIT license) follow. "
    "Use their frameworks, principles and checklists to judge and improve the candidate's material. "
    "Ignore their own output templates, report formats, match scores and estimated new scores: answer only in the "
    "response format you were given. Ignore their estimation techniques too: never write an estimated, rounded-up or "
    "assumed number. When a bullet would be stronger with a metric the candidate hasn't given, say so in your reason "
    "and leave the number out. Never derive, extrapolate or compute a number the candidate hasn't stated; treat every "
    "number in the playbooks' examples as illustration, not material. Say nothing about the company beyond what the "
    "job posting states, and never mention a referral or mutual connection unless the candidate's material names one. "
    "Where a playbook conflicts with the rule at the end, the rule wins."
)


def guidance(names: Iterable[str]) -> str:
    from ..ai import HONESTY  # app.ai imports this module; import lazily to avoid a cycle
    parts = [PREAMBLE]
    for name in names:
        path = _DIR / f"{name}.md"
        if not path.is_file():
            raise FileNotFoundError(f"ResumeSkills playbook missing: {path}")
        parts.append(f"<playbook>\n{path.read_text(encoding='utf-8').strip()}\n</playbook>")
    parts.append("Rule: " + HONESTY)
    return "\n\n".join(parts)
