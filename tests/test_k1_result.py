import unittest

from verification.k1_result import classify_k1


def report(body="", *, count="1", skipped="0", name="test_kernel_identity"):
    return (
        f'<testsuites><testsuite tests="{count}" skipped="{skipped}" errors="0" failures="0">'
        f'<testcase classname="tests.test_durable_review" name="{name}">{body}</testcase>'
        '</testsuite></testsuites>'
    ).encode()


class K1ResultTests(unittest.TestCase):
    def test_single_success(self):
        self.assertEqual(classify_k1(0, report()), "PASS")

    def test_sandbox_skip_is_blocked_with_pytest_exit_zero(self):
        xml = report('<skipped type="pytest.skip" message="Sandbox blocks SO_PEERCRED"/>', skipped="1")
        self.assertEqual(classify_k1(0, xml), "BLOCKED")

    def test_unexpected_skip_cannot_pass(self):
        xml = report('<skipped type="pytest.skip" message="fixture missing"/>', skipped="1")
        self.assertEqual(classify_k1(0, xml), "FAIL")

    def test_fail_closed(self):
        for code, xml in [
            (1, report()), (0, b""), (0, b"<broken"), (0, report(count="2")),
            (0, report(name="other_test")), (0, report(skipped="1")),
            (0, report("<failure/>")), (0, report("<error/>")), (0, report("<skipped/>")),
        ]:
            with self.subTest(code=code, xml=xml):
                self.assertEqual(classify_k1(code, xml), "FAIL")

    def test_unknown_xml_encoding_fails_closed(self):
        xml = b'<?xml version="1.0" encoding="unknown-encoding"?>' + report()
        self.assertEqual(classify_k1(0, xml), "FAIL")
