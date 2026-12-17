"""Regression for scalar fragments that previously evaded conflict validation."""
import json
import pytest
from app.conversation.evidence import INSUFFICIENT, UNRESOLVED_NUMERIC_CONFLICT, knowledge_answer

FIRST = "Quartz basin capacity is 52 crates."
SECOND = "Quartz basin capacity is 61 crates."

def build(quote,both=False,other=False):
    rows=[dict(citation="K1",name="basin.md",body=FIRST,document="doc-one",ordinal=1,url=None,heading=None,version=None,chunk_id=1)]
    if both or other:
        rows.append(dict(citation="K2",name="alternate.md",body=SECOND,document="doc-two",ordinal=1,url=None,heading=None,version=None,chunk_id=2))
    passages=[dict(citation="K1",quote=quote)]
    if both: passages.append(dict(citation="K2",quote=SECOND))
    return knowledge_answer(json.dumps(dict(status="conflict" if both else "supported",passages=passages)),
                            json.dumps(rows))

@pytest.mark.parametrize("part", ["52 crates.", "capacity is 52 crates.", "Quartz basin capacity is 52"])
def test_clipped_scalar_paragraph_is_not_verified(part):
    assert build(part,other=True)==INSUFFICIENT

def test_full_numeric_conflict_arbitrates_only_with_both_sources():
    assert build(FIRST,other=True)==UNRESOLVED_NUMERIC_CONFLICT
    assert FIRST in build(FIRST,both=True) and SECOND in build(FIRST,both=True)

def test_complete_uncontested_paragraph_still_renders():
    assert FIRST in build(FIRST)


def test_uncontested_numeric_fragment_retains_existing_behavior():
    assert "> 52 crates." in build("52 crates.")
