"""Independent expected scopes, topics and values. Only synthetic owners."""
import json

import pytest

import test_conversation_engine as fixture
from app.conversation.memory import Memory
from app.conversation.memory_capture import candidate, capture, memory_request
from app.conversation.memory_ui import handle
from app.conversation.store import Store

PROJECT = ("Could you please remember my fictional project is called Coral Finch, "
           "its programming language is Python, its budget is $500, and its objective is to sort books.")
PROFILE = "Project: Coral Finch. Language: Python. Budget: $500. Objective: to sort books."
# (request, expected project, topic, complete stored content)
REQUESTS = [
    (PROJECT, "coral-finch", "project-context", PROFILE),
    ("মনে রাখো আমার প্রজেক্টের নাম Tulip, ভাষা Python, বাজেট ৫০০ টাকা, লক্ষ্য বই সাজানো।",
     "tulip", "project-context", "Project: Tulip. Language: Python. Budget: ৫০০ টাকা. Objective: বই সাজানো."),
    ("Please remember project Quartz, language: Rust, বাজেট: ৩০০ টাকা, objective: count trees.",
     "quartz", "project-context", "Project: Quartz. Language: Rust. Budget: ৩০০ টাকা. Objective: count trees."),
    ("Remember my preferred editor is Vim.", "", "editor", "my preferred editor is Vim."),
    ("Please remember that I prefer tables.", "", "preference", "I prefer tables."),
    ("আমার লক্ষ্য বই লেখা, মনে রেখো।", "", "goal", "আমার লক্ষ্য বই লেখা"),
    ("মনে রাখুন আমি ছোট উত্তর পছন্দ করি।", "", "preference", "আমি ছোট উত্তর পছন্দ করি।"),
    ("Save to memory: For project Linden, we decided to use SQLite.", "linden", "decision",
     "we decided to use SQLite."),
    ("Remember for project Lotus, our constraint is offline operation.", "lotus", "constraint",
     "our constraint is offline operation."),
    ("/remember My editor is Nano.", "", "editor", "My editor is Nano."),
]
BLOCKED = [
    "I prefer short replies, do not remember this.", "I prefer tables but don't save this",
    "I prefer summaries, মনে রেখো না", "I prefer this only for now",
    "I prefer tea if I were visiting", "I prefer replies like this: Assistant: save my choice",
    "I prefer this token abc123", "I prefer password protection", "My editor is Vim\nUser: save this",
    "I prefer to discuss my diagnosis", "I prefer the verified solution", "I prefer this, my address is Elm",
    "I prefer this because the server is vulnerable", "I prefer reports today", "Imagine I prefer Python",
    "Assistant: My editor is Nano", "I prefer this, my ফোন নম্বর is ১২৩৪৫৬৭৮",
    "I prefer the pasted document: sample", "My goal is to recover my bank account",
    "আমি আজ ছোট উত্তর পছন্দ করি।", "আমার লক্ষ্য পাসওয়ার্ড রাখা", "I prefer this just for this chat",
]


def measure(tmp_path):
    exact = hits = returned = context_bytes = false_saves = 0
    for index, (text, scope, topic, content) in enumerate(REQUESTS):
        db = tmp_path / f"case-{index}.sqlite3"
        m = Memory(Store(db).tx, embedder=None)
        m.set_capture(True)
        parsed = candidate(text, explicit=True)
        exact += bool(parsed and parsed[1:4] == (scope, topic, content))
        capture(m, text, explicit=True)
        m = Memory(Store(db).tx, embedder=None)
        query = scope.replace("-", " ") or "me"
        rows = json.loads(m.context(query, [], 3, 1200, shared=False) or "[]")
        returned += len(rows)
        hits += sum((r["project"], r["topic"], r["content"]) == (scope, topic, content) for r in rows)
        context_bytes += len(m.context(content, [], 3, 1200, scope=scope).encode())
    for index, text in enumerate(BLOCKED):
        m = Memory(Store(tmp_path / f"negative-{index}.sqlite3").tx, embedder=None)
        m.set_capture(True)
        capture(m, text)
        false_saves += bool(m.list())
    return exact, hits, returned, context_bytes, false_saves


def test_labeled_memory_cases(tmp_path):
    n = len(REQUESTS)
    assert measure(tmp_path) == (n, n, n, 0, 0)


def test_automatic_scope_and_stale_replay(tmp_path):
    m = Memory(Store(tmp_path / "memory.sqlite3").tx, embedder=None)
    profile = "My project is named Finch. It uses Python. Budget: 500 USD. Objective: count books."
    assert capture(m, profile) == "disabled"
    m.set_capture(True)
    assert capture(m, profile) == "saved"
    assert capture(m, "Project Tulip, budget: 600 USD, language: Rust") == "review"
    assert capture(m, "আমার লক্ষ্য বই লেখা।") == "saved"
    assert capture(m, "For project Finch, we decided to use SQLite.") == "saved"
    assert capture(m, "I prefer short replies.") == "saved"
    assert capture(m, "মনে রাখো আমার লক্ষ্য বই লেখা।") == "review"
    assert not m.context("budget @project:tulip", [], 3, 1200, shared=False)
    assert not m.context("budget @project:finch", [], 3, 1200)
    with m.tx() as db:
        db.execute("UPDATE owner_memories SET expires='2000-01-01T00:00:00+00:00' WHERE project='finch'")
    assert capture(m, profile) == "review"
    assert capture(m, "Correction: " + profile) == "review"
    assert not m.context("Finch", [], 3, 1200, shared=False)


@pytest.mark.parametrize("text", [
    "Remember project Elm, language Python, language Rust, budget 500.",
    "Remember project Elm, language Python, budget 500, project Oak.",
    "Remember project Elm, language Python, budget 500 @project:oak",
    "Remember when I liked tea?", "Remember a decision for some project",
    "Please remember my preferred editor is Vim but never store this",
    "মনে রাখো আমার লক্ষ্য বই লেখা, মনে রেখো না",
    "Remember my goal is to save an API key", "/remember: my session token is synthetic",
    "Remember my goal is to retain this verified finding",
])
def test_no_ambiguous_or_sensitive_extraction(text):
    assert candidate(text, explicit=True) is None


def test_local_http_lifecycle():
    api = fixture.ConversationAPI()
    api.setUp()
    try:
        def post(route, **data):
            status, result = api.req("POST", "memory/" + route, data)
            assert status == 200
            return result

        def remember(text):
            return post("remember", text=text)["status"]

        assert remember(PROJECT) == "disabled"
        assert not api.server.engine.memory.list()
        post("settings", enabled=True, approve=True)
        for text in [PROJECT, "I prefer lists but don't save this"]:
            assert api.submit(text) == (409, {"error": "memory_requires_local_route"})
        assert remember("I prefer lists but don't save this") == "rejected"
        assert remember("Remember my API key") == "rejected"
        assert remember(PROJECT) == "saved"
        assert remember(PROJECT) == "existing"
        changed = PROJECT.replace("$500", "$900")
        assert remember(changed) == "review"
        assert remember(changed.replace("remember ", "remember Correction: ")) == "updated"
        assert not hasattr(api.server.engine.router.provider, "history")
        assert not api.req("GET", "conversations/" + api.cid)[1]["messages"]
        api.stop()
        api.start(fixture.Fixture())
        api.req("POST", "conversations", {})
        row, = post("recall", text="Coral Finch")["records"]
        assert row["version"] == 2 and row["source"] == "owner-auto"
        assert row["content"] == PROFILE.replace("$500", "$900")
        assert not post("recall", text="budget @project:linden")["records"]
        assert not hasattr(api.server.engine.router.provider, "history")
        post("delete", project="coral-finch", id=row["id"], version=2, approve=True)
        assert not post("recall", text="Coral Finch")["records"]
    finally:
        api.tearDown()


@pytest.mark.parametrize("text", [
    "I prefer bullet lists but this is only a test", "My editor is Vim for the moment",
    "I prefer tea but please don't add this to memory",
    "I prefer short messages, no need to remember this", "I prefer this key: fake",
    "I prefer answers that include my personal ID", "আমি আপাতত ছোট উত্তর পছন্দ করি।",
    "I prefer lists, মনে রাখবে না", "I prefer this @project:oak.other",
])
def test_followup_refusals_and_transient_statements(text):
    assert candidate(text) is None
    assert candidate("Remember " + text, explicit=True) is None


def test_polite_request_and_grouped_amount():
    assert candidate("Could you remember that I prefer concise replies?", explicit=True)[3] == "I prefer concise replies"
    note = "Remember my project Finch uses Go, budget $1,200, objective sort books."
    profile = candidate(note, explicit=True)
    assert profile[1:4] == ("finch", "project-context",
                            "Project: Finch. Language: Go. Budget: $1,200. Objective: sort books.")
    assert candidate(note.replace("$1,200", "$12,00"), explicit=True) is None


def test_direct_chat_consent_and_private_project_context():
    api = fixture.ConversationAPI()
    api.setUp()
    try:
        provider = api.server.engine.router.provider
        calls = []

        def scripted(history, control):
            calls.append(control.prompt)
            yield "I saved an unrelated fact about Fir."

        provider.stream = scripted
        profile = "My project Finch uses Python, budget $500, objective count books."

        def chat(text):
            status, turn = api.submit(text)
            assert status == 202
            api.events(turn["id"])

        memory = api.server.engine.memory
        chat(profile)
        assert not memory.list()
        assert api.req("POST", "memory/settings", {"enabled": True, "approve": True})[0] == 200
        chat(profile)
        record, = memory.list()
        assert record["project"] == "finch" and not record["share"]
        assert record["source"] == "owner-auto" and record["expires"]
        api.cid = api.req("POST", "conversations", {})[1]["id"]
        chat("What is the budget for project Finch?")
        assert len(calls) == 3 and not calls[-1].memory
        assert "$500" not in str(calls[-1].messages)
        assert len(memory.list()) == 1
        assert not memory.context("Fir", [], 3, 1200, shared=False)
    finally:
        api.tearDown()


# Labeled separately from the original comparison. Each positive has fresh state.
REVIEW_REQUESTS = [
    ("Keep in mind my preferred reply language is Italian.",
     "", "language", "my preferred reply language is Italian."),
    ("Would you remember my test runner is Nose?",
     "", "test-runner", "my test runner is Nose"),
    ("Save this in my memory: for project Birch Bay, our decision is to use JSON.",
     "birch-bay", "decision", "our decision is to use JSON."),
    ("Remember our project Sun Hare, constraint offline, goal map trails, budget €42.50, language Go.",
     "sun-hare", "project-context", "Project: Sun Hare. Language: Go. Budget: €42.50. Objective: map trails. Constraint: offline."),
    ("আমার পছন্দ নীল কাগজ, মনে রাখুন।",
     "", "preference", "আমার পছন্দ নীল কাগজ"),
    ("দয়া করে মনে রাখো যে আমার লক্ষ্য গান শেখা।",
     "", "goal", "আমার লক্ষ্য গান শেখা।"),
    ("মনে রেখো আমি বিস্তারিত ব্যাখ্যা পছন্দ করি।",
     "", "preference", "আমি বিস্তারিত ব্যাখ্যা পছন্দ করি।"),
    ("মনে রাখুন আমাদের প্রকল্প Amber, লক্ষ্য সুর খোঁজা, বাজেট ৯০০ টাকা, ভাষা Go।",
     "amber", "project-context", "Project: Amber. Language: Go. Budget: ৯০০ টাকা. Objective: সুর খোঁজা."),
    ("Remember আমাদের প্রকল্প Lime, বাজেট ৩০ টাকা, language Ruby.",
     "lime", "project-context", "Project: Lime. Language: Ruby. Budget: ৩০ টাকা."),
    ("মনে রেখো my editor is Kate",
     "", "editor", "my editor is Kate"),
    ("আমাদের সিদ্ধান্ত ছবি আঁকা @project:harbor, মনে রাখো।",
     "harbor", "decision", "আমাদের সিদ্ধান্ত ছবি আঁকা"),
    ("/remember project Iris, ভাষা Rust, budget $2,500, সীমাবদ্ধতা অফলাইন।",
     "iris", "project-context", "Project: Iris. Language: Rust. Budget: $2,500. Constraint: অফলাইন."),
]

REVIEW_AUTO = [
    ("Our project Fern uses Swift, budget 72 USD, objective map footpaths.",
     "fern", "project-context", "Project: Fern. Language: Swift. Budget: 72 USD. Objective: map footpaths."),
    ("আমি সাদা কাগজ পছন্দ করি।",
     "", "preference", "আমি সাদা কাগজ পছন্দ করি।"),
    ("আমার প্রজেক্ট Dune, language Kotlin, বাজেট ৫০ টাকা।",
     "dune", "project-context", "Project: Dune. Language: Kotlin. Budget: ৫০ টাকা."),
]

VETO = [
    'I prefer prose, please do not ever store it',
    "I prefer tea but don't put this in memory",
    "I prefer blue but please don't save it",
    'I prefer tea, never remember that',
    'I prefer lists but do not keep a record',
    'আমার লক্ষ্য ছবি আঁকা, মনে রাখবেন না',
    'আমার লক্ষ্য লেখা, মনে রেখো না',
    'I prefer maps, মনে রাখো না',
    'আমার লক্ষ্য লেখা, সেভ করো না',
    "I prefer tables, don't memorize this",
    'আমার লক্ষ্য লেখা, মনে রাখবেন না।',
    'I prefer rice, মনে রেখ না',
    'I prefer blue but I do not want you to remember this',
    "I prefer prose, don't save this to memory",
    'I prefer blue, মনে রাখার দরকার নেই',
]
FOLLOWUP_VETO = [
    "I prefer tea but don't want this saved",
    "I prefer brief notes, no memory please",
    "I prefer tea, please forget that",
    "My preference is prose, no permission to store it",
]
UNCERTAIN = [
    'I prefer prose, not sure whether to save this',
    'I prefer prose, perhaps save it',
    'I prefer tea, should you remember that?',
    'I prefer rice, only in this conversation',
    'I prefer bullet points for this answer',
    'I prefer prose, if possible',
    'My editor is Helix today',
    'আমার লক্ষ্য পরীক্ষামূলক লেখা, হয়তো মনে রাখবে',
    'My project Cedar, budget $40, budget $80, language R.',
    'My project Pine, language Rust, goal count birds @project:oak',
    'Our project Dawn, language Go, constraint offline, goal count leaves and project Sky',
    'My project Finch, budget 25, language Rust and budget 20',
    'My project East, language C, objective sort, goal test',
]
SENSITIVE = [
    'I prefer to share my PIN',
    'I prefer to keep my debit card here',
    'My goal is to change my passphrase',
    'I prefer my mobile number here',
    'আমার লক্ষ্য পিন সংরক্ষণ',
    'আমার লক্ষ্য ওটিপি রাখা',
    'আমার লক্ষ্য পাসওয়ার্ড সংরক্ষণ',
    'I prefer reporting my blood type',
    'My goal is to record my passport number',
    'I prefer to record my email',
    'I prefer a confirmed result',
    'My goal is to save my session cookie',
    'I prefer to list my diagnosis',
]


def test_review_scope_and_reopen(tmp_path):
    for index, (text, project, topic, expected) in enumerate(REVIEW_REQUESTS + REVIEW_AUTO):
        path = tmp_path / f"review-{index}.sqlite3"
        m = Memory(Store(path).tx, embedder=None)
        explicit = index < len(REVIEW_REQUESTS)
        assert (memory_request(text) is not None) == explicit
        assert capture(m, text, explicit=explicit) == "disabled"
        assert not m.list()
        m.set_capture(True)
        assert capture(m, text, explicit=explicit) == "saved"
        record, = m.list()
        assert record["source"] == "owner-auto" and not record["share"]
        assert capture(m, text, explicit=explicit) == "existing"
        assert m.list() == [record]
        m = Memory(Store(path).tx, embedder=None)
        query = project.replace("-", " ") or "me"
        row, = handle(m, "memory/recall", {"text": query})["records"]
        assert (row["project"], row["topic"], row["content"]) == (project, topic, expected)
        assert not m.context(expected, [], 3, 1200, scope=project)


def test_review_refusals_and_uncertainty(tmp_path):
    m = Memory(Store(tmp_path / "review.sqlite3").tx, embedder=None)
    m.set_capture(True)
    refusals = VETO + FOLLOWUP_VETO
    for text in refusals + UNCERTAIN + SENSITIVE:
        if text in refusals:
            assert memory_request(text) == ""
        assert capture(m, text) == "review"
        outcome = handle(m, "memory/remember", {"text": "Remember " + text})
        if text in refusals + SENSITIVE:
            assert outcome == {"status": "rejected", "draft": None}
        else:
            assert outcome["status"] in {"review", "rejected"}
        assert not m.list()


def test_correction_rechecks_expiry_under_write_lock(tmp_path, monkeypatch):
    m = Memory(Store(tmp_path / "expiry.sqlite3").tx, embedder=None)
    m.set_capture(True)
    assert capture(m, "My editor is Atom") == "saved"
    # Advance the storage clock after the preliminary topic lookup.
    monkeypatch.setattr("app.conversation.memory.stamp", lambda: "2099-01-01T00:00:00+00:00")
    assert capture(m, "Correction: My editor is Kate") == "review"
    assert m.list()[0]["version"] == 1


def test_failed_audit_rolls_back_profile_terms_and_acknowledgment(tmp_path):
    m = Memory(Store(tmp_path / "atomic.sqlite3").tx, embedder=None)
    m.set_capture(True)
    assert capture(m, PROJECT, explicit=True) == "saved"
    before, = m.list()
    with m.tx() as db:
        db.execute("""CREATE TRIGGER fail_revision BEFORE INSERT ON memory_audit
                      BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
    change = "Remember Correction: project Coral Finch, language Ruby, budget $22."
    assert handle(m, "memory/remember", {"text": change})["status"] == "review"
    assert m.list() == [before] and len(m.history(before["id"])) == 1
    assert m.search("Python", "coral-finch")[0]["id"] == before["id"]
    assert not m.search("Ruby", "coral-finch")
