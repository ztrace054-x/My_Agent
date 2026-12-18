"""Ephemeral defensive data processing via the real authenticated artifact route."""
from hashlib import sha256
from uuid import uuid4

import pytest

from test_artifact_review import login, post, service, upload, workspace  # noqa: F401


def test_authenticated_csv_statistics_and_original_hash_without_dispatch(service):
    server, provider, req = service()
    project = workspace(server)
    raw = 'পরিমাণ,মন্তব্য\n২,"নথি, ক"\n৪,খ\n৬,গ\n'.encode()
    payload = upload(raw, name="fixture.csv", kind="document") | {"statistics_column": "পরিমাণ"}
    assert post(req, project, payload, None)[0] == 401
    cookie = login(req)
    assert post(req, str(uuid4()), payload, cookie)[0] == 404
    assert post(req, project, payload | {"approve": False}, cookie)[0] == 400
    status, value = post(req, project, payload, cookie)
    assert status == 200
    assert value == {"status": "local_statistics", "tool_version": 1, "count": 3, "min": "2",
                     "max": "6", "mean": "4", "range": "4", "source_sha256": sha256(raw).hexdigest()}
    assert provider.calls == 0 and server.engine.knowledge.list() == []


@pytest.mark.parametrize(("raw", "column", "error"), [
    (b"x,x\n1,2\n", "x", "invalid_csv"),
    (b"x,y\n1\n", "x", "invalid_csv"),
    (b"x,y\n1,2\n", "z", "csv_column_missing"),
    (b"x,y\n=SUM(1),2\n", "x", "invalid_csv_number"),
    (b"x\n", "x", "csv_no_rows"),
    (b"x\n1\n", 7, "invalid_tool_arguments"),
])
def test_csv_statistics_fail_closed_without_guessing(service, raw, column, error):
    server, provider, req = service()
    payload = upload(raw, name="fixture.csv", kind="document") | {"statistics_column": column}
    status, result = post(req, workspace(server), payload, login(req))
    assert status == 400 and result["error"] == error and provider.calls == 0
