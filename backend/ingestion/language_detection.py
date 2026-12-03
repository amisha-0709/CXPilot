"""Language identification for review text.

Choice of method (measured on a 10k-review Amazon Appliances sample, see
docs/research/research_report.md): Lingua restricted to 12 plausible languages
runs ~7.8k reviews/s and avoids the spurious labels (Latin, Somali, Zulu...)
that the all-language model assigns to very short English text. Text with too
few letters is returned as ``und`` (undetermined) instead of guessing.
"""

from __future__ import annotations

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
UNDETERMINED = "und"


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


def _to_result(text: str, values) -> LanguageResult:
    if letter_count(text) < MIN_LETTERS or not values:
        return LanguageResult(UNDETERMINED, None)
    top = values[0]
    if top.value < MIN_CONFIDENCE:
        return LanguageResult(UNDETERMINED, round(top.value, 3))
    return LanguageResult(top.language.iso_code_639_1.name.lower(), round(top.value, 3))


def detect_language(text: str) -> LanguageResult:
    return detect_languages([text])[0]


def detect_languages(texts: list[str]) -> list[LanguageResult]:
    """Batch detection (parallel inside Lingua)."""
    values = _detector().compute_language_confidence_values_in_parallel(texts)
    return [_to_result(t, v) for t, v in zip(texts, values)]
