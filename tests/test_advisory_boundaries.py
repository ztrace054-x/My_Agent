import ast
from pathlib import Path

from app.advisory import AdvisoryCoordinator, OfflineFakeTransport
from app.advisory.fixtures import FIXTURE_ID

ROOT = Path(__file__).resolve().parents[1]


def test_advisory_package_has_no_network_shell_or_approval_imports():
    forbidden_roots = {"socket", "subprocess", "urllib", "http", "requests", "httpx"}
    forbidden_modules = {
        "app.review_service", "app.review_client", "app.workflows",
        "app.security", "langgraph", "langchain_core",
    }
    for path in (ROOT / "app" / "advisory").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                root = name.split(".", 1)[0]
                assert root not in forbidden_roots, (path, name)
                assert name not in forbidden_modules, (path, name)


def test_advisory_does_not_change_existing_approval_store_or_state():
    transport = OfflineFakeTransport()
    result = AdvisoryCoordinator(transport).coordinate(
        fixture_id=FIXTURE_ID, request_id="req_no_approval_09b"
    )
    assert result.status == "completed"
    assert not hasattr(result.result, "approval")
    assert not hasattr(result.result, "authorization")
    assert not hasattr(result.result, "reviewer_uid")


def test_coordinator_api_has_no_arbitrary_observation_or_synthetic_flag():
    import inspect

    parameters = set(inspect.signature(AdvisoryCoordinator.coordinate).parameters)
    assert parameters == {"self", "fixture_id", "request_id"}
