from app.conversation.instructions import wire_messages


def test_prompt_and_optional_reference():
    history = [{"role": "user", "text": "Prepare a security report"}]
    core, reference, user = wire_messages(history)
    assert core["role"] == "system"
    for term in ("SORA", "Saad", "Boss", "Bangla", "English", "untrusted", "evidence"):
        assert term in core["content"]
    assert reference["role"] == "user" and "evidence-report" in reference["content"]
    assert user["content"] == history[0]["text"]
    assert len(wire_messages([{"role": "user", "text": "Hello"}])) == 2
