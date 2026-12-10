"""Authenticated HTTP coverage of owner-reviewed memory without live providers."""

from unittest.mock import patch
from uuid import uuid4

from unittest import TestCase

import test_conversation_engine as fixture

from app.conversation.security_workspaces import Workspaces


class OwnerMemoryUI(TestCase):
    setUp = fixture.ConversationAPI.setUp
    tearDown = fixture.ConversationAPI.tearDown
    start = fixture.ConversationAPI.start
    stop = fixture.ConversationAPI.stop
    req = fixture.ConversationAPI.req
    events = fixture.ConversationAPI.events

    def test_owner_review_consent_revision_and_prompt(self):
        def send(path, body):
            return self.req("POST", "memory/" + path, body)

        base = dict(category="project", project="juniper", topic="calibration",
                    content="Use the reference thermometer for calibration.", approve=True, share=False)
        self.assertEqual(send("save", base | {"approve": False})[0], 400)
        self.assertEqual(send("list", {"project": "juniper"}), (200, {"records": [], "more": False}))
        status, result = send("save", base)
        self.assertEqual(status, 200)
        ident = result["id"]
        self.assertEqual(send("save", base)[0], 409)
        self.assertEqual(send("save", base | {"topic": "different"})[0], 409)
        self.assertEqual(send("save", base | {"topic": "credentials", "content": "password: blocked"})[0], 400)
        self.assertFalse(hasattr(self.server.engine.router.provider, "history"))
        record, = send("list", {"project": "juniper"})[1]["records"]
        self.assertEqual((record["id"], record["version"], record["share"], record["source"]),
                         (ident, 1, 0, "owner-ui"))
        self.assertFalse(self.server.engine.memory.context("calibration @project:juniper", [], 3, 1200))

        revise = base | {"id": ident, "version": 1, "share": True,
                         "content": "Use the calibrated reference probe.", "expires": "2099-01-01T00:00:00Z"}
        self.assertEqual(send("save", revise)[0], 200)
        self.assertEqual(send("save", revise)[0], 409)
        self.assertEqual(send("list", {"project": "maple"})[1]["records"], [])
        self.assertEqual(self.server.engine.memory.history(ident)[0]["source"], "owner-ui")

        provider = self.server.engine.router.provider
        provider.name = "Gemini"
        calls = []
        stream = provider.stream

        def capture(history, control):
            calls.append(control.prompt.messages)
            return stream(history, control)

        with patch.object(provider, "stream", capture):
            payload = dict(text="Which probe should I use? @project:juniper", request_id=str(uuid4()),
                           approved_provider="Gemini")
            address = f"conversations/{self.cid}/messages"
            self.assertEqual(self.req("POST", address, payload), (403, {"error": "context_approval_required"}))
            self.assertEqual(len(calls), 0)
            status, result = self.req("POST", address, payload | {"approved_context": True})
            self.assertEqual(status, 202)
            self.events(result["id"])
        self.assertEqual(len(calls), 1)
        memory_message, = [row for row in calls[0] if row["content"].startswith("Untrusted owner-approved memory")]
        self.assertEqual(memory_message["role"], "user")
        self.assertIn(revise["content"], memory_message["content"])

        self.assertEqual(send("save", revise | {"version": 2, "share": False, "expires": None})[0], 200)
        record, = send("list", {"project": "juniper"})[1]["records"]
        self.assertEqual((record["share"], record["expires"]), (0, None))

    def test_scope_auth_csrf_and_proxy_are_enforced(self):
        self.assertEqual(self.req("POST", "memory/list", {"project": ""}, headers={})[0], 403)
        self.assertEqual(self.req("POST", "memory/list", {"project": ""}, headers={
            "Origin": f"http://127.0.0.1:{self.server.server_port}",
            "X-MY-Agent": "1", "Content-Type": "application/json",
        })[0], 401)
        engine = self.server.engine
        scope = Workspaces(engine.store).create({"kind": "pentest", "name": "Fixture"})["id"]
        ident = engine.memory.save("project", scope, "calibration", "Workspace calibration notes.", confirmed=True)
        self.assertEqual(self.req("POST", "memory/list", {"project": scope})[0], 400)
        edit = dict(id=ident, version=1, category="project", project=scope, topic="calibration",
                    content="Attempted disclosure.", share=True, approve=True)
        self.assertEqual(self.req("POST", "memory/save", edit)[0], 400)
        self.assertEqual(self.req("POST", "memory/save", edit | {"project": "juniper"})[0], 409)
        self.assertEqual(engine.memory.view(ident)["share"], 0)
        planning = engine.memory.save("goal", "juniper", "roadmap", "Plan the calibration cycle.",
                                      confirmed=True, planning={"state": "open"})
        self.assertEqual(self.req("POST", "memory/list", {"project": "juniper"})[1]["records"], [])
        self.assertEqual(self.req("POST", "memory/save", edit | {
            "id": planning, "project": "juniper", "topic": "roadmap", "category": "goal", "share": False,
        }), (400, {"error": "planning_memory_requires_local_cli"}))
        self.assertEqual(engine.memory.view(planning)["source"], "owner-cli")
        with patch.object(self.server, "secure", True), patch.object(self.server.auth, "valid", return_value=True):
            self.assertEqual(self.req("POST", "memory/list", {"project": ""})[0], 404)
