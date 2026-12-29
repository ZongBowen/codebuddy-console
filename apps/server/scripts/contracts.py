"""从实际 FastAPI 应用离线生成契约、接口参考和前端声明。"""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from app.main import create_app

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = Path("docs/contracts/openapi.yaml")
REFERENCE = Path("docs/contracts/api-reference.md")
TYPES = Path("apps/web/src/api/schema.d.ts")
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
SOURCE = "由 apps/server/app/main.py 的 FastAPI 路由和模型生成，请勿手改。"


def generate(directory: Path) -> dict[Path, bytes]:
    schema = create_app().openapi()
    api = directory / SCHEMA.name
    api.write_text(
        f"# {SOURCE}\n" + yaml.safe_dump(schema, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    lines = [
        f"<!-- {SOURCE} -->",
        "",
        f"# {schema['info']['title']}接口参考",
        "",
        f"版本 `{schema['info']['version']}` · [OpenAPI 定义](openapi.yaml)"
        " · [调用约定](api-guidelines.md)",
    ]
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            if method not in METHODS:
                continue
            lines.extend(
                [
                    "",
                    f"## {operation['summary']}",
                    "",
                    f"`{method.upper()} {path}` · `{operation['operationId']}`",
                    "",
                    operation.get("description", ""),
                    "",
                    "响应状态码 " + "、".join(operation["responses"]),
                ]
            )

    output = directory / TYPES.name
    subprocess.run(
        ["pnpm", "exec", "openapi-typescript", str(api), "--output", str(output)],
        cwd=ROOT / "tools/openapi",
        check=True,
    )
    return {
        SCHEMA: api.read_bytes(),
        REFERENCE: ("\n".join(lines) + "\n").encode(),
        TYPES: b"// Source: docs/contracts/openapi.yaml\n" + output.read_bytes(),
    }


def verify_files(root: Path, files: dict[Path, bytes]) -> None:
    stale = [
        str(path)
        for path, data in files.items()
        if not (root / path).is_file() or (root / path).read_bytes() != data
    ]
    if stale:
        raise SystemExit("生成物缺失或过期，请重新生成 " + "、".join(stale))


def check_baseline(baseline: Path, generated: bytes) -> None:
    """对本项目生成的旧操作和组件做保守比较，变动须由维护者核对。"""
    previous = yaml.safe_load(baseline.read_bytes())
    current = yaml.safe_load(generated)
    if not isinstance(previous, dict) or not previous.get("paths"):
        raise SystemExit("基线缺少 OpenAPI 路径")
    changes: list[str] = []
    for path, operations in previous["paths"].items():
        candidate = current["paths"].get(path, {})
        # 公共参数也适用于旧操作，即使旧路径从未声明过 parameters。
        if candidate.get("parameters", []) != operations.get("parameters", []):
            changes.append(f"PARAMETERS {path}")
        for method, operation in operations.items():
            if method == "parameters":
                continue
            new = candidate.get(method)
            if method in METHODS and isinstance(new, dict):
                # 操作显式的 security（包括空列表）覆盖全局要求。
                operation = {"security": previous.get("security", []), **operation}
                new = {"security": current.get("security", []), **new}
            if new != operation:
                changes.append(f"{method.upper()} {path}")
    for group, entries in previous.get("components", {}).items():
        for name, definition in entries.items():
            if current.get("components", {}).get(group, {}).get(name) != definition:
                changes.append(f"{group}/{name}")
    if changes:
        raise SystemExit("原接口或组件删除或变化，请核对兼容性\n" + "\n".join(changes))
    print("基线中的接口操作和组件均保留且一致")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="重复生成并比较，保留工作区文件")
    parser.add_argument("--baseline", type=Path, help="与指定版本生成的 OpenAPI 文件比较")
    args = parser.parse_args()
    if args.baseline and not args.check:
        parser.error("--baseline 仅可配合 --check 使用")
    with TemporaryDirectory() as tmp:
        files = generate(Path(tmp))
    if args.check:
        with TemporaryDirectory() as tmp:
            if generate(Path(tmp)) != files:
                raise SystemExit("相同输入重复生成的契约或类型不一致")
        verify_files(ROOT, files)
        if args.baseline:
            check_baseline(args.baseline, files[SCHEMA])
        print("重复生成一致，契约、接口参考和前端声明均为最新")
        return
    for path, data in files.items():
        (ROOT / path).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / path).write_bytes(data)
        print(path)


if __name__ == "__main__":
    main()
