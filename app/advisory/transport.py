"""Deterministic fake transport. This module contains no network implementation."""

import json
from threading import Lock
from typing import Any, Literal

from app.advisory.errors import FakeTransportError

MAX_TRANSPORT_REQUEST_BYTES = 2048

_DEFAULT_RESPONSE: dict[str, Any] = {
    "schema_version": 1,
    "inferences": [
        {
            "code": "ownership_review_may_be_needed",
            "evidence_refs": ["E1"],
            "confidence": 0.62,
            "uncertainty_code": "synthetic_metadata_only",
        }
    ],
    "limitations": ["synthetic_fixture_only", "no_external_validation"],
    "remediation_codes": ["verify_inventory_owner", "confirm_responsible_team"],
}


class OfflineFakeTransport:
    """A deterministic in-process transport used only for contract acceptance.

    It records every dispatch and exact request bytes. It never opens sockets,
    imports an HTTP client, or falls back to another transport.
    """

    __slots__ = (
        "_response_override", "_failure", "dispatch_attempts", "sent_requests",
        "request_sizes", "response_sizes", "outcomes", "_lock",
    )

    def __init__(
        self,
        *,
        response_bytes: bytes | None = None,
        failure: Literal["timeout", "failure"] | None = None,
    ) -> None:
        if response_bytes is not None and type(response_bytes) is not bytes:
            raise TypeError("response_bytes_must_be_bytes")
        if failure not in (None, "timeout", "failure"):
            raise ValueError("unsupported_fake_failure")
        self._response_override = response_bytes
        self._failure = failure
        self.dispatch_attempts = 0
        self.sent_requests: list[bytes] = []
        self.request_sizes: list[int] = []
        self.response_sizes: list[int] = []
        self.outcomes: list[str] = []
        self._lock = Lock()

    def send(self, request_bytes: bytes) -> bytes:
        if type(request_bytes) is not bytes or len(request_bytes) > MAX_TRANSPORT_REQUEST_BYTES:
            raise FakeTransportError("fake_transport_request_invalid")
        with self._lock:
            self.dispatch_attempts += 1
            self.sent_requests.append(request_bytes)
            self.request_sizes.append(len(request_bytes))
            if self._failure == "timeout":
                self.outcomes.append("timeout")
                raise TimeoutError("offline_fake_timeout") from None
            if self._failure == "failure":
                self.outcomes.append("failure")
                raise OSError("offline_fake_failure") from None
            if self._response_override is not None:
                response = self._response_override
            else:
                try:
                    request = json.loads(request_bytes.decode("utf-8", errors="strict"))
                    response_document = dict(_DEFAULT_RESPONSE)
                    response_document["request_id"] = request["request_id"]
                    response = json.dumps(
                        response_document,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=True,
                        allow_nan=False,
                    ).encode("utf-8")
                except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                    self.outcomes.append("failure")
                    raise FakeTransportError("fake_transport_cannot_build_response") from None
            self.response_sizes.append(len(response))
            self.outcomes.append("response")
            return response
