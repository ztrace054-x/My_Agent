"""Restartable reviews backed by the Phase 05 ledger."""
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from app.core.config import read_json
from app.security.audit import AuditError, canonical, digest
from app.security.checkpoint import CheckpointAudit, publish
from app.security.redaction import redact_evidence
from app.security.scope_policy import ScopeDecisionEngine, ScopePolicyLoader, ScopeRequest


class ReviewDenied(RuntimeError):
    """Request failed authorization or a workflow gate."""


class DurableReview:
    def __init__(self, audit: CheckpointAudit, directory: Path, *, clock=None):
        self.audit = audit
        self.directory = directory
        self.clock = clock or (lambda: datetime.now(UTC))

    def config(self, uid):
        config = read_json(self.directory / "access.json")
        if not isinstance(config, dict) or config.keys() != {"reviewers", "submitters"}:
            raise ValueError("Invalid authorization configuration")
        for role in ("reviewers", "submitters"):
            values = config[role]
            if not isinstance(values, list) or any(type(x) is not int or x <= 0 for x in values):
                raise ValueError("Invalid authorization configuration")
        if uid not in config["reviewers"] and uid not in config["submitters"]:
            raise ReviewDenied("Unauthorized peer")
        return config

    def policy(self, asset):
        policy = ScopePolicyLoader.load(self.directory / "scope.json")
        decision = ScopeDecisionEngine(policy).decide(ScopeRequest(asset_id=asset))
        if not decision.allowed:
            raise ReviewDenied("Out of scope")
        return digest(canonical(policy.model_dump(mode="json")))

    @staticmethod
    def event(connection, key):
        row = connection.execute("SELECT payload FROM events WHERE operation=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def handle(self, uid, request):
        action = request["action"]
        fields = {
            "submit": {"action", "asset_id", "observation", "reviewer_uid"},
            "preview": {"action", "operation_id"},
            "decide": {"action", "operation_id", "binding", "accepted"},
            "draft": {"action", "operation_id"},
        }
        if action not in fields or request.keys() != fields[action]:
            raise ValueError("Invalid request")
        with self.audit.transaction() as connection:
            head = self.audit.checked_head(connection)
            config = self.config(uid)
            if action == "submit":
                return self.submit(connection, head, config, uid, request)
            operation = request["operation_id"]
            if not isinstance(operation, str) or not re.fullmatch("[a-f0-9]{32}", operation):
                raise ValueError("Invalid operation")
            pending = self.event(connection, "v6:request:" + operation)
            if (not pending or pending.get("kind") != "request_v6"
                    or uid != pending["reviewer_uid"] or uid not in config["reviewers"]):
                raise ReviewDenied("Review unavailable")
            now = self.clock()
            if not datetime.fromisoformat(pending["created"]) <= now < datetime.fromisoformat(pending["expires"]):
                raise ReviewDenied("Review expired")
            asset = pending["asset_id"]
            evidence = read_json(self.directory / (operation + ".json"))
            if digest(evidence) != pending["evidence_sha256"] or self.policy(asset) != pending["policy_sha256"]:
                raise AuditError("Review binding mismatch")
            binding = digest(canonical(pending))
            key = "v6:decision:" + operation
            decision = self.event(connection, key)
            if action == "preview" and decision is None:
                return {"status": "pending", "asset_id": asset, "observation": evidence,
                        "binding": binding, "expires": pending["expires"]}
            if action == "decide" and decision is None:
                if request["binding"] != binding or type(request["accepted"]) is not bool:
                    raise ReviewDenied("Invalid decision binding")
                self.audit.append_checked(connection, head, key, {
                    **{k: pending[k] for k in ("operation_id", "thread_id", "reviewer_uid",
                                               "asset_id", "evidence_sha256", "policy_sha256",
                                               "created", "expires")},
                    "kind": "decision_v6", "binding": binding, "accepted": request["accepted"],
                    "decided": now.isoformat(),
                })
                return {"status": "approved" if request["accepted"] else "declined"}
            if (action == "draft" and decision and decision.get("kind") == "decision_v6"
                    and decision.get("accepted") is True and decision.get("binding") == binding
                    and all(decision.get(k) == pending[k] for k in (
                        "operation_id", "thread_id", "reviewer_uid", "asset_id", "evidence_sha256",
                        "policy_sha256", "created", "expires"))
                    and datetime.fromisoformat(pending["created"]) <= datetime.fromisoformat(
                        decision["decided"]) < datetime.fromisoformat(pending["expires"])):
                return {"status": "drafted", "draft": (
                    f"Defensive review draft\nAsset: {redact_evidence(asset)}\n"
                    f"Authenticated Linux reviewer UID: {uid}\n"
                    f"Submitted observation (unverified):\n{evidence}\n")}
            raise ReviewDenied("Review transition unavailable")

    def submit(self, connection, head, config, uid, request):
        reviewer = request["reviewer_uid"]
        if uid not in config["submitters"] or type(reviewer) is not int or reviewer not in config["reviewers"]:
            raise ReviewDenied("Unauthorized submission")
        asset = request["asset_id"]
        policy_hash = self.policy(asset)
        evidence = redact_evidence(request["observation"])
        data = canonical(evidence).encode()
        if not evidence.strip() or len(data) > 65536:
            raise ValueError("Invalid evidence length")
        operation = uuid4().hex
        now = self.clock()
        publish(self.directory / (operation + ".json"), lambda file: file.write(data))
        self.audit.append_checked(connection, head, "v6:request:" + operation, {
            "kind": "request_v6", "operation_id": operation, "thread_id": uuid4().hex,
            "reviewer_uid": reviewer, "asset_id": asset, "evidence_sha256": digest(evidence),
            "policy_sha256": policy_hash, "created": now.isoformat(),
            "expires": (now + timedelta(minutes=30)).isoformat(),
        })
        return {"status": "pending", "operation_id": operation}
