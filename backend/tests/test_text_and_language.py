from backend.ingestion.language_detection import UNDETERMINED, detect_language, detect_languages
from backend.ingestion.text_cleaning import clean_text, letter_count, normalise_for_dedup, word_count


def test_clean_text_strips_markup_and_video_placeholders():
    raw = "Great screen.<br /><br />[[VIDEOID:abc123]] Battery &amp; fan are <b>bad</b>."
    assert clean_text(raw) == "Great screen. Battery & fan are bad ."
    assert clean_text(None) == "" and clean_text("   ") == ""


def test_counts_and_dedup_key():
    assert word_count("one two  three") == 3
    assert letter_count("ok!! 123") == 2
    assert normalise_for_dedup("Works GREAT!!  for me.") == normalise_for_dedup("works great for me")


def test_short_english_is_undetermined_not_misclassified():
    # The all-language model labels these Latin/Somali/Slovene; we refuse to guess.
    for text in ["Perfect fit", "good", "Love it", "OK"]:
        assert detect_language(text).language == UNDETERMINED


def test_detects_english_and_spanish_sentences():
    res = detect_languages(
        [
            "The battery drains within three hours and the laptop gets very hot.",
            "La batería dura muy poco y el portátil se calienta demasiado.",
        ]
    )
    assert [r.language for r in res] == ["en", "es"]
    assert all(r.confidence and r.confidence >= 0.6 for r in res)
