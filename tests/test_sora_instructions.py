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


def test_registry_rejects_cycles_conflicts_and_incompatibility(tmp_path):
    import json
    from shutil import copytree
    import pytest
    from app.conversation.skills import Registry, ROOT
    root = tmp_path / "skills"
    copytree(ROOT, root)
    catalog = root / "catalog.json"
    entry, = json.loads(catalog.read_text())
    for change in ({"dependencies": ["missing"]}, {"dependencies": [entry["name"]]},
                   {"compatibility": "shell"}, {"license": ""}, {"name": "../outside"},
                   {"triggers": ["report", "REPORT"]}):
        catalog.write_text(json.dumps([entry | change]))
        with pytest.raises(ValueError):
            Registry(root)
