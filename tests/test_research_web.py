import json
import unittest
from email.message import Message
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app.conversation.providers import Control, ProviderFailure
from app.conversation.research_web import HOST, MAX_BYTES, public_address, search


class WebResearch(unittest.TestCase):
    def test_disallows_nonpublic_endpoints(self):
        for address in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "100.64.0.1",
                        "224.0.0.1", "::1", "::ffff:127.0.0.1", "fe80::1",
                        "fc00::1", "fec0::1", "2002:7f00:1::1"):
            with self.subTest(address=address):
                self.assertFalse(public_address((address, 443)))
        self.assertTrue(public_address(("8.8.8.8", 443)))

    @patch("app.conversation.providers.socket.socket")
    @patch("app.conversation.providers.resolve")
    def test_mixed_dns_answers_fail_before_connect(self, resolve, sock):
        resolve.return_value = [(2, 1, 6, "", (ip, 443))
                                for ip in ("8.8.8.8", "127.0.0.1")]
        with self.assertRaises(OSError):
            Control(5).connect((HOST, 443), 1, address_allowed=public_address)
        sock.assert_not_called()

    @patch("app.conversation.research_web.http.client.HTTPConnection.connect")
    @patch("app.conversation.research_web.http.client.HTTPSConnection")
    def test_fixed_host_only_and_bounded_source_extraction(self, transport, _connect):
        connection = transport.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "application/json"
        response.getheader.return_value = "identity"
        response.read.return_value = json.dumps({"query": {"pages": [
            {"ns": 0, "pageid": 42, "extract": "Article extract.", "url": "http://127.0.0.1/"},
            {"ns": 0, "pageid": "44&action=edit", "extract": "Invalid ID"},
        ]}}).encode()
        rows = search("word&action=edit", Control(5))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], f"https://{HOST}/?curid=42")
        self.assertEqual(rows[0]["body"], "Article extract.")
        self.assertEqual(transport.call_args.args, (HOST, 443))
        method, target = connection.request.call_args.args
        self.assertEqual((method, urlsplit(target).path), ("GET", "/w/api.php"))
        self.assertEqual(parse_qs(urlsplit(target).query)["action"], ["query"])
        self.assertEqual(parse_qs(urlsplit(target).query)["gsrsearch"], ["word&action=edit"])
        response.read.assert_called_once_with(MAX_BYTES + 1)

        response.status = 302
        response.read.reset_mock()
        self.assertEqual(search("redirect", Control(5)), [])
        response.read.assert_not_called()
        self.assertEqual(connection.request.call_count, 2)

        response.status = 200
        response.read.return_value = b" " * (MAX_BYTES + 1)
        self.assertEqual(search("oversized", Control(5)), [])

    @patch("app.conversation.research_web._query")
    def test_failure_is_soft_but_cancellation_propagates(self, query):
        query.side_effect = OSError
        control = Control(5)
        self.assertEqual(search("query", control), [])
        control.stop("cancelled")
        with self.assertRaisesRegex(ProviderFailure, "cancelled"):
            search("query", control)
