"""Word frequency analysis: the computational workload our workers run.

Kept as a pure function (no DB, no queue, no I/O) so it is trivial to test
and could be swapped for any other workload without touching the plumbing.
"""

import re
from collections import Counter

# Lowercase letters/digits, optionally joined by internal apostrophes,
# so "don't" stays one word but quotes around 'word' are dropped.
WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")


def analyze(text: str, top_n: int = 10) -> dict:
    """Return word counts for `text` and its `top_n` most common words.

    Ties keep first-seen order (Counter.most_common is stable), which makes
    the output deterministic -- important because a retried job must produce
    the same result as the original attempt.
    """
    if top_n < 1:
        raise ValueError("top_n must be >= 1")

    words = WORD_RE.findall(text.lower())
    counts = Counter(words)
    return {
        "total_words": len(words),
        "unique_words": len(counts),
        "top_words": [{"word": w, "count": c} for w, c in counts.most_common(top_n)],
    }
