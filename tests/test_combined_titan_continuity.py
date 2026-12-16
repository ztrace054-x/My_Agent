"""Non-release smoke: grounded lookup must not replace the current correction."""
import json

from app.conversation.routing import prompt_size
from test_reasoning import service, turn  # noqa: F401


def test_correction_survives_a_separate_grounded_lookup(service):
    engine, adapter = service
    cid = engine.store.create()["id"]
    caller = "function parcelPrice(units) { return units * rateBasis(); }"
    helper = "function rateBasis() { return 25; }"
    engine.knowledge.ingest_upload("price.js", (caller+"\n").encode(), approve=True, share=True)
    engine.knowledge.ingest_upload("basis.js", (helper+"\n").encode(), approve=True, share=True)
    adapter.reply = ("🌱" * 2100,)
    correction = "New requirement: threshold is 575 cents."
    turn(engine, cid, correction)
    engine.prompt_bytes = 5200
    adapter.reply = (json.dumps({"status":"supported","passages":[
        {"citation":"K1","quote":caller},{"citation":"K2","quote":helper}
    ]}),)
    answer = turn(engine, cid, "/kb parcelPrice rateBasis")
    grounded = adapter.prompts[-1]
    assert all(q in answer for q in ("[K1]", "[K2]", caller, helper)), answer
    assert helper in str(grounded.messages)
    assert correction not in str(grounded.messages)
    adapter.reply = ("Scripted diagnosis.",)
    turn(engine, cid, "Write code for the delivery threshold.")
    ordinary = adapter.prompts[-1]
    assert correction in str(ordinary.messages)
    assert helper not in str(ordinary.messages)
    assert prompt_size(ordinary) <= engine.prompt_bytes
    assert len(adapter.prompts) == 3
