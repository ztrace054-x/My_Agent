"""Owner-selected scope wins; inferred conflicts withhold project memory."""
import pytest
from test_reasoning import service, turn  # noqa: F401

@pytest.mark.parametrize("query,scope", [
    ("renewal date for project cedar", "cedar"),
    ("project cedar renewal versus project maple", None),
    ("প্রকল্প cedar তারিখ", "cedar"),
    ("cedar প্রকল্পের তারিখ", "cedar"),
    ("প্রজেক্ট cedar তারিখ", "cedar"),
    ("cedar-এর তারিখ", "cedar"),
    ("project cedar তারিখ এবং প্রকল্প maple", None),
    ("পুরোনো project cedar আর নতুন প্রজেক্ট maple এর তারিখ", None),
    ("project cedar তারিখ; প্রকল্প maple নয়", None),
    ("project cedar তারিখ; সংশোধন: প্রকল্প maple", None),
    ("প্রকল্প cedar বনাম প্রকল্প cedar-two তারিখ", None),
    ("project cedar তারিখ " + "detail " * 65 + "প্রজেক্ট maple", None),
    ("project cedar তারিখ " + "detail " * 65 + "প্রকল্প maple", None),
    ("project cedar তারিখ " + "detail " * 65 + "maple-এর তারিখ", None),
    ("@project:cedar প্রকল্প cedar ও প্রকল্প maple তারিখ", "cedar"),
    ("প্রকল্প: cedar তারিখ", "cedar"),
])
def test_native_and_mixed_scope_before_adapter(service, query, scope):
    engine, provider = service
    for proj, marker in [("cedar", "CEDAR_VISIBLE"), ("maple", "MAPLE_VISIBLE"),
                         ("cedar-two", "CEDAR2_VISIBLE")]:
        engine.memory.save("decision", proj, "renewal", f"renewal date তারিখ {marker}",
                           confirmed=True, share=True)
    engine.memory.save("decision", "cedar", "private", "renewal date তারিখ PRIVATE_CEDAR",
                       confirmed=True, share=False)
    assert engine.memory.recall_scope(query) == scope
    provider.reply = ("Acknowledged.",)
    turn(engine, engine.store.create()["id"], query)
    prompt, = provider.prompts
    wire = str(prompt.messages)
    assert ("CEDAR_VISIBLE" in wire) == (scope == "cedar")
    assert "MAPLE_VISIBLE" not in wire and "CEDAR2_VISIBLE" not in wire
    assert "PRIVATE_CEDAR" not in wire
