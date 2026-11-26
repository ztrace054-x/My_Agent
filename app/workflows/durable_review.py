"""Restartable reviews backed by the Phase 05 ledger."""
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from app.core.config import read_json
from app.security.audit import AuditError, canonical, digest
from app.security.checkpoint import CheckpointAudit, publish
from app.security.redaction import redact_evidence
from app.security.scope_policy import (
    ScopeDecisionEngine,
    ScopePolicyLoader,
    ScopeRequest,
)

PENDING_LIMIT = 32
EVIDENCE_LIMIT = 1024
OPERATION = re.compile(r"[a-f0-9]{32}")


class ReviewDenied(RuntimeError):
    """Request failed authorization or a workflow gate."""


class DurableReview:
    def __init__(self, audit: CheckpointAudit, directory: Path, *, clock=None):
        self.audit = audit
        self.directory = directory
        self.clock = clock or (lambda: datetime.now(UTC))

    def config(self):
        config = read_json(self.directory / "access.json")
        if not isinstance(config, dict) or config.keys() != {"reviewers", "submitters"}:
            raise ValueError("Invalid authorization configuration")
        for role in ("reviewers", "submitters"):
            values = config[role]
            if not isinstance(values, list) or any(type(x) is not int or not 0 < x < 2**32 - 1 for x in values):
                raise ValueError("Invalid authorization configuration")
        reviewers, submitters = set(config["reviewers"]), set(config["submitters"])
        if reviewers & submitters or os.geteuid() in reviewers | submitters:
            raise ValueError("Invalid authorization configuration")
        return config

    def authorize(self, uid, action=None):
        config = self.config()
        roles = ("submitters", "reviewers")
        if action is not None:
            roles = ("submitters",) if action == "submit" else ("reviewers",)
        if not any(uid in config[role] for role in roles):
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
        action = request.get("action")
        fields = {
            "submit": {"action", "asset_id", "observation", "reviewer_uid"},
            "preview": {"action", "operation_id"},
            "decide": {"action", "operation_id", "binding", "accepted"},
            "draft": {"action", "operation_id"},
        }
        if action == "submit" and "request_id" in request:
            fields["submit"].add("request_id")
            if not isinstance(request["request_id"], str) or not OPERATION.fullmatch(request["request_id"]):
                raise ValueError("Invalid request ID")
        if not isinstance(action, str) or action not in fields or request.keys() != fields[action]:
            raise ValueError("Invalid request")
        self.authorize(uid, action)
        with self.audit.transaction() as connection:
            config = self.authorize(uid, action)
            head = self.audit.checked_head(connection)
            if action == "submit":
                return self.submit(connection, head, config, uid, request)
            operation = request["operation_id"]
            if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
                raise ValueError("Invalid operation")
            pending = self.event(connection, "v6:request:" + operation)
            if (not pending or pending.get("kind") != "request_v6"
                    or type(pending.get("submitter_uid")) is not int
                    or uid == pending["submitter_uid"] or uid != pending["reviewer_uid"]):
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
        if type(reviewer) is not int or reviewer == uid or reviewer not in config["reviewers"]:
            raise ReviewDenied("Unauthorized submission")
        asset = request["asset_id"]
        policy_hash = self.policy(asset)
        evidence = redact_evidence(request["observation"])
        data = canonical(evidence).encode()
        if not evidence.strip() or len(data) > 65536:
            raise ValueError("Invalid evidence length")
        now = self.clock()
        request_id = request.get("request_id")
        if request_id is not None:
            operation = digest(canonical(["submit-v1", uid, request_id]))[:32]
            existing = self.event(connection, "v6:request:" + operation)
            if existing is not None:
                if (existing.get("request_id") != request_id or existing["submitter_uid"] != uid
                        or existing["reviewer_uid"] != reviewer or existing["asset_id"] != asset
                        or existing["policy_sha256"] != policy_hash
                        or existing["evidence_sha256"] != digest(evidence)):
                    raise ReviewDenied("Conflicting retry")
                stored = read_json(self.directory / (operation + ".json"))
                if stored != evidence:
                    raise AuditError("Stored evidence mismatch")
                return {"status": "pending", "operation_id": operation}
        else:
            operation = uuid4().hex
        pending = connection.execute("""
            SELECT count(*) FROM events AS request
            WHERE request.operation LIKE 'v6:request:%'
              AND json_extract(request.payload, '$.submitter_uid') = ?
              AND json_extract(request.payload, '$.expires') > ?
              AND NOT EXISTS (
                  SELECT 1 FROM events AS decision
                  WHERE decision.operation = 'v6:decision:' || substr(request.operation, 12)
              )
        """, (uid, now.isoformat())).fetchone()[0]
        if pending >= PENDING_LIMIT:
            raise ReviewDenied("Pending quota reached")
        retained = 0
        evidence_path = self.directory / (operation + ".json")
        with os.scandir(self.directory) as entries:
            for entry in entries:
                # A keyed retry may already own one retained file. Reusing it
                # consumes no additional slot; publish still checks its content.
                if request_id is not None and entry.name == evidence_path.name:
                    continue
                if entry.name.endswith(".json") and OPERATION.fullmatch(entry.name[:-5]):
                    retained += 1
                    if retained >= EVIDENCE_LIMIT:
                        raise ReviewDenied("Evidence quota reached")
        try:
            publish(evidence_path, lambda file: file.write(data))
        except FileExistsError:
            # A stopped submission can leave evidence before its request event.
            if request_id is None or read_json(evidence_path) != evidence:
                raise AuditError("Conflicting retained evidence") from None
        self.audit.append_checked(connection, head, "v6:request:" + operation, {
            **({"request_id": request_id} if request_id is not None else {}),
            "kind": "request_v6", "operation_id": operation, "thread_id": uuid4().hex,
            "submitter_uid": uid, "reviewer_uid": reviewer, "asset_id": asset,
            "evidence_sha256": digest(evidence),
            "policy_sha256": policy_hash, "created": now.isoformat(),
            "expires": (now + timedelta(minutes=30)).isoformat(),
        })
        return {"status": "pending", "operation_id": operation}
