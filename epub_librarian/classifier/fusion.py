"""Deterministic fusion of candidate values coming from several sources.

Each source (EPUB metadata, file name, subjects, LLM...) proposes a value with a confidence.
Agreeing sources reinforce each other (noisy-OR), disagreeing sources lower the confidence.
The decision is reproducible: same inputs -> same output, whatever the LLM "felt".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from epub_librarian.core.text import fold, similarity

MAX_CONF = 0.99
# A disagreeing weak source only lowers the decision a little: file names are often junk
# ("Tolkien - LOTR") while the EPUB metadata are right.
CONFLICT_FACTOR = {"filename": 0.2, "genre": 0.5}


@dataclass
class Candidate:
    value: Any
    confidence: float
    source: str


@dataclass
class FieldDecision:
    value: Any
    confidence: float
    source: str
    agreeing: list[str]
    conflicting: list[str]
    conflict_strength: float = 0.0


def _noisy_or(confs: list[float]) -> float:
    p = 1.0
    for c in confs:
        p *= 1.0 - max(0.0, min(c, 1.0))
    return 1.0 - p


def fuse(
    candidates: list[Candidate],
    same: Callable[[Any, Any], bool] | None = None,
    conflict_weight: float = 0.6,
) -> FieldDecision | None:
    cands = [c for c in candidates if c.value not in (None, "", []) and c.confidence > 0]
    if not cands:
        return None
    same = same or (lambda a, b: a == b)
    clusters: list[list[Candidate]] = []
    for c in sorted(cands, key=lambda c: -c.confidence):
        for cl in clusters:
            if same(cl[0].value, c.value):
                cl.append(c)
                break
        else:
            clusters.append([c])
    # A source counts once per cluster (its best candidate).
    scored = []
    for cl in clusters:
        best_per_source: dict[str, float] = {}
        for c in cl:
            best_per_source[c.source] = max(best_per_source.get(c.source, 0.0), c.confidence)
        weighted = [v * CONFLICT_FACTOR.get(src, 1.0) for src, v in best_per_source.items()]
        scored.append((_noisy_or(list(best_per_source.values())), cl, _noisy_or(weighted)))
    scored.sort(key=lambda t: -t[0])
    top_score, top, _ = scored[0]
    second = scored[1][2] if len(scored) > 1 else 0.0
    conf = top_score * (1.0 - conflict_weight * second)
    rep = top[0]  # most confident candidate of the winning cluster gives the displayed value
    return FieldDecision(
        value=rep.value,
        confidence=round(min(conf, MAX_CONF), 4),
        source=rep.source,
        agreeing=sorted({c.source for c in top}),
        conflicting=sorted({c.source for _, cl, _ in scored[1:] for c in cl}),
        conflict_strength=round(second, 4),
    )


def same_title(a: str, b: str) -> bool:
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return False
    if fa == fb or (len(fa) >= 6 and len(fb) >= 6 and (fa.startswith(fb) or fb.startswith(fa))):
        return True
    short, long_ = sorted((fa, fb), key=len)
    if (
        len(short) >= 10 and f" {short} " in f" {long_} "
    ):  # "Le Prisonnier d'Azkaban" in "Harry Potter et le Prisonnier d'Azkaban"
        return True
    return similarity(a, b) >= 0.88


def same_number(a: float, b: float) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return False


def combine_final(confidences: dict[str, float], weights: dict[str, float]) -> float:
    """Global confidence of the placement: dominated by the weakest important field."""
    items = [(confidences.get(k, 0.0), w) for k, w in weights.items() if w > 0]
    if not items:
        return 0.0
    weakest = min(c for c, _ in items)
    mean = sum(c * w for c, w in items) / sum(w for _, w in items)
    return round(0.6 * weakest + 0.4 * mean, 4)
