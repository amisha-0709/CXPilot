"""Language identification for review text.

Choice of method (measured on a 10k-review Amazon Appliances sample, see
docs/research/research_report.md): Lingua restricted to 12 plausible languages
runs ~7.8k reviews/s and avoids the spurious labels (Latin, Somali, Zulu...)
that the all-language model assigns to very short English text.

Lingua is unsure about short text: it gives "Did not fit my kurig" only 28% for
English, and a fixed 60% threshold lost one in six short complaints. So a short
text also counts as English when it has words only English uses, or when English
is far ahead of the second guess. Anything else unclear is ``und`` (undetermined).
Numbers and how they were measured: docs/data_sources.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from lingua import Language, LanguageDetectorBuilder

from backend.ingestion.text_cleaning import letter_count

CANDIDATE_LANGUAGES = (
    Language.ENGLISH,
    Language.SPANISH,
    Language.FRENCH,
    Language.GERMAN,
    Language.ITALIAN,
    Language.PORTUGUESE,
    Language.DUTCH,
    Language.HINDI,
    Language.JAPANESE,
    Language.CHINESE,
    Language.ARABIC,
    Language.RUSSIAN,
)

MIN_LETTERS = 12
MIN_CONFIDENCE = 0.6
CLEAR_LEAD = 2  # English counts when it is this many times as likely as the second guess
UNDETERMINED = "und"

# Everyday words that the other candidate languages do not use. Words that they share with English are left out
# on purpose, because they prove nothing: "me", "no", "was", "in", "also" and "still" (German), "but" (French), "of" (Dutch).
ENGLISH_WORDS = frozenset(
    """
    not doesnt dont didnt isnt wasnt wont cant cannot couldnt wouldnt arent werent havent hasnt does did its ive
    youre theyre thats it my mine your our they their them this that these those and because if when while than
    then with from out off into before without about down were be being have would could should very too just
    only really any some every each other another more much many never again what which who how why where there
    here
    """.split()
)
# Hindi is often written in English letters, mixed with English words. One of these means: do not guess English.
# Picked from common words in mixed Hindi-English text that (almost) never occur in 57,000 English reviews, plus usual
# complaint words ("kharab", "bekar"). Hindi words that are English ("main", "hum", "par", "are")
# or stand in product names ("iPhone SE", "double DIN", the brands Mila and Pura) are left out.
HINDI_WORDS = frozenset(
    """
    hai hain hein hoon hun hu tha thi kya nahi nahin nhi mujhe muje mera meri mere ka ki ke ko ne aur ye yeh wo
    woh voh bhi bahut bohot kar karna karo kuch aap ek toh liye wala wali raha rahi gaya gayi accha acha acchi
    haan han koi sab apna apne jo kab kaise kyun kyu abhi phir iska uska isme mein kare kiya karne mai baare aaj
    tak lagta laga lekin yaad yah kal tum jab karta karti karte mei dekha kitna agar hoga hone chahiye tarah ise
    paas saath sath rahe diya uske kaafi kafi pata hota thoda sakta sakte pehle pahle baad kaam kabhi hua hui
    huva jyada zyada itna milta baar bilkul achha achchha achi naya kam sirf bana liya gaye mahine saal hamesha
    kyunki kyonki bada bahar bura buri sahi thik theek bhai bohat chal chala chalta chalti karke iske isse usse
    unka sabse kharab kharaab khrab bekar bekaar bakwas jaldi khatam paisa paise gya gyi ghatiya kharid kharida
    kharidna toot tuta tuti dikkat ekdum wapas vapas barbad faltu ganda gandi mehnga mehenga sasta nakli poora
    pasand matlab samay
    """.split()
)
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*")


@dataclass(frozen=True)
class LanguageResult:
    language: str
    confidence: float | None


@lru_cache(maxsize=1)
def _detector():
    return (
        LanguageDetectorBuilder.from_languages(*CANDIDATE_LANGUAGES)
        .with_preloaded_language_models()
        .build()
    )


def _is_short_english(text: str, values) -> bool:
    """Evidence for English in a text that Lingua alone is not sure about."""
    words = {w.replace("'", "") for w in _WORD.findall(text.lower().replace("\u2019", "'"))}
    if words & HINDI_WORDS:
        return False
    evidence = len(words & ENGLISH_WORDS)
    if letter_count(text) < MIN_LETTERS:
        return evidence >= 1
    english_first = values[0].language == Language.ENGLISH
    clear_lead = len(values) < 2 or values[0].value >= CLEAR_LEAD * values[1].value
    return evidence >= 2 or (english_first and (evidence >= 1 or clear_lead))


def _to_result(text: str, values) -> LanguageResult:
    if not values or not letter_count(text):
        return LanguageResult(UNDETERMINED, None)
    top = values[0]
    enough_letters = letter_count(text) >= MIN_LETTERS
    if enough_letters and top.value >= MIN_CONFIDENCE:
        return LanguageResult(top.language.iso_code_639_1.name.lower(), round(top.value, 3))
    if _is_short_english(text, values):
        english = next((v.value for v in values if v.language == Language.ENGLISH), 0.0)
        return LanguageResult("en", round(english, 3))
    return LanguageResult(UNDETERMINED, round(top.value, 3) if enough_letters else None)


def detect_language(text: str) -> LanguageResult:
    return detect_languages([text])[0]


def detect_languages(texts: list[str]) -> list[LanguageResult]:
    """Batch detection (parallel inside Lingua)."""
    values = _detector().compute_language_confidence_values_in_parallel(texts)
    return [_to_result(t, v) for t, v in zip(texts, values)]
