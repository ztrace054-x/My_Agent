"""Distinct deterministic arithmetic boundaries and localized entry points."""
import pytest

from app.conversation.calculator import compute
from app.conversation.routing import local_reply

GOOD = [
    ("Calculate 0.1 + 0.2", "0.3"), ("What is -24 divided by -6?", "4"),
    ("Calculate 10 - 3 - 2", "5"), ("Compute 18 / 3 / 2", "3"),
    ("Calculate 3 * -2", "-6"), ("Calculate 7 - -4", "11"),
    ("Calculate -(-6)", "6"), ("Calculate -(9 + 5) / 2", "-7"),
    ("Calculate 100 * 0.125", "12.5"), ("Compute 1 / 8", "0.125"),
    ("What is 1 divided by 40?", "0.025"), ("Compute 2/7", "2/7"),
    ("Calculate -2 / 7", "-2/7"), ("Calculate (14/21)*3", "2"),
    ("Compute 6/12 + 1/4", "0.75"), ("Calculate 5/7 - 2/7", "3/7"),
    ("Calculate 0.125 / 0.05", "2.5"), ("Calculate 0.0 * 700000", "0"),
    ("Compute (99 + 1) / (2 + 3)", "20"), ("Calculate 23 plus 5", "28"),
    ("What is 17 minus 10?", "7"), ("What is 9 times 7?", "63"),
    ("Calculate 12 multiplied by 4", "48"), ("হিসাব করো ৪৯ ÷ ৭", "7"),
    ("হিসাব করুন ১.২৫ + ০.৭৫।", "2"), ("হিসাব করো ৩ × 2 + ৪", "10"),
    ("/calc 5 + 4", "9"), ("\ufeff/calc 14 - 6", "8"), ("/CaLc 3 + 5", "8"),
    ("/calc 3.5600 - 3.5500", "0.01"), ("/calc 0 - 1/16", "-0.0625"),
    ("/calc 123456789012345678 + 2", "123456789012345680"),
    ("/calc 2 / (1 / 3)", "6"), ("/calc 0.01 / 200000000000000000", "0.00000000000000000005"),
]


@pytest.mark.parametrize(("question", "expected"), GOOD)
def test_exact_arithmetic_results_match_hand_labels(question, expected):
    # The slash entry is specified as text, never read as a path.
    assert local_reply(question.replace("\\/", "/")) == f"Local calculation: {expected}."


@pytest.mark.parametrize(("text", "expected"), [
    ("/calc", "use a short arithmetic expression"), ("/calc (2 + 4", "use a short arithmetic expression"),
    ("/calc 3 + ", "use a short arithmetic expression"), ("/calc 2 ** 8", "use a short arithmetic expression"),
    ("/calc 8 // 3", "use a short arithmetic expression"), ("/calc 9 % 4", "use a short arithmetic expression"),
    ("/calc 3e5", "use a short arithmetic expression"), ("/calc 2,3", "use a short arithmetic expression"),
    ("/calc 1 / (3 - 3)", "division by zero"), ("/calc 8 / -0", "division by zero"),
    ("/calc 1000000000000000000", "use a short arithmetic expression"),
    ("/calc " + "(" * 23 + "1" + ")" * 22, "use a short arithmetic expression"),
    ("/calc abs(1)", "use a short arithmetic expression"), ("/calc [3][0]", "use a short arithmetic expression"),
    ("/calc 0007", "use a short arithmetic expression"), ("/calc 3\n+ 4", "use a short arithmetic expression"),
    ("/calc " + "123456789012345678*" * 5 + "123456789012345678", "use a short arithmetic expression"),
])
def test_bad_explicit_calculator_never_falls_through_to_model(text, expected):
    assert expected in local_reply(text)


@pytest.mark.parametrize("text", [
    "What is the formula for a triangle area?", "Calculate the size of this matrix from a file.",
    "Calculate 3+5 and explain the proof of Euler’s theorem.", "Calculate 2 metres plus 3 metres",
    "Write source code to calculate 5 + 2.", "Please review this sentence: calculate 12 - 3.",
    "Container logs: calculate? 3/4", "Compute 4 then summarize the document.",
    "হিসাব করো এই ইনভয়েস দেখে", "What is 3 minus an unknown number?",
])
def test_general_or_compound_intent_is_not_laundered_as_local_calculation(text):
    assert local_reply(text) is None


def test_depth_and_byte_limits_stay_bounded():
    with pytest.raises(ValueError, match="invalid_arithmetic"):
        compute("+" * 25 + "1")
    with pytest.raises(ValueError, match="invalid_arithmetic"):
        compute("1+" * 61 + "1")
