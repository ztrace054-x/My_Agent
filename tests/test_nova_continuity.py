"""Each boundary uses an actual isolated Engine turn and scripted wire."""
import pytest
from test_reasoning import service, turn  # noqa: F401

@pytest.mark.parametrize("size,char", [
    (47999, "x"), (48000, "x"), (48001, "x"), (49000, "x"),
    (49000, "ক"), (49000, "😀"),
])
def test_overflow_fallback_recovers_only_eligible_owner_row(service, size, char):
    eng, provider = service
    cid = eng.store.create()["id"]
    provider.reply = (char * size,)
    turn(eng, cid, "Correction: orchid shipping quota is 43 cartons.")
    eng.prompt_bytes = 5200
    provider.prompts.clear()
    provider.reply = ("Acknowledged.",)
    turn(eng, cid, "Write code for the orchid shipping quota.")
    prompt, = provider.prompts
    assert "quota is 43 cartons" in str(prompt.messages)
    assert char * 200 not in str(prompt.messages)

@pytest.mark.parametrize("case", ["latest", "topic", "other-chat", "cross-scope", "no-overlap",
                                   "unrelated-kb", "deleted", "newer-turn", "non-correction", "bengali"])
def test_fallback_does_not_revive_unrelated_or_superseded_history(service, case):
    eng, provider = service
    cid = eng.store.create()["id"]
    original = "Correction: orchid shipping quota is 43 cartons."
    current = "Write code for the orchid shipping quota."
    if case == "cross-scope":
        original += " @project:cedar"
        current += " @project:maple"
    if case == "non-correction":
        original = original.removeprefix("Correction: ")
    if case == "bengali":
        original = "সংশোধন: orchid shipping quota is 43 cartons."
    provider.reply = ("z" * 49000,)
    turn(eng, cid, original)
    if case == "latest":
        turn(eng, cid, "Correction: orchid shipping quota is 57 cartons.")
    if case == "newer-turn":
        provider.reply = ("Acknowledged.",)
        turn(eng, cid, "Orchid shipping quota is now 58 cartons.")
    if case == "deleted":
        with eng.store.tx() as db:
            db.execute("DELETE FROM messages WHERE chat=? AND role='user'", (cid,))
    current = {"topic": "New topic: " + current, "no-overlap": "Write code for velvet ticket receipts.",
               "unrelated-kb": "/kb violet evidence"}.get(case, current)
    if case == "other-chat":
        cid = eng.store.create()["id"]
    eng.prompt_bytes = 5200
    provider.prompts.clear()
    provider.reply = ("Acknowledged.",)
    turn(eng, cid, current)
    wire = str([p.messages for p in provider.prompts])
    assert ("43 cartons" in wire) == (case == "bengali")
    assert ("57 cartons" in wire) == (case == "latest")
    assert "z" * 200 not in wire
