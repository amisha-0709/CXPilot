from backend.intelligence.chunking import MAX_WORDS, chunk_review


def test_short_review_is_one_body_chunk_plus_title():
    chunks = chunk_review("Battery dies fast", "Battery dies after three hours.")
    assert [(c.kind, c.text) for c in chunks] == [
        ("title", "Battery dies fast"),
        ("body", "Battery dies after three hours."),
    ]


def test_one_word_title_is_skipped_and_empty_text_gives_no_body():
    assert chunk_review("Great", "") == []


def test_long_review_is_split_with_exact_offsets():
    text = " ".join(f"Sentence number {i} talks about one specific thing here." for i in range(20))
    chunks = chunk_review(None, text)
    assert len(chunks) > 2
    assert all(c.kind == "body" for c in chunks)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    for c in chunks:
        assert text[c.start_char : c.end_char] == c.text
        assert len(c.text.split()) <= MAX_WORDS
    # Passages cover the text in order without overlap.
    assert all(a.end_char < b.start_char for a, b in zip(chunks, chunks[1:]))


def test_dangling_fragment_joins_previous_passage():
    text = " ".join(["This sentence has exactly eight words in it."] * 6) + " Thanks!"
    chunks = chunk_review(None, text)
    assert chunks[-1].text.endswith("Thanks!")
    assert chunks[-1].text != "Thanks!"
