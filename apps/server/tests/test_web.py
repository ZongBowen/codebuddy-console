from pathlib import Path
from uuid import UUID

import httpx
import pytest
import yaml

from app.main import app as server
from app.main import create_app
from scripts.check_docs import check_docs
from scripts.contracts import REFERENCE, ROOT, SCHEMA, TYPES, verify_files


def test_development_guide_matches_migration_head(head: str) -> None:
    guide = (ROOT / "docs/architecture/development.md").read_text(encoding="utf-8")
    assert f"`{head} (head)`" in guide
    assert f"`database=ok migration={head}`" in guide


def test_offline_contract_has_only_implemented_routes(data_dir: Path) -> None:
    schema = server.openapi()
    assert not data_dir.exists()
    assert yaml.safe_load((ROOT / SCHEMA).read_bytes()) == schema
    assert set(schema["paths"]) == {
        f"/api/v1/{path}"
        for path in (
            "health",
            "integration",
            "integration/test",
            "auth/csrf",
            "auth/login",
            "auth/link",
            "auth/logout",
            "auth/activate",
            "auth/reset-password",
            "auth/password-reset-requests",
            "me",
            "me/change-password",
            "members",
            "members/sync",
            "departments",
            "departments/{id}",
            "department-assignments",
            "accounts",
            "accounts/{id}",
            "accounts/{id}/activation",
            "accounts/{id}/reset",
            "quota-cycles",
            "quota-previews",
            "quota-previews/{id}",
            "quota-operations",
            "quota-operations/{id}",
            "quota-operations/{id}/batches",
            "quota-operations/{id}/reconcile",
            "quota-operations/{id}/resolve",
            "members/{id}",
            "members/{id}/quota-history",
            "jobs",
            "jobs/{id}",
            "audit-logs",
            "usage/queries",
            "usage/queries/{id}",
            "usage/queries/{id}/refresh",
            "usage/queries/{id}/members",
            "usage/queries/{id}/members/{memberId}",
            "usage/queries/{id}/departments",
        )
    }
    assert list(schema["paths"]["/api/v1/health"]) == ["get"]


@pytest.mark.parametrize("path", [SCHEMA, REFERENCE, TYPES])
def test_missing_or_stale_output_fails_without_overwriting(tmp_path: Path, path: Path) -> None:
    files = {path: (ROOT / path).read_bytes()}
    copy = tmp_path / path
    with pytest.raises(SystemExit, match=path.name):
        verify_files(tmp_path, files)
    assert not copy.exists()
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"stale")
    with pytest.raises(SystemExit, match=path.name):
        verify_files(tmp_path, files)
    assert copy.read_bytes() == b"stale"


@pytest.mark.anyio
@pytest.mark.parametrize("built", [True, False])
async def test_same_origin_and_api_boundaries(
    migrated_dir: Path, tmp_path: Path, built: bool
) -> None:
    dist = tmp_path / "dist"
    if built:
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text('<script src="/assets/main.js"></script>')
        (dist / "assets/main.js").write_text("void 0")
    app = create_app(dist)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        home = await client.get("/")
        script = await client.get("/assets/main.js")
        if built:
            assert home.status_code == script.status_code == 200
            assert "text/html" in home.headers["content-type"]
            assert "/assets/main.js" in home.text
            assert script.text == "void 0"
        else:
            assert home.status_code == script.status_code == 404
        response = await client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        request_id = response.json()["requestId"]
        assert UUID(request_id).version == 4
        assert response.json() == {"data": {"status": "ok"}, "meta": {}, "requestId": request_id}
        assert (await client.get("/api/v1/health")).json()["requestId"] != request_id
        assert (await client.post("/api/v1/health")).status_code == 405
        for path in (
            "/assets/missing.js",
            "/api/v1/bootstrap",
            "/openapi.json",
        ):
            assert (await client.get(path)).status_code == 404
        assert (await client.get("/api/v1/integration")).status_code == 503
        assert (await client.post("/api/v1/integration/test")).status_code == 503
        assert (await client.post("/api/v1/members/sync")).status_code == 503
        assert (await client.get("/api/v1/auth/csrf")).status_code == 503


def test_docs_links_and_duplicate_anchors(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    specs = tmp_path / "specs"
    docs.mkdir()
    specs.mkdir()
    (tmp_path / "AGENTS.md").write_text("[任务](specs/tasks.md#任务-1)\n")
    (specs / "tasks.md").write_text("# 任务\n## 任务\n[文件](missing.md)\n")
    (docs / "test.md").write_text(
        "# 文件\n[本页](#文件)\n`[代码](missing.md)`\n"
        "| 任务 |\n| --- |\n| [断链](../specs/tasks.md#过期) |\n"
    )
    errors = check_docs(tmp_path)
    assert len(errors) == 2
    assert "docs/test.md" in errors[0] and "标题锚点不存在" in errors[0]
    assert "specs/tasks.md" in errors[1] and "missing.md" in errors[1]


def test_access_log_does_not_record_search_terms() -> None:
    import logging

    from app.main import omit_search_terms

    args = ("client", "GET", "/api/v1/accounts?email=admin%40example.com", "1.1", 200)
    item = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s", args, None)
    assert omit_search_terms(item)
    assert item.getMessage() == "client GET /api/v1/accounts 1.1 200"


def test_baseline_checks_old_operations_and_components(tmp_path: Path) -> None:
    from copy import deepcopy

    from scripts.contracts import check_baseline

    schema = create_app().openapi()
    current = yaml.safe_dump(schema).encode()
    baseline = tmp_path / "baseline.yaml"
    del schema["paths"]["/api/v1/integration"]
    baseline.write_text(yaml.safe_dump(schema))
    check_baseline(baseline, current)
    for change in ("missing", "required", "type", "enum"):
        changed = deepcopy(schema)
        profile = changed["components"]["schemas"]["Profile"]
        if change == "missing":
            del changed["paths"]["/api/v1/health"]["get"]
        elif change == "required":
            profile["required"].remove("role")
        else:
            profile["properties"]["role"][change] = "integer" if change == "type" else ["admin"]
        with pytest.raises(SystemExit, match="GET /api/v1/health|schemas/Profile"):
            check_baseline(baseline, yaml.safe_dump(changed).encode())


def test_baseline_checks_shared_parameters_on_existing_path(tmp_path: Path) -> None:
    from scripts.contracts import check_baseline

    path = "/api/v1/health"
    candidate: dict[str, object] = {"get": {"operationId": "getHealth"}}
    schema = {"paths": {path: candidate}}
    baseline = tmp_path / "baseline.yaml"
    baseline.write_text(yaml.safe_dump(schema))
    candidate["post"] = {"operationId": "newOperation"}
    check_baseline(baseline, yaml.safe_dump(schema).encode())

    candidate["parameters"] = [
        {"name": "X-Required", "in": "header", "required": True, "schema": {"type": "string"}}
    ]
    with pytest.raises(SystemExit, match="PARAMETERS /api/v1/health"):
        check_baseline(baseline, yaml.safe_dump(schema).encode())


def test_baseline_checks_inherited_security_per_operation(tmp_path: Path) -> None:
    from scripts.contracts import check_baseline

    baseline = tmp_path / "baseline.yaml"
    path = "/api/v1/health"
    operation: dict[str, object] = {"operationId": "getHealth"}
    schema: dict = {"paths": {path: {"get": operation, "post": {"security": []}}}}
    baseline.write_text(yaml.safe_dump(schema))
    schema["components"] = {
        "securitySchemes": {"key": {"type": "apiKey", "in": "header", "name": "X-Key"}}
    }
    check_baseline(baseline, yaml.safe_dump(schema).encode())
    schema["security"] = [{"key": []}]
    with pytest.raises(SystemExit, match="GET /api/v1/health") as change:
        check_baseline(baseline, yaml.safe_dump(schema).encode())
    assert "POST" not in str(change.value)
    # 明确覆盖后调用条件与旧接口相同。基线原先需要认证时，移除要求也要复核。
    operation["security"] = []
    check_baseline(baseline, yaml.safe_dump(schema).encode())
    del operation["security"]
    baseline.write_text(yaml.safe_dump(schema))
    del schema["security"]
    with pytest.raises(SystemExit, match="GET /api/v1/health"):
        check_baseline(baseline, yaml.safe_dump(schema).encode())
