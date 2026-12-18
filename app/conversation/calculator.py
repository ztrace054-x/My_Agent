"""Bounded, side-effect-free arithmetic. No variables, functions, files or eval."""
import ast
from fractions import Fraction
import operator
import re

MAX_EXPRESSION = 120
MAX_BITS = 192
TRANSLATE = str.maketrans("০১২৩৪৫৬৭৮৯×÷−", "0123456789*/-")
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
LOCAL = re.compile(r"^(?:calculate|compute|what is|হিসাব করো|হিসাব করুন)\s+(.+?)[?？।]?$", re.I)
EXPLICIT = re.compile(r"^/calc(?:\s+(.*))?$", re.I | re.S)
NATIVE = re.compile(r"^/verify-calc(?:\s+(.*))?$", re.I | re.S)
ROUNDTRIP = re.compile(r"^/verify-calc-roundtrip(?:\s+(.*))?$", re.I | re.S)
SCALAR = re.compile(r"[0-9()+*/. \t-]+")
NUMBER = re.compile(r"[0-9]{1,18}(?:\.[0-9]{1,18})?")


def normalize(text):
    # Do not fold arbitrary prose or translate source-code identifiers into arithmetic.
    text = text.strip().translate(TRANSLATE)
    text = re.sub(r"\s+(?:divided by)\s+", " / ", text, flags=re.I)
    text = re.sub(r"\s+(?:multiplied by|times)\s+", " * ", text, flags=re.I)
    text = re.sub(r"\s+plus\s+", " + ", text, flags=re.I)
    text = re.sub(r"\s+minus\s+", " - ", text, flags=re.I)
    return text


def expression(text):
    direct = EXPLICIT.fullmatch(text.strip().lstrip("\ufeff").strip())
    match = direct or LOCAL.fullmatch(text.strip())
    if match is None:
        return None
    source = normalize(match[1] or "")
    if direct or (SCALAR.fullmatch(source) and any(c in source for c in "+-*/")):
        return source
    return None


def native_expression(text):
    match = NATIVE.fullmatch(text.strip().lstrip("\ufeff").strip())
    return normalize(match[1] or "") if match else None


def roundtrip_expression(text):
    match = ROUNDTRIP.fullmatch(text.strip().lstrip("\ufeff").strip())
    return normalize(match[1] or "") if match else None


def compute(source):
    if (not 0 < len(source) <= MAX_EXPRESSION or not SCALAR.fullmatch(source)
            or any(phrase in source for phrase in ("**", "//"))):
        raise ValueError("invalid_arithmetic")
    try:
        node = ast.parse(source, mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        raise ValueError("invalid_arithmetic") from None

    def evaluate(node, remaining=20):
        if remaining <= 0:
            raise ValueError("invalid_arithmetic")
        if isinstance(node, ast.Constant):
            number = ast.get_source_segment(source, node)
            if not number or not NUMBER.fullmatch(number):
                raise ValueError("invalid_arithmetic")
            return Fraction(number)
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            value = evaluate(node.operand, remaining - 1)
            return -value if type(node.op) is ast.USub else value
        if not isinstance(node, ast.BinOp) or type(node.op) not in OPS:
            raise ValueError("invalid_arithmetic")
        a = evaluate(node.left, remaining - 1)
        b = evaluate(node.right, remaining - 1)
        value = OPS[type(node.op)](a, b)
        if max(value.numerator.bit_length(), value.denominator.bit_length()) > MAX_BITS:
            raise ValueError("invalid_arithmetic")
        return value

    try:
        value = evaluate(node)
    except ZeroDivisionError:
        raise ValueError("division_by_zero") from None
    if value.denominator == 1:
        return str(value.numerator)
    # Represent terminating results exactly, not with a floating point guess.
    for places in range(1, 25):
        scale = 10 ** places
        if scale % value.denominator == 0:
            integer = str(abs(value.numerator) * scale // value.denominator).zfill(places + 1)
            return ("-" if value.numerator < 0 else "") + integer[:-places] + "." + integer[-places:]
    return str(value)


def local_calculation(text):
    source = expression(text)
    if source is None:
        return None
    try:
        return f"Local calculation: {compute(source)}."
    except ValueError as error:
        if str(error) == "division_by_zero":
            return "Local calculator: division by zero is undefined."
        return "Local calculator: use a short arithmetic expression, such as /calc (12 + 6) / 3."
