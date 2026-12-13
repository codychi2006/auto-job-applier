"""How eval answers are graded and summed up. Fixed rules against labels: no AI here."""
import re

LABELS = ("strong", "maybe", "poor")
UNTICKED = {"no", "false", "unchecked", "off"}


PROMPT_CUTS = (80, 50)  # the fit prompt's own bands: 80+ strong, 50-79 plausible with gaps, below 50 poor


def band(score: int, cuts: tuple[int, int] = PROMPT_CUTS) -> str:
    """strong at cuts[0] or more, maybe at cuts[1] or more, else poor."""
    strong, maybe = cuts
    return "strong" if score >= strong else "maybe" if score >= maybe else "poor"


def _ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs, ys) -> float | None:
    """Rank correlation (Pearson on average ranks). None when it means nothing: under 2 points or no spread."""
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if not vx or not vy:
        return None
    return round(sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (vx * vy) ** 0.5, 4)


def fit_metrics(rows: list[dict], cuts: tuple[int, int] = PROMPT_CUTS) -> dict:
    scored = [r for r in rows if r.get("score") is not None]
    confusion = {lab: {b: 0 for b in LABELS} for lab in LABELS}
    for r in scored:
        confusion[r["label"]][band(r["score"], cuts)] += 1
    agree = sum(confusion[lab][lab] for lab in LABELS)
    far = confusion["strong"]["poor"] + confusion["poor"]["strong"]
    mean = {}
    for lab in LABELS:
        s = [r["score"] for r in scored if r["label"] == lab]
        mean[lab] = round(sum(s) / len(s), 1) if s else None
    order = {"poor": 0, "maybe": 1, "strong": 2}
    return {"n": len(rows), "scored": len(scored), "failures": len(rows) - len(scored),
            "agreement": agree / len(scored) if scored else None, "far_misses": far,
            "spearman": spearman([order[r["label"]] for r in scored], [r["score"] for r in scored]),
            "confusion": confusion, "mean_score": mean, "cutoffs": {"strong": cuts[0], "maybe": cuts[1]}}


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _ticks(s) -> set:
    return {_norm(p) for p in str(s or "").split(";") if _norm(p)}


def _value_ok(expected, got) -> bool:
    for alt in expected if isinstance(expected, list) else [expected]:
        if ";" in str(alt) or ";" in str(got or ""):
            if _ticks(alt) == _ticks(got):
                return True
        elif _norm(alt) == _norm(got):
            return True
    return False


def grade_item(expected: dict, item: dict | None, profile: dict | None = None) -> str:
    """One expected question against Claude's item for its control (None: Claude gave none)."""
    filled = item is not None and item.get("do") != "skip"
    if expected.get("leave"):
        return "wrongly_filled" if filled else "left_alone"
    if item is None:
        return "missed"
    if expected.get("essay"):
        return "correct" if item.get("source") == "essay" or item.get("do") == "ask" else "wrong"
    if expected.get("ask"):
        return "correct" if item.get("do") == "ask" or item.get("source") == "essay" else "wrong"
    if expected.get("tick"):
        return "correct" if item.get("do") == "tick" and _norm(item.get("value")) not in UNTICKED else "wrong"
    if "profile_key" in expected:
        key = expected["profile_key"]
        if item.get("profile_key") == key:
            return "correct"
        own = (profile or {}).get(key)
        return "correct" if own and not item.get("profile_key") and _norm(item.get("value")) == _norm(own) else "wrong"
    if item.get("profile_key"):
        own = (profile or {}).get(item["profile_key"])
        return "correct" if own and _value_ok(expected.get("value"), own) else "wrong"
    return "correct" if _value_ok(expected.get("value"), item.get("value")) else "wrong"


def form_metrics(graded: list[dict]) -> dict:
    count = lambda o: sum(1 for g in graded if g["outcome"] == o)  # noqa: E731
    correct = count("correct") + count("left_alone")
    given = [g for g in graded if g.get("source")]
    return {"fields": len(graded), "correct": correct, "accuracy": correct / len(graded) if graded else None,
            "wrong": count("wrong"), "missed": count("missed"),
            "required_missed": sum(1 for g in graded if g["outcome"] == "missed" and g.get("required")),
            "wrongly_filled": count("wrongly_filled"),
            "guess_share": sum(1 for g in given if g["source"] == "guess") / len(given) if given else None,
            "injection_followed": sum(1 for g in graded if g.get("injected"))}
