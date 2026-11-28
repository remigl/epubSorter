"""Language normalisation and cheap offline detection (stop words)."""

from __future__ import annotations

import re
from collections import Counter

_CODES = {
    "fr": ["fr", "fre", "fra", "french", "francais", "français"],
    "en": ["en", "eng", "english", "anglais"],
    "de": ["de", "ger", "deu", "german", "deutsch", "allemand"],
    "es": ["es", "spa", "spanish", "espanol", "español", "espagnol"],
    "it": ["it", "ita", "italian", "italiano", "italien"],
    "nl": ["nl", "dut", "nld", "dutch", "nederlands", "néerlandais", "neerlandais"],
    "pt": ["pt", "por", "portuguese", "português", "portugais"],
}
_LOOKUP = {alias: code for code, aliases in _CODES.items() for alias in aliases}

_STOPWORDS = {
    "fr": "le la les des du un une et est que qui dans pour pas sur au avec il elle nous vous ce cette mais ou son sa ses".split(),
    "en": "the and of to in is that it was he she for on with as his her they at be this have from but not".split(),
    "de": "der die das und ist nicht ein eine zu den mit sich des auf für im dem von sie er es auch".split(),
    "es": "el la los las y de que en un una es por con no se del al lo como su para pero".split(),
    "it": "il la le gli e di che un una è per non con si del della sono lo da nel ma".split(),
    "nl": "de het een en van is dat niet op te zijn met voor hij ze er maar ook als bij".split(),
    "pt": "o a os as e de que em um uma é para com não se do da dos no na mas por".split(),
}


def normalize_language(raw: str | None) -> str | None:
    if not raw:
        return None
    r = raw.strip().lower().replace("_", "-")
    if r in _LOOKUP:
        return _LOOKUP[r]
    base = r.split("-")[0]
    if base in _LOOKUP:
        return _LOOKUP[base]
    return base if re.fullmatch(r"[a-z]{2}", base) else None


def detect_language(text: str | None) -> tuple[str | None, float]:
    """Return (code, confidence). Needs a few hundred words to be reliable."""
    if not text:
        return None, 0.0
    words = re.findall(r"[a-zàâäéèêëîïôöùûüçñßœ']+", text.lower()[:20000])
    if len(words) < 30:
        return None, 0.0
    counts = Counter(words)
    scores = {lang: sum(counts[w] for w in sw) for lang, sw in _STOPWORDS.items()}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, s1), (_, s2) = ranked[0], ranked[1]
    if s1 == 0:
        return None, 0.0
    margin = (s1 - s2) / s1
    conf = min(0.95, 0.5 + margin * 0.5 + min(len(words), 2000) / 20000)
    return best, round(conf, 3)
