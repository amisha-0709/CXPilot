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
# a text Hindi, if Lingua does not take it for another language. Common words of mixed Hindi-English text, in the
# spellings people type, plus usual complaint words. How they were chosen and measured: docs/topics_and_alerts.md.
CLEAR_HINDI_WORDS = frozenset(
    """
    aage aaj aana aane aapka aapke aapki aapko aapne aata aate aati aaya aaye aayi abhi accha acche acchi achcha
    achchha achchi achha achhe achhi achi agr aisa aisi alag apke apki apko apna apne apni aur awaaz awaz baad baaki
    baar baare badi bahot bahut bakwaas bakwas banaya banaye barbaad barbad bekaar bekar bhai bhej bheja bhejo bhi
    bhohot bhot bht bhut bilkul bohat bohot chahie chahiye chaiye chal chala chalo chalta chalte chalti chalu chiz
    chuka dekh dekha dekhi dekhna dekhne dekho dekhte deta dete deti dikha dikhta dobara ekdum faltu galat gandi gayee
    gayi ghante ghar ghatiya ghr gya gye gyi haath hamara hamare hamesha hmare hmesha hoga hogaya hogayi hogi hogya
    hona hote hoti huva huwa isiliye iska iske iski isko isliye isne isse itna itne itni jaana jaata jaati jagah jaisa
    jaise jaldi jata jate jayega jyaada jyada kaafi kaam kabhi kafi kaha kahan kaisa kaise karega karke karni karti
    karwa kbhi kehte kharaab kharab khareed kharid kharida kharidna khatam khrab khud kisi kitna kitne kiya krke krna
    krne krta krte krti kuch kuchh kya kyon kyonki kyu kyun kyunki lagta lagte lagti lekin lgta liya liye mahina
    mahine matlab mehenga mehnga milega milta milti mje muje mujhe mujhko mujhse naahi nahi nahin nakli nehi nhi nikal
    nikla paani paas pahle paisa paise pakka pehle pehli phir poora poori raha rahe rahi rakha rehta rha rhi saare
    saari saath sabhi sabse sakte samajh samay shayad shuru sirf skta skte tabhi tarah theek thik thoda thodi tujhe
    uska uske uski usko usme usne usse wahi waise wapas wapis yaar yaha yahan yahi zaroor zyada
    """.split()
)
# These are Hindi too, but also words of another language ("hai" and "mila" are Italian, "mein" German, "ne" French), of
# English reviews ("iPhone SE", "garam masala", "toot") or names of brands ("Mila", "Tera"). One alone proves nothing.
SHARED_HINDI_WORDS = frozenset(
    """
    aap acha agar aise aj asli baat bada bahar baje bana bura buri cheez dena dene dikkat din dino diya diye dono ek
    gai ganda garam gaya gaye h haan hai hain han hath hein hoge hone hoon hota hu hua hui hun ise isme iss jab jati
    jo ka kab kal kam kar kare karna karne karo karta karte ke ki ko koi kr kro laga lagi lena mai maine mei mein mera
    mere meri mila mili naa nai naya ne pani pasand pata pe pura puri rhe saal sab sahi sakta sakti sasta sath tak
    tera teri tha thi toh toot tum tuta tuti unka vapas voh wala wale wali warna wo woh yaad yah ye yeh
    """.split()
)
# One of these in a short text: do not guess English. Without the shared ones that turn up in short English texts.
_NOT_ENGLISH = (CLEAR_HINDI_WORDS | SHARED_HINDI_WORDS) - frozenset(
    """
    aise aj asli baat baje cheez dena dene din dino diye dono gai garam h hath hoge iss jati kr kro lagi lena maine
    mila mili naa nai pani pe pura puri rhe sakti tera teri wale warna
    """.split()
)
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
    if not _CHAT_HAI.search(text):
        words.discard("h")
    clear, shared = len(words & CLEAR_HINDI_WORDS), len(words & SHARED_HINDI_WORDS)
    if language == UNDETERMINED:
        return clear >= 1 or shared >= 2 or "hai" in words
    if language == "en":
        return clear >= 1 or shared >= 2
    return clear >= 2  # Lingua is sure of another language, so it takes more to believe Hindi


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
