"""Finds the names mentioned in a transcript, so they can be listed on the meeting page.

Whisper often misspells names, and a person-only name tagger misses unusual ones (it may
call "Capri" an organisation, or skip "Leago" entirely). So this takes every proper noun
the language model finds, which is wider on purpose: the result is a list of *possible*
names, and it can include places and product names. Spelling is not corrected.
"""

import logging
import re
from collections import Counter

log = logging.getLogger(__name__)

MAX_NAMES = 30

# Words that get tagged as proper nouns at the start of a sentence but are not names.
IGNORE = {
    "dr", "mr", "mrs", "ms", "miss", "prof", "professor", "sir", "madam",
    "hi", "hello", "hey", "okay", "ok", "yeah", "yes", "no", "so", "well", "right",
    "thanks", "thank", "please", "sorry", "good", "morning", "afternoon", "evening",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
}
# Things the tagger knows are not names, even when capitalised.
NOT_NAME_ENTITIES = {"DATE", "TIME", "CARDINAL", "ORDINAL", "MONEY", "PERCENT", "QUANTITY"}

_nlp = None


def get_nlp():
    global _nlp
    if _nlp is None:
        import spacy  # imported here: only the worker needs it

        # the parser and lemmatizer are not needed, leaving them out makes it faster
        _nlp = spacy.load("en_core_web_sm", disable=["parser", "lemmatizer"])
    return _nlp


def _clean(word: str) -> str:
    return re.sub(r"[^A-Za-z'\-]", "", word).strip("'-")


def find_names(texts: list[str]) -> list[str]:
    """Returns possible names, most-mentioned first. Never raises: if the language model is
    not available, the meeting still finishes, just without a names list."""
    try:
        nlp = get_nlp()
    except Exception as exc:  # missing package or model
        log.warning("name detection unavailable: %s", exc)
        return []

    counts: Counter = Counter()
    shown: dict[str, str] = {}  # lowercase key -> how it was written first

    def add(name: str) -> None:
        key = name.lower()
        counts[key] += 1
        shown.setdefault(key, name)

    for doc in nlp.pipe(texts, batch_size=64):
        run: list[str] = []  # consecutive proper nouns, so "Abdullah Khan" stays together
        for tok in list(doc) + [None]:
            word = _clean(tok.text) if tok is not None else ""
            ok = (
                tok is not None
                and tok.pos_ == "PROPN"
                and tok.ent_type_ not in NOT_NAME_ENTITIES
                and len(word) >= 2
                and word.lower() not in IGNORE
            )
            if ok:
                run.append(word)
            elif run:
                add(" ".join(run))
                run = []
    return [shown[k] for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))][:MAX_NAMES]
