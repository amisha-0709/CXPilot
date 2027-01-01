from backend.ingestion.language_detection import UNDETERMINED, detect_languages
from backend.ingestion.text_cleaning import clean_text, letter_count, normalise_for_dedup, word_count


def test_clean_text_strips_markup_and_video_placeholders():
    raw = "Great screen.<br /><br />[[VIDEOID:abc123]] Battery &amp; fan are <b>bad</b>."
    assert clean_text(raw) == "Great screen. Battery & fan are bad ."
    assert clean_text(None) == "" and clean_text("   ") == ""


def test_counts_and_dedup_key():
    assert word_count("one two  three") == 3
    assert letter_count("ok!! 123") == 2
    assert normalise_for_dedup("Works GREAT!!  for me.") == normalise_for_dedup("works great for me")


def _languages(texts):
    return {t: r.language for t, r in zip(texts, detect_languages(texts))}


def test_short_text_without_evidence_is_undetermined_not_misclassified():
    # The all-language model labels these Latin/Somali/Slovene; we refuse to guess.
    texts = ["Perfect fit", "good", "OK", "", "123"]
    assert _languages(texts) == dict.fromkeys(texts, UNDETERMINED)


def test_short_english_complaints_count_as_english():
    texts = ["Does not fit my phone.", "Did not fit my blender", "Stopped working after a week.", "This filter leaks!",
             "It doesn\u2019t fit", "Did not fit", "Doesn't work", "Doesn't fit iPhone SE",
             "Does not fit single DIN"]
    assert _languages(texts) == dict.fromkeys(texts, "en")
    assert all(r.confidence is not None for r in detect_languages(texts))


def test_short_text_in_another_language_is_never_called_english():
    texts = ["No me funcionó", "No sirve para nada", "Muy pequeño", "Ne marche pas", "Trop petit", "Funktioniert nicht",
             "Zu klein", "Akku kaputt", "Läuft still", "Steht still", "Also gut", "Mauvais but", "Kapot of stuk", "bahut kharab hai",
             "Sound quality kharab", "Quality bekar", "Camera quality bakwas", "Battery jaldi khatam", "Very bekar", "ye phone mein fit nahi hai", "kaam nahi karta"]
    assert "en" not in _languages(texts).values(), _languages(texts)


def test_detects_english_and_spanish_sentences():
    res = detect_languages(
        [
            "The battery drains within three hours and the laptop gets very hot.",
            "La batería dura muy poco y el portátil se calienta demasiado.",
        ]
    )
    assert [r.language for r in res] == ["en", "es"]
    assert all(r.confidence and r.confidence >= 0.6 for r in res)
