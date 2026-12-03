"""Unicode word boundaries for local retrieval and history ranking."""
from unicodedata import category


def _word_mark(char):
    return category(char) in {"Mn", "Mc"}


def word_tokens(text, *, keep_underscore=False):
    """Match alphanumeric tokens, keeping Mn/Mc marks attached to a base."""
    start = None
    for index, char in enumerate(text):
        if char.isalnum() or (keep_underscore and char == "_"):
            if start is None:
                start = index
        elif start is not None and not _word_mark(char):
            yield text[start:index]
            start = None
    if start is not None:
        yield text[start:]



def contains_phrase(text, phrase):
    """Match a literal phrase without accepting a cut at a combining mark."""
    def boundary(index):
        if not 0 <= index < len(text):
            return True
        char = text[index]
        return not (char.isalnum() or char == "_" or _word_mark(char))

    if not phrase:
        return False
    start = text.find(phrase)
    while start >= 0:
        if boundary(start - 1) and boundary(start + len(phrase)):
            return True
        start = text.find(phrase, start + 1)
    return False
