"""Narrow coordinator for the offline synthetic advisory contract."""

import logging
import threading
from hashlib import sha256

from app.advisory.contracts import AdvisoryOutcome, TerminalStatus
from app.advisory.errors import FixtureError, RequestError, ResponseError
from app.advisory.fixtures import SyntheticFixtureRegistry
from app.advisory.serialization import project_fixture, serialize_request, validate_request_id
from app.advisory.transport import OfflineFakeTransport
from app.advisory.validation import validate_response

_LOG = logging.getLogger(__name__)


class AdvisoryCoordinator:
    """Run one bounded advisory exchange using only the exact offline fake type."""

    def __init__(self, transport: OfflineFakeTransport | None = None) -> None:
        selected = OfflineFakeTransport() if transport is None else transport
        # Exact type check prevents a subclass from replacing send() with I/O.
        if type(selected) is not OfflineFakeTransport:
            raise TypeError("offline_fake_transport_required")
        self._transport = selected
        self._registry = SyntheticFixtureRegistry()
        self._lock = threading.Lock()
        self._seen: dict[str, tuple[str, str]] = {}

    @property
    def transport(self) -> OfflineFakeTransport:
        return self._transport

    def coordinate(self, *, fixture_id: str, request_id: str) -> AdvisoryOutcome:
        try:
            request_id = validate_request_id(request_id)
        except RequestError as error:
            return self._terminal("invalid_request", str(error))
        if type(fixture_id) is not str:
            return self._terminal("invalid_fixture", "unknown_fixture")

        with self._lock:
            prior = self._seen.get(request_id)
            if prior is not None and prior[0] != fixture_id:
                return self._terminal("request_identity_conflict", "request_id_already_used")

        try:
            fixture = self._registry.load(fixture_id)
        except FixtureError as error:
            return self._terminal("invalid_fixture", str(error))

        try:
            projection = project_fixture(fixture, request_id)
            request_bytes = serialize_request(projection)
        except RequestError as error:
            category = str(error)
            if category == "secret_marker_detected":
                return self._terminal("secret_rejected", category)
            if category == "request_too_large":
                return self._terminal("request_too_large", category)
            return self._terminal("invalid_request", category)

        fingerprint = sha256(request_bytes).hexdigest()
        with self._lock:
            prior = self._seen.get(request_id)
            if prior is not None:
                prior_fixture, prior_fingerprint = prior
                status = (
                    "duplicate_request"
                    if prior_fixture == fixture.fixture_id and prior_fingerprint == fingerprint
                    else "request_identity_conflict"
                )
                return AdvisoryOutcome(
                    status=status,
                    detail_code="request_id_already_reserved",
                    request_bytes=len(request_bytes),
                    transport_attempts=self._transport.dispatch_attempts,
                )
            # Reserve before dispatch. Failed or ambiguous attempts are never replayed.
            self._seen[request_id] = (fixture.fixture_id, fingerprint)

        try:
            response_bytes = self._transport.send(request_bytes)
        except TimeoutError:
            return AdvisoryOutcome(
                status="transport_timeout",
                detail_code="offline_transport_timeout",
                request_bytes=len(request_bytes),
                transport_attempts=self._transport.dispatch_attempts,
            )
        except Exception:  # noqa: BLE001 - do not expose transport exception text.
            return AdvisoryOutcome(
                status="transport_failure",
                detail_code="offline_transport_failure",
                request_bytes=len(request_bytes),
                transport_attempts=self._transport.dispatch_attempts,
            )

        try:
            result = validate_response(response_bytes, request_id=request_id, fixture=fixture)
        except ResponseError as error:
            _LOG.warning(
                "advisory_terminal_outcome=invalid_response request_bytes=%d response_bytes=%d",
                len(request_bytes), len(response_bytes) if type(response_bytes) is bytes else 0,
            )
            return AdvisoryOutcome(
                status="invalid_response",
                detail_code=str(error),
                request_bytes=len(request_bytes),
                response_bytes=len(response_bytes) if type(response_bytes) is bytes else 0,
                transport_attempts=self._transport.dispatch_attempts,
            )

        _LOG.info(
            "advisory_terminal_outcome=completed request_bytes=%d response_bytes=%d transport_attempts=%d",
            len(request_bytes), len(response_bytes), self._transport.dispatch_attempts,
        )
        return AdvisoryOutcome(
            status="completed",
            result=result,
            request_bytes=len(request_bytes),
            response_bytes=len(response_bytes),
            transport_attempts=self._transport.dispatch_attempts,
        )

    def _terminal(self, status: TerminalStatus, detail_code: str) -> AdvisoryOutcome:
        _LOG.warning("advisory_terminal_outcome=%s", status)
        return AdvisoryOutcome(
            status=status, detail_code=detail_code,
            transport_attempts=self._transport.dispatch_attempts,
        )
