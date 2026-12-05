# Vendored ResumeSkills

These playbooks are copied word for word from
[Paramchoudhary/ResumeSkills](https://github.com/Paramchoudhary/ResumeSkills)
at commit `74ae19e7c62b0516d1c298328e5544976c12da5d`, under the MIT license in `LICENSE`.
Each `<skill>.md` is that skill's `SKILL.md`.

`guidance()` in `__init__.py` sends them with resume feedback and cover-letter requests.
The app's honesty rule overrides them: Claude never writes estimated numbers.

To refresh: clone the repo, copy `skills/<skill>/SKILL.md` over `<skill>.md` for each file here,
update the commit above, and run the tests.
