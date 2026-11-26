"""Stable, non-sensitive error categories for the offline advisory contract."""


class AdvisoryError(Exception):
    """Base error whose messages contain only fixed category labels."""


class FixtureError(AdvisoryError):
    """A registered fixture is missing, unknown, malformed or changed."""


class RequestError(AdvisoryError):
    """A projected request is invalid, oversized or contains a secret marker."""


class ResponseError(AdvisoryError):
    """A transport response is invalid, unsafe or unsupported."""


class FakeTransportError(AdvisoryError):
    """The deterministic offline transport failed."""
