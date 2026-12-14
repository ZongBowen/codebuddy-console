import errno
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import pytest


def uvicorn_command(port: int = 0) -> list[str]:
    # 默认由系统分配端口，排除目录锁测试中的端口冲突。
    return [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--app-dir",
        str(Path(__file__).resolve().parents[1]),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--workers",
        "1",
        "--lifespan",
        "on",
    ]


@asynccontextmanager
async def running_server(head: str) -> AsyncIterator[None]:
    async with await anyio.open_process(uvicorn_command(), stderr=subprocess.STDOUT) as process:
        assert process.stdout
        output = b""
        try:
            async for chunk in process.stdout:
                output += chunk
                if b"Uvicorn running on" in output:
                    break
            else:
                pytest.fail(output.decode())
            assert f"database=ok migration={head}" in output.decode()
            yield
        finally:
            if process.returncode is None:
                process.terminate()
        async for chunk in process.stdout:
            output += chunk
        assert b"Application shutdown complete" in output


@pytest.mark.anyio
async def test_second_process_rejected_then_restart(migrated_dir: Path, head: str) -> None:
    with anyio.fail_after(90):
        async with running_server(head):
            second = await anyio.run_process(
                uvicorn_command(), check=False, stderr=subprocess.STDOUT
            )
            assert second.returncode != 0
            assert "数据目录已被占用" in second.stdout.decode()
            assert b"database=ok" not in second.stdout
            assert b"Uvicorn running on" not in second.stdout

        async with running_server(head):
            pass


@pytest.mark.anyio
async def test_port_conflict_never_reports_ready(migrated_dir: Path, head: str) -> None:
    with socket.socket() as listener, anyio.fail_after(30):
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        result = await anyio.run_process(
            uvicorn_command(listener.getsockname()[1]), check=False, stderr=subprocess.STDOUT
        )
    output = result.stdout.decode()
    assert result.returncode != 0
    assert f"[Errno {errno.EADDRINUSE}]" in output
    assert f"database=ok migration={head}" in output
    assert "status=ready" not in output
    assert "Uvicorn running on" not in output
