"""重放 E1 的字段和计数差异。只读临时配置，所有请求均由 MockTransport 接收。"""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.usage import TimeWindow
from app.usage.reader import UsageReader
from scripts.check_codebuddy import PROFILES, run

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 15, 2, 30, tzinfo=UTC)
START = datetime(2026, 12, 11, 16, tzinfo=UTC)
IDS = [str(UUID(int=n, version=4)) for n in range(1, 202)]
PREFIX = "/api/v1/enterprises/demo/openapi/"


class Enterprise:
    def __init__(self, case: str = "") -> None:
        self.case = case
        self.token = str(uuid4())
        self.request_id = str(uuid4())
        self.calls: list[str] = []
        self.batches: list[list[str]] = []
        self.windows: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.copilot.tencent.com" and request.url.scheme == "https"
        assert request.headers["Authorization"] == f"Bearer {self.token}"
        path = request.url.path.removeprefix(PREFIX)
        assert (request.method, path) in {
            ("GET", "members"),
            ("GET", "usage/quota-cycle"),
            ("POST", "usage/members/query"),
            ("POST", "usage/members/limit-query"),
        }
        self.calls.append(path)
        if self.case == "认证失败":
            return httpx.Response(401, json={"message": self.token, "requestId": self.token})
        if self.case == "重定向":
            return httpx.Response(302, headers={"Location": "https://example.invalid/"})
        if self.case == "初读重试" and len(self.calls) == 2:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if self.case == "查询失败" and path == "usage/members/query":
            return httpx.Response(403, json={"message": self.token})
        data: dict[str, object]
        if path == "members":
            page = int(request.url.params["pageNum"])
            ids = IDS[:200] if page == 1 else IDS[200:]
            if self.case == "换人" and len(self.calls) == 4:
                ids = [str(uuid4())]
            items: list[dict[str, object]] = [
                {"userId": uid, "userName": "虚构同名", "enabled": True} for uid in ids
            ]
            data = {
                "pageNum": page,
                "pageSize": 200,
                "totalCount": len(IDS),
                "items": items,
            }
            if self.case == "忽略邮箱":
                for item in items:
                    item["email"] = "ignored@example.com" if page == 1 else {"unexpected": True}
        elif path == "usage/quota-cycle":
            data = {
                "cycleMode": "default",
                "cycleType": "MONTHLY",
                "cycleStart": "2026-12-12T00:00:00+08:00",
                "cycleEnd": "2027-01-11T23:59:59+08:00",
                "nextCycleStart": "2027-01-12T00:00:00+08:00",
            }
            if self.case == "空周期":
                data.update(cycleStart="", cycleEnd="", nextCycleStart="")
        else:
            data = self.query(json.loads(request.content), path.endswith("/query"))
        return httpx.Response(200, json={"code": 0, "data": data, "requestId": self.request_id})

    def query(self, body: dict, usage: bool) -> dict:
        # E1 先截取输入，再统计该页有效 UUID。限额查询会为虚构 UUID 返回一行。
        size, number = body["pageSize"], body["pageNum"]
        self.batches.append(body["userIds"])
        selected = body["userIds"][(number - 1) * size : number * size]
        invalid = [uid for uid in selected if usage and uid not in IDS]
        days = 0
        if usage:
            self.windows.append((body["startTime"], body["endTime"]))
            start, end = (datetime.fromisoformat(t).date() for t in self.windows[-1])
            days = (end - start).days + 1
            if self.case == "对账差异" and days == 2:
                days += 1
        items = []
        for uid in selected:
            if uid in invalid:
                continue
            row = {"userId": uid, "userName": "", "cycleLimit": -1 if uid == IDS[0] else 17}
            if usage:
                if self.case == "缺项" and uid == IDS[1]:
                    continue
                row["totalUsed"] = 0 if uid == IDS[0] else days
            else:
                row.update(operator="虚构操作人", operatedAt="")
                if self.case == "限额冲突":
                    row["cycleLimit"] = 42
            if uid == IDS[0] and any(i not in IDS for i in selected):
                if usage and self.case == "混合用量变化":
                    row["totalUsed"] = 1
                if usage and self.case == "混合汇总限额变化":
                    row["cycleLimit"] = 42
                if not usage and self.case == "混合限额缺失":
                    del row["cycleLimit"]
                if not usage and self.case == "混合限额变化":
                    row["cycleLimit"] = 42
            items.append(row)
        return {
            "pageNum": number,
            "pageSize": size,
            "totalCount": len(items),
            "items": items,
            "invalidUserIds": invalid,
        }


@pytest.mark.parametrize(
    "case",
    [
        "正常",
        "忽略邮箱",
        "空周期",
        "换人",
        "认证失败",
        "重定向",
        "缺项",
        "对账差异",
        "错误地址",
        "初读重试",
        "查询失败",
        "限额冲突",
        "缺少凭据",
    ],
)
async def test_deployment_check(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = Enterprise(case)
    config = tmp_path / "test.env"
    url = BASE_URL if case != "错误地址" else BASE_URL + ".invalid"
    key = "" if case == "缺少凭据" else upstream.token
    config.write_text(f"baseUrl={url}\nenterpriseId=demo\napiKey={key}\n")
    code = await run(
        config, profile="e1-20261215", transport=httpx.MockTransport(upstream), clock=lambda: NOW
    )
    out, err = capsys.readouterr()
    assert "邮箱" not in out + err and "ignored@example.com" not in out + err
    assert all(
        text not in out + err for text in (upstream.token, "demo", "虚构同名", "虚构操作人", *IDS)
    )
    if case in {"错误地址", "缺少凭据"}:
        assert code == 1 and not upstream.calls
    elif case in {"认证失败", "重定向", "换人"}:
        assert code == 1 and upstream.calls == ["members"] * (4 if case == "换人" else 1)
    elif case == "查询失败":
        assert code == 1 and upstream.calls[4:] == ["usage/quota-cycle", "usage/members/query"]
    elif case in {"缺项", "对账差异", "限额冲突"}:
        assert code == 1 and "存在缺项或差异" in out
    else:
        assert code == 0 and "两路已知且一致=201/201" in out
        assert upstream.request_id in out
        assert "无效=1 缺失=0" in out and "虚构 UUID 返回限额行=True" in out
        assert "相邻之和与合并相等=201/201" in out and "明确零值=1" in out
        assert upstream.windows[0][1] == "2026-12-15T10:29:59+08:00"
        if case == "初读重试":
            assert "从首页重读" in out and upstream.calls.count("members") == 6
        elif case in {"正常", "忽略邮箱"}:
            assert upstream.windows[1:4] == [
                ("2026-12-11T00:00:00+08:00", "2026-12-11T23:59:59+08:00"),
                ("2026-12-12T00:00:00+08:00", "2026-12-12T23:59:59+08:00"),
                ("2026-12-11T00:00:00+08:00", "2026-12-12T23:59:59+08:00"),
            ]
        else:
            assert "空周期" in out


@pytest.mark.parametrize("bad_line", ['enterpriseId="unfinished', "apiKey='unfinished"])
async def test_malformed_config_never_sends_request(
    bad_line: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = Enterprise()
    config = tmp_path / "test.env"
    config.write_text(
        f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={upstream.token}\n{bad_line}\n"
    )
    code = await run(
        config, profile="e1-20261215", transport=httpx.MockTransport(upstream), clock=lambda: NOW
    )
    out, err = capsys.readouterr()
    assert not upstream.calls
    assert code == 1 and "配置" in out
    assert all(value not in out + err for value in (upstream.token, "unfinished", "demo"))


@pytest.mark.parametrize(
    "case", ["混合用量变化", "混合汇总限额变化", "混合限额缺失", "混合限额变化"]
)
async def test_mixed_sample_must_match_original_readings(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = Enterprise(case)
    config = tmp_path / "test.env"
    config.write_text(f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={upstream.token}\n")
    code = await run(
        config, profile="e1-20261215", transport=httpx.MockTransport(upstream), clock=lambda: NOW
    )
    assert upstream.windows[-1] == upstream.windows[1]
    assert upstream.batches[-2] == upstream.batches[-1]
    assert code == 1 and "样本核对通过" not in capsys.readouterr().out


@pytest.mark.parametrize("case", ["正常", "初读重试", "查询失败", "认证失败"])
async def test_member_id_never_printed_as_request_id(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = Enterprise(case)
    config = tmp_path / "test.env"
    config.write_text(f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={upstream.token}\n")

    def echo(request: httpx.Request) -> httpx.Response:
        response = upstream(request)
        body = response.json() if response.content else {}
        # 首页提前回显第二页成员，后续周期、查询、重试和错误也可能回显成员。
        body["requestId"] = IDS[-1] if len(upstream.calls) == 1 else IDS[0]
        return httpx.Response(response.status_code, json=body, headers={"Retry-After": "0"})

    code = await run(
        config, profile="e1-20261215", transport=httpx.MockTransport(echo), clock=lambda: NOW
    )
    out, err = capsys.readouterr()
    assert code == (1 if case in {"认证失败", "查询失败"} else 0)
    assert IDS[-1] not in out + err
    assert IDS[0] not in out + err


def test_help_without_system_timezone_database() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.check_codebuddy", "--help"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "PYTHONTZPATH": ""},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--profile" in result.stdout and "--limits-only" in result.stdout


async def test_daily_profile_is_opt_in() -> None:
    upstream = Enterprise()
    ids = list(map(UUID, IDS[:5]))
    day = TimeWindow(START, START + timedelta(days=1))
    async with httpx.AsyncClient(
        base_url=BASE_URL, transport=httpx.MockTransport(upstream)
    ) as http:
        token = SecretStr(upstream.token)
        default = CodeBuddyClient(http, "demo", token)
        baseline = UsageReader(default, end_inclusive=True, page_size=2, clock=lambda: NOW)
        partial = await baseline.usage(ids, day)
        assert partial.status == "partial" and partial.report.missing_ids == set(ids[2:])
        assert partial.report.items[ids[0]].cycle_limit.kind == "unknown"
        assert upstream.windows[0][0] == "2026-12-11T16:00:00+00:00"

        client = CodeBuddyClient(http, "demo", token, profile=PROFILES["e1-20261215"][0])
        with pytest.raises(ValueError, match="末秒"):
            UsageReader(client, end_inclusive=False)
        reader = UsageReader(client, end_inclusive=True, page_size=2, clock=lambda: NOW)
        for invalid in (
            TimeWindow(START + timedelta(seconds=1), day.end_exclusive),
            TimeWindow(START, START + timedelta(hours=12)),
        ):
            with pytest.raises(ValueError, match="日内"):
                await reader.usage(ids, invalid)
        assert len(upstream.calls) == 1
        complete = await reader.usage(ids, day)
        limits = await reader.limits(ids)
        assert complete.status == "complete" and not limits.missing_ids
        assert upstream.batches[1:] == [IDS[:2], IDS[2:4], IDS[4:5]] * 2
        for report in (complete.report, limits):
            assert report.items[ids[0]].cycle_limit.kind == "unlimited"


class LimitEnterprise(Enterprise):
    """两路顺序不同。第一人的 -1 与显式 null 在 E1 等价，缺字段和字符串均未知。"""

    def query(self, body: dict, usage: bool) -> dict:
        data = super().query(body, usage)
        if usage:
            return data
        rows = data["items"]
        for row in rows:
            if row["userId"] == IDS[0]:
                row.update(cycleLimit=None, operator=None, operatedAt=None)
                if self.case == "缺字段":
                    del row["cycleLimit"]
                if self.case == "异常":
                    row["cycleLimit"] = "-1"
            else:
                row.update(userName="虚构姓名", operatedAt="2026-12-13T08:30:00+08:00")
        if self.case == "截断":
            rows.pop()
        if self.case == "互换":
            rows[0]["cycleLimit"], rows[1]["cycleLimit"] = (
                rows[1]["cycleLimit"],
                rows[0]["cycleLimit"],
            )
        rows.reverse()
        return data


async def check_c4(
    upstream: Enterprise,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    members: str | None = None,
    profile: str = "e1-20261215",
    detail_date: str | None = None,
) -> tuple[int, str]:
    config = tmp_path / "test.env"
    config.write_text(f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={upstream.token}\n")
    path = tmp_path / "members.txt"
    if members is not None:
        path.write_text(members, encoding="utf-8")
    code = await run(
        config,
        profile=profile,
        limits_only=True,
        detail_date=detail_date,
        members_file=path if members is not None else None,
        transport=httpx.MockTransport(upstream),
        clock=lambda: NOW,
    )
    out, err = capsys.readouterr()
    hidden = (upstream.token, "demo", "虚构同名", "虚构姓名", "虚构操作人", "08:30:00", *IDS)
    assert all(text not in out + err for text in hidden)
    if members is not None:
        assert upstream.request_id not in out + err and "members" not in upstream.calls
    return code, out


async def test_c4_all_members_uses_only_current_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = LimitEnterprise()
    upstream.request_id = IDS[-1]
    code, out = await check_c4(upstream, tmp_path, capsys)
    assert code == 0 and "两路已知且一致=201/201" in out
    assert upstream.calls == ["members"] * 4 + [
        "usage/quota-cycle",
        "usage/members/query",
        "usage/members/limit-query",
    ]
    assert upstream.windows == [("2026-12-12T00:00:00+08:00", "2026-12-15T10:29:59+08:00")]
    assert upstream.batches == [IDS, IDS]
    assert "汇总 有限=200 显式null=0 整数-1=1" in out
    assert "独立限额 有限=200 显式null=1 整数-1=0" in out
    assert "姓名为空或缺失=1" in out and "有操作人=200 有操作时间=200" in out


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("正常", "两路已知且一致=2/2"),
        ("默认配置", "两路已知且一致=1/2"),
        ("互换", "两路已知且一致=0/2"),
        ("缺字段", "缺字段=1 异常=0"),
        ("异常", "缺字段=0 异常=1"),
        ("缺项", "缺失=1"),
        ("无效", "无效=1"),
        ("截断", "本页人数不足"),
        ("查询失败", "HTTP 403"),
        ("空周期", "无法核实当前周期"),
    ],
)
async def test_c4_authorized_list_only(
    case: str, expected: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = LimitEnterprise(case)
    ids = [IDS[1] if case != "无效" else str(uuid4()), IDS[0]]
    code, out = await check_c4(
        upstream,
        tmp_path,
        capsys,
        members="\n".join([*ids, ids[0]]),
        profile="utc-inclusive" if case == "默认配置" else "e1-20261215",
    )
    assert code == (0 if case == "正常" else 1)
    assert expected in out and ids[0] not in out
    if case == "空周期":
        assert upstream.calls == ["usage/quota-cycle"]
    elif case == "查询失败":
        assert upstream.calls == ["usage/quota-cycle", "usage/members/query"]
    else:
        assert upstream.batches == [ids, ids]


@pytest.mark.parametrize(
    ("members", "date"),
    [("", None), (f"{IDS[0]}\n无效内容", None), (IDS[0], "2026-12-12"), (None, "2026-12-12")],
)
async def test_c4_bad_scope_never_sends_requests(
    members: str | None, date: str | None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upstream = LimitEnterprise()
    code, out = await check_c4(upstream, tmp_path, capsys, members=members, detail_date=date)
    assert code == 1 and not upstream.calls and "无效内容" not in out
