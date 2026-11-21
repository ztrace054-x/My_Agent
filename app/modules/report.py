"""Render a local plain-text defensive review draft."""
from app.core.models import Approval
from app.security.redaction import redact_evidence


def render_draft(asset_id: str, observation: str, approval: Approval) -> str:
    return (
        "Defensive review draft\n"
        f"Asset: {redact_evidence(asset_id)}\n"
        f"Reviewer (self-reported): {redact_evidence(approval['reviewer'])}\n"
        f"Approval recorded at: {redact_evidence(approval['recorded_at'])}\n\n"
        "Submitted observation (unverified):\n"
        f"{redact_evidence(observation)}\n"
    )
