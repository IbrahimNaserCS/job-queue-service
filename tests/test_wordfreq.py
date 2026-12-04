import pytest

from app.wordfreq import analyze


def test_counts_and_ranking():
    result = analyze("the cat and the hat and the bat")
    assert result["total_words"] == 8
    assert result["unique_words"] == 5
    assert result["top_words"][:2] == [
        {"word": "the", "count": 3},
        {"word": "and", "count": 2},
    ]


@pytest.mark.parametrize(
    "text, expected_words",
    [
        ("Hello hello HELLO", ["hello"]),              # case-insensitive
        ("Hello, world! (world)", ["hello", "world"]),  # punctuation stripped
        ("don't 'quote' me", ["don't", "quote", "me"]), # apostrophes handled
        ("abc123 42", ["abc123", "42"]),                # digits are words
    ],
)
def test_tokenization(text, expected_words):
    words = {entry["word"] for entry in analyze(text)["top_words"]}
    assert words == set(expected_words)


def test_top_n_limits_output():
    result = analyze("a b c d e f", top_n=3)
    assert len(result["top_words"]) == 3
    assert result["unique_words"] == 6  # limit only affects top_words


def test_ties_are_deterministic():
    # Same input must give same output: retried jobs depend on this.
    assert analyze("b a b a c")["top_words"] == [
        {"word": "b", "count": 2},
        {"word": "a", "count": 2},
        {"word": "c", "count": 1},
    ]


def test_empty_text():
    assert analyze("") == {"total_words": 0, "unique_words": 0, "top_words": []}


def test_invalid_top_n():
    with pytest.raises(ValueError):
        analyze("hello", top_n=0)
