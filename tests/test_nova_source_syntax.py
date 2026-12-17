"""Syntax eligibility is not runtime resolution or execution."""
import hashlib
import json

import pytest
from app.conversation import source_links
from test_reasoning import service, turn  # noqa: F401

@pytest.mark.parametrize("expr,eligible", [
    ("x + 01", False), ("00", False), ("007.5", False), ("x * 0", True),
    ("0.25", True), ("x + 12", True), ("x + ", False), ("", False),
])
def test_number_grammar_in_source_companion(expr, eligible):
    src = f"export function adjust(x) {{ return {expr}; }}\n"
    assert (source_links.module(src, ".js") is not None) == eligible

@pytest.mark.parametrize("src", [
    'export function adjust(x) { return x; }\nconst broken =\n',
    'export function adjust(x) { return x;\n',
    '// export function adjust(x) { return x; }\n',
    '"export function adjust(x) { return x; }";\n',
    'export function adjust(x) { return x; }\nexport function adjust(y) { return y; }\n',
    'import { adjust } from "./one.js";\nimport { adjust } from "./two.js";\n',
    'export const adjust = x => x;\n',
])
def test_unsupported_or_malformed_module_abstains(src):
    assert source_links.module(src, ".js") is None

def test_python_syntax_tree_is_not_proof_of_compilable_code():
    assert source_links.module("def adjust(x):\n    return await x\n", ".py") is None

@pytest.mark.parametrize("literal,include", [("01", False), ("0", True), ("0.5", True)])
def test_static_source_wire_and_render(service, tmp_path, literal, include):
    engine, provider = service
    caller = 'import { adjust } from "./measures.js";\nexport function roundTray(x) { return adjust(x); }\n'
    sibling = f'export function adjust(x) {{ return x + {literal}; }}\n'
    for name, body in [('tray.js', caller), ('measures.js', sibling)]:
        path = tmp_path / name
        path.write_text(body)
        engine.knowledge.ingest(path, approve=True, share=True, version="edition-17")
    citations = [{"citation": "K1", "quote": caller.splitlines()[-1]}]
    if include:
        citations.append({"citation": "K2", "quote": sibling.rstrip()})
    provider.reply = (json.dumps({"status": "supported", "passages": citations}),)
    result = turn(engine, engine.store.create()["id"], "/kb roundTray")
    prompt, = provider.prompts
    rows = json.loads(prompt.knowledge)
    assert [r["name"] for r in rows] == (["tray.js", "measures.js"] if include else ["tray.js"])
    assert (hashlib.sha256(sibling.encode()).hexdigest() in result) == include
    assert hashlib.sha256(caller.encode()).hexdigest() in result
    assert str(tmp_path) not in str(prompt.messages)
