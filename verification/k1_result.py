"""Classify one expected pytest JUnit result for the local identity gate."""

from xml.etree import ElementTree

K1_NODE = "tests/test_durable_review.py::test_kernel_identity"
K1_CLASS, K1_NAME = "tests.test_durable_review", "test_kernel_identity"


def classify_k1(returncode: int, report: bytes) -> str:
    if returncode != 0:
        return "FAIL"
    try:
        root = ElementTree.fromstring(report)
    except (ElementTree.ParseError, LookupError, ValueError):
        return "FAIL"
    if root.tag != "testsuites" or [child.tag for child in root] != ["testsuite"]:
        return "FAIL"
    suite = root[0]
    cases = list(suite.iter("testcase"))
    if len(cases) != 1 or len(list(root.iter("testcase"))) != 1:
        return "FAIL"
    case = cases[0]
    if case not in list(suite) or any(child.tag not in {"skipped", "system-out", "system-err", "properties"} for child in case):
        return "FAIL"
    if (case.get("classname"), case.get("name")) != (K1_CLASS, K1_NAME):
        return "FAIL"
    if any(suite.get(key) != value for key, value in
           (("tests", "1"), ("errors", "0"), ("failures", "0"))):
        return "FAIL"
    if any(node.tag in {"failure", "error"} for node in suite.iter()):
        return "FAIL"
    skips = list(suite.iter("skipped"))
    if skips:
        if (suite.get("skipped") == "1" and len(skips) == 1 and
                case.find("skipped") is skips[0] and
                skips[0].get("type") == "pytest.skip" and
                skips[0].get("message") == "Sandbox blocks SO_PEERCRED"):
            return "BLOCKED"
        return "FAIL"
    return "PASS" if suite.get("skipped") == "0" else "FAIL"
