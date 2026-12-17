"""Name normalisation and fuzzy matching for watch-list screening and duplicate detection."""

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

# Spelling variants that real watch lists and ID documents routinely disagree on.
ALT_GROUPS = {
    "mohammed": ["mohammed", "mohamed", "muhammad", "mohammad", "mohamud"],
    "yusuf": ["yusuf", "youssef", "yousef", "yusef"],
    "ibrahim": ["ibrahim", "ibrahima", "brahim", "ebrahim"],
    "abdul": ["abdul", "abdoul", "abdel", "abdal"],
    "hassan": ["hassan", "hasan", "hasaan"],
    "ousmane": ["ousmane", "osman", "othman", "uthman"],
    "fatima": ["fatima", "fatma", "fatimah"],
    "aisha": ["aisha", "aicha", "ayesha", "aysha"],
    "kadiatu": ["kadiatu", "kadiatou", "kadija", "khadija"],
    "mariam": ["mariam", "maryam", "miriam"],
    "joseph": ["joseph", "josef", "yosef"],
}
CANON = {alt: key for key, alts in ALT_GROUPS.items() for alt in alts}
TITLES = {"mr", "mrs", "ms", "dr", "hon", "chief", "sir", "madam", "alhaji", "alhaja"}


def normalize(name: str) -> list:
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    tokens = re.findall(r"[a-z]+", s)
    return [CANON.get(t, t) for t in tokens if t not in TITLES and len(t) > 1]


@lru_cache(maxsize=200_000)
def token_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def similarity(a: str, b: str, token_threshold: float = 0.80) -> float:
    """0..1 similarity that tolerates reordering, a dropped middle name,
    transliteration (via CANON) and a small typo in a token."""
    ta, tb = normalize(a), normalize(b)
    if not ta or not tb:
        return 0.0
    small, large = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    used, best = set(), []
    for t in small:
        cand = [(token_ratio(t, u), i) for i, u in enumerate(large) if i not in used]
        r, i = max(cand)
        best.append(r)
        used.add(i)
    scores = [token_ratio(" ".join(sorted(ta)), " ".join(sorted(tb)))]
    if min(best) >= token_threshold and (len(small) >= 2 or len(large) == 1):
        base = sum(best) / len(best)
        scores.append(base if len(small) == len(large) else base * 0.95)
    return max(scores)


def same_tokens(a: str, b: str) -> bool:
    return sorted(normalize(a)) == sorted(normalize(b))
