"""Isolated, offline-only advisory contract for registered synthetic fixtures.

This package is deliberately separate from the LangGraph review workflow and
from the authenticated durable approval service. It has no provider/network
adapter and cannot authorize or mutate a review.
"""

from app.advisory.coordinator import AdvisoryCoordinator
from app.advisory.contracts import AdvisoryOutcome, AdvisoryResult
from app.advisory.transport import OfflineFakeTransport

__all__ = ["AdvisoryCoordinator", "AdvisoryOutcome", "AdvisoryResult", "OfflineFakeTransport"]
