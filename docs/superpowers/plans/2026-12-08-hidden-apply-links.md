# Plan: open apply links hidden in page elements

Spec: docs/superpowers/specs/2026-12-08-hidden-apply-links-design.md

1. Fixtures: `hidden_iframe_with_search.html` (search box + Greenhouse-style iframe), `hidden_lazy_iframe.html`,
   `hidden_data_attr.html`, `hidden_onclick.html`, `hidden_img_link.html`, `gh_embed_script.html`. Local file links
   stand in for job sites, so tests mark `file:` URLs ending in a known fixture as allowed via a test hook.
2. Failing tests (tests/test_hidden_apply.py): scan_form_anywhere finds the iframe form despite a search box;
   reach_form follows a data attribute / onclick / image link to the form; a real Apply button beats an attr link;
   the gh_jid builder produces the embed URL; unrelated hosts are ignored.
3. Implement in app/filler.py: `scan_form_anywhere` change, `HIDDEN_APPLY_JS`, `_hidden_candidates`,
   merge into `_apply_candidates`, trace line.
4. Run the new tests, then the whole suite.
