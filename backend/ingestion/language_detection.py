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
# Hindi is often written in English letters, mixed with English words ("Hinglish"). CLEAR: one of these is enough to call
# a text Hindi. Common words of mixed Hindi-English text, in the spellings people type, that (almost) never occur in
# 85,000 English reviews or in Spanish, French and German ones, plus usual complaint words. Names and places are left out.
CLEAR_HINDI_WORDS = frozenset(
    """
    aage aaj aana aane aap aapka aapke aapki aapko aapne aata aate aati aaya aaye aayi abhi accha acche acchi achcha
    achchha achchi achha achhe achhi achi agar agr aisa aisi alag apke apki apko apna apne apni asli aur awaaz awaz
    baad baaki baar baare baat badi bahar bahot bahut bakwaas bakwas banaya banaye barbaad barbad bekaar bekar bhai
    bhej bheja bhejo bhi bhohot bhot bht bhut bilkul bohat bohot bura buri chahie chahiye chaiye chal chala chalo
    chalta chalte chalti chalu cheez chiz chuka dekh dekha dekhi dekhna dekhne dekho dekhte dena dene deta dete deti
    dikha dikhta dikkat diya diye dobara ekdum faltu galat ganda gandi garam gaya gaye gayee gayi ghante ghar ghatiya
    ghr gya gye gyi haath hain hamara hamare hamesha hath hmare hmesha hoga hogaya hogayi hoge hogi hogya hona hone
    hoon hota hote hoti hua huva huwa isiliye iska iske iski isko isliye isme isne isse itna itne itni jaana jaata
    jaati jagah jaisa jaise jaldi jata jate jati jayega jyaada jyada kaafi kaam kabhi kafi kaha kahan kaisa kaise
    karega karke karna karne karni karta karti karwa kbhi kehte kharaab kharab khareed kharid kharida kharidna khatam
    khrab khud kisi kitna kitne kiya krke krna krne krta krte krti kuch kuchh kya kyon kyonki kyu kyun kyunki laga
    lagi lagta lagte lagti lekin lgta liya liye mahina mahine matlab mehenga mehnga mila milega mili milta milti mje
    muje mujhe mujhko mujhse naa naahi nahi nahin nakli naya nehi nhi nikal nikla paani paas pahle paisa paise pakka
    pani pehle pehli phir poora poori raha rahe rahi rakha rehta rha rhi saare saari saath sabhi sabse sahi sakta
    sakte sakti samajh samay sasta sath shayad shuru sirf skta skte tabhi tarah tera teri theek thik thoda thodi toot
    tujhe tuti uska uske uski usko usme usne usse wahi waise wala wali wapas wapis warna yaar yaha yahan yahi yeh
    zaroor zyada
    """.split()
)
# These are Hindi too, but also words or names in other languages ("hai" is Italian, "mein" German, "ne" French), in
# English reviews ("iPhone SE", "double DIN") or in product names. One alone proves nothing.
SHARED_HINDI_WORDS = frozenset(
    """
    acha aise aj baje bada bana din dino dono ek gai haan hai han hein hu hui hun ise iss jab jo ka kab kal kam kar karo karte ke
    ki kare koi rhe ko kr kro lena mai maine mei mein mera mere meri nai ne pasand pata pe pura puri saal sab tak tha thi
    toh tum tuta unka vapas wale wo woh voh yaad yah ye h
    """.split()
)
# One of these in a short text: do not guess English. Without the ones that turn up in short English texts ("single DIN", "107 H").
_NOT_ENGLISH = (CLEAR_HINDI_WORDS | SHARED_HINDI_WORDS) - {"h", "aj", "pe", "din", "dino", "kr", "lena"}
_CHAT_HAI = re.compile(r"(?<![\d\W]\s)(?<!\d)\bh\b")  # "acchi h" is "acchi hai"; "107 H" and "2 h" are not
_DEVANAGARI = re.compile(r"[\u0904-\u0939\u0958-\u0961]")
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


def _words(text: str) -> set[str]:
    return {w.replace("'", "") for w in _WORD.findall(text.lower().replace("\u2019", "'"))}


def is_hindi(text: str, language: str) -> bool:
    """Hindi in its own letters, or in English letters with or without English words between.

    ``language`` is what ``detect_languages`` said. Lingua knows Hindi only in its own letters, so it calls the rest
    unclear, English or something else. Numbers: docs/topics_and_alerts.md."""
    if len(_DEVANAGARI.findall(text)) >= 3:
        return True
    words = _words(text)
    if words & CLEAR_HINDI_WORDS:
        return True
    if not _CHAT_HAI.search(text):
        words.discard("h")
    return language in (UNDETERMINED, "en") and ("hai" in words or len(words & SHARED_HINDI_WORDS) >= 2)


def _is_short_english(text: str, values) -> bool:
    """Evidence for English in a text that Lingua alone is not sure about."""
    words = _words(text)
    if words & _NOT_ENGLISH:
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
