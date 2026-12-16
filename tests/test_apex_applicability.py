"""Prove output-level applicability through the existing authenticated /kb route."""
import json

from test_final_acceptance import service, submit


def scripted_reply(wire, *passages, status="supported"):
    wire.chunks = (json.dumps({"status": status, "passages": [
        {"citation": citation, "quote": quote} for citation, quote in passages
    ]}),)


def test_cited_value_requires_its_own_packed_applicability(service, tmp_path):
    client, engine, wire = service
    notice = "Applicability: rehearsal workers only; production is excluded."
    value = "Cedar worker retry limit is 4 attempts."
    source = tmp_path / "cedar.md"
    source.write_text(f"{notice}\n\n{value}")
    engine.knowledge.ingest(source, approve=True, share=True, version="v1")
    query = "/kb Cedar worker retry limit"
    scripted_reply(wire, ("K1", value))
    answer = submit(client, query)[2]
    assert notice in str(wire.payloads[-1]["messages"])
    assert "4 attempts" not in answer and "applicability" in answer
    scripted_reply(wire, ("K1", value), ("K1", "rehearsal workers only"))
    assert "4 attempts" not in submit(client, query)[2]
    scripted_reply(wire, ("K1", value), ("K1", notice))
    full = submit(client, query)[2]
    assert f"> {value}" in full and f"> {notice}" in full and "cedar.md · v1" in full


def test_two_explicit_operating_conditions_are_not_reported_as_a_single_conflict(service, tmp_path):
    client, engine, wire = service
    query = "Juniper batch flush interval"
    fixtures = {
        "v1": ("Applicability: Linux batch workers only.", "Juniper batch flush interval is 8 seconds."),
        "v2": ("Applicability: Windows desktop workers only.", "Juniper batch flush interval is 14 seconds."),
    }
    for version, (scope, value) in fixtures.items():
        folder = tmp_path / version
        folder.mkdir()
        document = folder / "manual.md"
        document.write_text(f"{scope}\n\n{value}")
        engine.knowledge.ingest(document, approve=True, share=True, version=version)
    rows = json.loads(engine.knowledge.context(query, compact=True))
    cites = {r["version"]: r["citation"] for r in rows}
    for wrong_cite in ("K99", cites["v2"]):
        scripted_reply(wire, (wrong_cite, fixtures["v1"][1]))
        assert "insufficient verified evidence" in submit(client, "/kb "+query)[2]
    # A valid applicability quote from edition 2 cannot qualify edition 1.
    scripted_reply(wire, (cites["v1"], fixtures["v1"][1]), (cites["v2"], fixtures["v2"][0]))
    assert "8 seconds" not in submit(client, "/kb "+query)[2]
    correct = [(cites[version], text) for version, pair in fixtures.items() for text in pair]
    scripted_reply(wire, *correct, status="conflict")
    answer = submit(client, "/kb "+query)[2]
    assert "different applicability conditions" in answer
    assert "same measure" not in answer
    for version, (scope, value) in fixtures.items():
        assert f"> {scope}" in answer and f"> {value}" in answer
        assert f"manual.md · {version}" in answer

def test_equal_explicit_conditions_preserve_the_numeric_conflict(service, tmp_path):
    client, engine, wire = service
    query = "Harbor queue timeout"
    scope = "Applicability: worker pool in maintenance mode only."
    values = ("Harbor queue timeout is 6 seconds.", "Harbor queue timeout is 9 seconds.")
    for index, value in enumerate(values):
        file = tmp_path / f"note{index}.md"
        file.write_text(f"{scope}\n\n{value}")
        engine.knowledge.ingest(file, approve=True, share=True, version=f"v{index+1}")
    rows = json.loads(engine.knowledge.context(query, compact=True))
    citations = {value: next(row["citation"] for row in rows if value in row["body"]) for value in values}
    scripted_reply(wire, (citations[values[0]], values[0]), (citations[values[0]], scope))
    assert "can’t verify a single value" in submit(client, "/kb "+query)[2]
    scripted_reply(wire, *((citations[v], text) for v in values for text in (v, scope)))
    merged = submit(client, "/kb "+query)[2]
    assert "matching numerical statement" in merged
    assert "different applicability conditions" not in merged
    assert all(f"> {value}" in merged for value in values)


def test_signed_local_value_and_applicability_are_both_required(service, tmp_path):
    client, engine, wire = service
    scope = "Applicability: cold storage rehearsal only."
    value = "Spruce cabinet threshold is −8 degrees."
    path = tmp_path / "cabinet.md"
    path.write_text(scope+"\n\n"+value)
    engine.knowledge.ingest(path, approve=True, share=True, version="v1")
    query = "/kb Spruce cabinet threshold"
    scripted_reply(wire, ("K1", "8 degrees."), ("K1", scope))
    assert "insufficient verified evidence" in submit(client, query)[2]
    scripted_reply(wire, ("K1", value))
    assert "−8 degrees" not in submit(client, query)[2]
    scripted_reply(wire, ("K1", value), ("K1", scope))
    answer = submit(client, query)[2]
    assert f"> {scope}" in answer and f"> {value}" in answer


def test_scoped_and_unscoped_values_do_not_imply_one_answer(service, tmp_path):
    client, engine, wire = service
    notice = "Applicability: offline demonstration workers only."
    exception = "Not applicable to unattended production deployments."
    scoped = "Maple archive hold time is 8 days."
    unscoped = "Maple archive hold time is 12 days."
    rows = (
        ("demo.md", f"{notice}\n\n{exception}\n\n{scoped}"),
        ("overview.md", unscoped),
    )
    for name, body in rows:
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        engine.knowledge.ingest(path, approve=True, share=True)
    query = "Maple archive hold time"
    packed = json.loads(engine.knowledge.context(query, compact=True))
    cites = {row["name"]: row["citation"] for row in packed}
    demo, overview = cites["demo.md"], cites["overview.md"]
    scripted_reply(wire, (demo, scoped), (demo, notice), (overview, unscoped))
    assert "8 days" not in submit(client, "/kb " + query)[2]
    scripted_reply(wire, (demo, scoped), (demo, notice), (demo, exception), (overview, unscoped))
    answer = submit(client, "/kb " + query)[2]
    assert "one does not state applicability" in answer
    assert "matching numerical statement" not in answer
    assert all(f"> {quote}" in answer for quote in (notice, exception, scoped, unscoped))
