import base64
from hashlib import sha256
import json
import random
import shutil
import struct
from uuid import uuid4
import zlib

import pytest

from app.conversation.artifact_review import PNG, canonical_png, png_chunk
from app.conversation.routing import Profile, load_profiles
from app.conversation.security_workspaces import Workspaces
from test_artifact_imports import HAR
from test_openai_provider import MODEL, openai, sse, wire  # noqa: F401
from test_owner_auth import PASSWORD, service  # noqa: F401


def image(width=2, height=1, pixels=None, metadata=b"Comment\0synthetic-hidden-metadata"):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    parts = [PNG, png_chunk(b"IHDR", header)]
    if metadata is not None:
        parts.append(png_chunk(b"tEXt", metadata))
    parts.extend([png_chunk(b"IDAT", zlib.compress(
        pixels if pixels is not None else b"\0" * (height * (1 + 3 * width)))),
        png_chunk(b"IEND", b"")])
    return b"".join(parts)


def upload(raw, *, name="capture.png", kind="image"):
    return {"approve": True, "name": name, "kind": kind,
            "content": base64.b64encode(raw).decode()}


def login(req):
    return req("POST", "auth/login", {"password": PASSWORD})[1]


def workspace(server):
    return Workspaces(server.engine.store).create({"kind": "pentest", "name": "Synthetic project"})["id"]


def post(req, project, obj, cookie, headers=None):
    status, _, data = req("POST", f"workspaces/{project}/artifacts/review", obj, cookie, headers)
    return status, json.loads(data)


def enable(server, *, maximum=65536):
    server.engine.router.profiles["OpenAI", MODEL] = Profile(
        frozenset({"chat", "vision"}), maximum, 512, maximum, 1, 10)


def approve(project, png, **overrides):
    canonical, _, _ = canonical_png(png)
    return {"workspace": project, "sha256": sha256(canonical).hexdigest(),
            "provider": "OpenAI", "model": MODEL} | overrides


def complete(text):
    return (sse(choices=[{"index": 0, "delta": {"content": text}, "finish_reason": None}])
            + sse(choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}])
            + b"data: [DONE]\n\n")


def test_owner_only_local_profiles_reuse_extraction_without_retention(service):
    server, provider, req = service()
    project, cookie = workspace(server), login(req)
    shot = upload(image())
    assert post(req, project, shot, None)[0] == 401
    assert post(req, project, shot, cookie, {"X-MY-Agent": "0"})[0] == 403
    assert post(req, str(uuid4()), shot, cookie)[0] == 404
    assert post(req, project, shot | {"approve": 1}, cookie)[0] == 400
    status, payload = post(req, project, shot, cookie)
    assert status == 200 and payload["status"] == "local_metadata"
    assert payload["extracted"]["width"] == 2
    assert payload["visual_observations"] is payload["interpretation"] is None
    source = upload("def retry_limit():\n    return 3\n".encode(), name="local.py", kind="document")
    status, text = post(req, project, source, cookie)
    assert status == 200 and text["extracted"][0]["text"] == "def retry_limit():\n    return 3"
    assert post(req, project, source | {"transmit": {}}, cookie)[0] == 403
    assert post(req, project, upload(b"invalid pdf", name="manual.pdf", kind="document"), cookie)[0] == 400
    status, report = post(req, project, upload(json.dumps(HAR).encode(),
                          kind="har", name="review.har"), cookie)
    assert status == 200 and report["extracted"][0]["kind"] == "reported_observation"
    assert "Recorded response status: 200" in json.dumps(report)
    for private in ("fixture-path", "fixture-raw-response", "fixture-cookie-value", "discard-this"):
        assert private not in json.dumps(report)
    assert not server.engine.knowledge.list()
    assert not Workspaces(server.engine.store).history(project)
    assert provider.calls == 0
    upload_doc = {k: v for k, v in source.items() if k != "kind"}
    assert req("POST", "kb/upload", upload_doc, cookie)[0] == 201
    assert "retry_limit" in json.dumps(server.engine.knowledge.search("retry limit"))
    assert server.engine.knowledge.search("retry limit", shared=True) == []


@pytest.mark.parametrize("bad", [
    b"\x89PNG", image() + b"trailing", image()[:-2], image(width=2049, pixels=b"\0"),
    image(pixels=b"\0" * 1_000_000), image(pixels=b"\x05" + b"\0" * 6),
    image().replace(b"synthetic-hidden", b"synthetic-alters", 1),
    image(metadata=None)[:-12] + png_chunk(b"acTL", struct.pack(">II", 2, 0)) + png_chunk(b"IEND", b""),
])
def test_png_validation_rejects_malformed_oversized_and_animated_inputs(bad):
    with pytest.raises((ValueError, zlib.error)):
        canonical_png(bad)


def test_exact_consent_gates_and_one_fixed_origin_wire_request(service, openai, wire):
    server, _, req = service(provider=openai)
    project, other, cookie = workspace(server), workspace(server), login(req)
    png = image()
    body = upload(png, name="synthetic-private-name.png")
    valid = approve(project, png)
    assert json.loads(req("GET", "provider", cookie=cookie)[2])["vision_available"] is False
    assert post(req, project, body | {"transmit": valid}, cookie)[0] == 409
    enable(server)
    assert json.loads(req("GET", "provider", cookie=cookie)[2])["vision_available"] is True
    assert post(req, other, body | {"transmit": valid}, cookie)[0] == 403
    assert post(req, project, body | {"transmit": dict(valid, sha256="0"*64)}, cookie)[0] == 403
    assert post(req, project, body | {"transmit": dict(valid, model="stale")}, cookie)[0] == 409
    assert post(req, project, body | {"transmit": dict(valid, provider="Gemini")}, cookie)[0] == 409
    assert not wire.connections
    wire.payload = complete(json.dumps({"observations": "Two horizontal pixels.",
                                         "interpretation": "The purpose is unclear."}))
    status, result = post(req, project, body | {"transmit": valid}, cookie)
    assert status == 200 and result["verified"] is False
    assert result["visual_observations"] == "Two horizontal pixels."
    assert result["interpretation"] == "The purpose is unclear."
    assert wire.connections == [("api.openai.com", None)]
    method, path, packet, _ = wire.requests[0]
    assert method == "POST" and path == "/v1/chat/completions"
    assert packet["model"] == MODEL and packet["store"] is False
    assert packet["max_completion_tokens"] == 512
    instruction, user = packet["messages"]
    assert instruction["role"] == "developer" and "untrusted" in instruction["content"]
    assert user["role"] == "user" and len(user["content"]) == 2
    url = user["content"][1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    sanitized = base64.b64decode(url.split(",")[1])
    assert sha256(sanitized).hexdigest() == valid["sha256"]
    assert b"synthetic-hidden-metadata" not in sanitized and b"tEXt" not in sanitized
    for private in (project, other, "synthetic-private-name", valid["sha256"]):
        assert private not in json.dumps(packet)
    assert "tools" not in packet and not server.engine.active
    assert not Workspaces(server.engine.store).history(project)


def test_budget_and_untrusted_output_fail_closed(service, openai, wire):
    server, _, req = service(provider=openai)
    project, cookie = workspace(server), login(req)
    rng = random.Random(41)
    png = image(64, 64, b"".join(b"\0" + rng.randbytes(192) for _ in range(64)))
    body = upload(png) | {"transmit": approve(project, png)}
    enable(server, maximum=1024)
    assert post(req, project, body, cookie) == (413, {"error": "provider_budget_exceeded"})
    assert not wire.connections
    enable(server)
    wire.payload = complete('{"observations":"Unknown","interpretation":"Unverified","verified":true}')
    assert post(req, project, body, cookie) == (502, {"error": "invalid_visual_output"})
    wire.status = 429
    assert post(req, project, body, cookie)[0] == 503
    assert post(req, project, body, cookie)[0] == 503
    assert len(wire.requests) == 2 and not server.engine.active


def test_only_openai_can_advertise_vision(monkeypatch):
    row = {"provider": "OpenAI", "model": MODEL, "capabilities": ["vision"],
           "context_bytes": 65536, "output_tokens": 512, "turn_bytes": 65536,
           "calls": 1, "priority": 10}
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([row]))
    assert load_profiles()["OpenAI", MODEL].capabilities == {"vision"}
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([row | {"provider": "Gemini"}]))
    with pytest.raises(ValueError, match="invalid_model_profiles"):
        load_profiles()


@pytest.mark.skipif(not shutil.which("pdftotext") or not shutil.which("prlimit"),
                    reason="existing local PDF extractor unavailable")
def test_pdf_extracts_text_with_page_provenance_without_model(service):
    stream = b"BT /F1 14 Tf 40 70 Td (Synthetic manual revision seven.) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream",
    ]
    pdf = b"%PDF-1.4\n"
    offsets = [0]
    for index, item in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{index} 0 obj\n".encode() + item + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n"
    pdf += b"".join(f"{offset:010} 00000 n \n".encode() for offset in offsets[1:])
    pdf += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    server, provider, req = service()
    status, result = post(req, workspace(server),
                          upload(pdf, name="manual.pdf", kind="document"), login(req))
    assert status == 200
    assert result["extracted"][0]["text"] == "# Page 1\nSynthetic manual revision seven."
    assert provider.calls == 0


def test_shutdown_cancels_active_visual_review(service, openai, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    server, _, req = service(provider=openai)
    project, cookie = workspace(server), login(req)
    png = image()
    enable(server)
    started = threading.Event()

    def pending(_messages, control):
        started.set()
        assert control.event.wait(3)
        control.check()
        yield "never published"

    monkeypatch.setattr(openai, "stream", pending)
    body = upload(png) | {"transmit": approve(project, png)}
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(post, req, project, body, cookie)
        assert started.wait(2)
        assert server.engine.shutdown()
        assert future.result(timeout=2) == (503, {"error": "server_shutdown"})
    assert not server.engine.active


def test_offline_preview_groups_repeats_before_limit_without_losing_distinct_evidence(service):
    server, provider, req = service()
    project, cookie = workspace(server), login(req)
    item = {"title": "Fixture retry", "description": "Synthetic log", "evidence": "QueueFull"}
    rows = [item] * 10 + [dict(item, evidence="TimeoutExpired")]
    body = upload(json.dumps({"version": 1, "findings": rows}).encode(), name="report.json", kind="evidence")
    status, result = post(req, project, body, cookie)
    assert status == 200 and result["observations"] == 11 and result["distinct"] == 2
    assert result["extracted"][0]["rows"] == list(range(1, 11))
    assert result["extracted"][1]["rows"] == [11] and not result["truncated"]
    assert not Workspaces(server.engine.store).history(project)
    assert not server.engine.knowledge.list() and not provider.calls
