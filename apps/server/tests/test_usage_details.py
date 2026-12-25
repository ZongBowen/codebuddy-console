"""C3 V2 明细及部署命令。只使用模拟上游、虚构成员和固定时钟。"""

import json
from collections import deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.usage import SHANGHAI, ReadProfile, TimeWindow
from app.usage.details import MAX_PAGES_PER_BATCH, read_details
from scripts.check_codebuddy import PROFILES, run

pytestmark = pytest.mark.anyio
E1 = PROFILES["e1-20261215"][0]
A, B, C, D = USERS = tuple(UUID(int=i, version=4) for i in range(1, 5))
DAY = timedelta(days=1)
START = datetime(2026, 12, 17, tzinfo=SHANGHAI)
WINDOW = TimeWindow(START, START + DAY)
PREFIX = "/api/v1/enterprises/demo/openapi/usage/members/"
CURSOR = "opaque+/=cursor"
type Row = dict[str, object]


def event(uid: UUID = A, amount: object = 1, **changes: object) -> Row:
    return {
        "principalType": "user",
        "userId": str(uid),
        "usageTime": "2026-12-17 00:00:00",
        "creditConsumed": amount,
        "userName": "虚构成员",
        "requestId": "行内请求号",
        "recordId": "重复记录",
    } | changes


def page(*items: Row, **changes: object) -> httpx.Response:
    data: Row = {"pageNum": 1, "pageSize": 1000, "totalCount": len(items), "items": items}
    return httpx.Response(200, json={"code": 0, "data": data | changes, "requestId": str(A)})


class Remote:
    def __init__(self) -> None:
        self.token = uuid4().hex
        self.now = START + 2 * DAY
        self.advance = timedelta()
        self.queue: deque[httpx.Response | httpx.TimeoutException] = deque()
        self.calls: list[tuple[str, dict]] = []

    def clock(self) -> datetime:
        return self.now

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and not request.url.params
        assert request.url.host == "api.copilot.tencent.com"
        assert request.headers["Authorization"] == f"Bearer {self.token}"
        path = request.url.path.removeprefix(PREFIX)
        assert path in {"detail", "query"}
        body = json.loads(request.content)
        assert body["userIds"]
        if path == "detail":
            assert body.keys() == {"version", "userIds", "timeRange", "pageSize", "pageToken"}
            assert body["version"] == 2
        self.calls.append((path, body))
        self.now += self.advance
        response = self.queue.popleft()
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def remote() -> Remote:
    return Remote()


@pytest.fixture
async def client(remote: Remote) -> AsyncIterator[CodeBuddyClient]:
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        yield CodeBuddyClient(http, "demo", SecretStr(remote.token), profile=E1)
    assert not remote.queue


async def test_segments_batches_and_cursor_reset(
    client: CodeBuddyClient, remote: Remote, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.usage.details.MAX_PAGES_PER_BATCH", 2)
    # 时长不足 31 天，但触及第 32 个日期。UTC 输入须先换算北京时间。
    start = START - 31 * DAY + timedelta(hours=23, minutes=59)
    window = TimeWindow(start.astimezone(UTC), (START + timedelta(minutes=1)).astimezone(UTC))
    for _ in range(4):
        remote.queue.extend([page(nextPageToken=CURSOR), page()])
    result = await read_details(client, [A, B, A, C], window, batch_size=2, clock=remote.clock)
    assert result.targets == (A, B, C) and result.totals() == {}
    assert result.page_counts == [0] * 8
    for index, (path, body) in enumerate(remote.calls):
        assert path == "detail" and body["pageSize"] == 1000
        assert body["userIds"] == ([str(A), str(B)] if index % 4 < 2 else [str(C)])
        assert body["pageToken"] == ("", CURSOR)[index % 2]
        assert body["timeRange"] == (
            {"startTime": "2026-11-16T23:59:00+08:00", "endTime": "2026-12-16T23:59:59+08:00"}
            if index < 4
            else {"startTime": "2026-12-17T00:00:00+08:00", "endTime": "2026-12-17T00:00:59+08:00"}
        )


async def test_each_31_day_segment_rechecks_its_own_rolling_start(
    client: CodeBuddyClient, remote: Remote
) -> None:
    remote.now = datetime(2026, 12, 16, 15, 59, 58, tzinfo=UTC)
    remote.advance = timedelta(seconds=3)
    remote.queue.extend([page(), page()])
    start = datetime(2026, 9, 18, tzinfo=SHANGHAI)
    end = datetime(2026, 10, 20, tzinfo=SHANGHAI)
    result = await read_details(client, [A], TimeWindow(start, end), clock=remote.clock)
    assert not result.events
    assert len(remote.calls) == 2


async def test_empty_and_bad_ranges_never_send(client: CodeBuddyClient, remote: Remote) -> None:
    assert not (await read_details(client, [], WINDOW, clock=remote.clock)).events
    for size in (0, 1001):
        with pytest.raises(ValueError):
            await read_details(client, [A], WINDOW, page_size=size, clock=remote.clock)
    for window in (
        TimeWindow(START + timedelta(seconds=1), START + DAY),
        TimeWindow(START, START + timedelta(seconds=59)),
    ):
        with pytest.raises(ValueError, match="整分钟"):
            await read_details(client, [A], window, clock=remote.clock)
    with pytest.raises(CodeBuddyError, match="尚未结束"):
        await read_details(client, [A], TimeWindow(START, START + 3 * DAY), clock=remote.clock)
    assert not remote.calls


async def test_detail_page_rejects_bad_inputs_before_http(
    client: CodeBuddyClient, remote: Remote
) -> None:
    minute = timedelta(minutes=1)
    second = timedelta(seconds=1)
    first = START - 31 * DAY
    for ids, size in (((), 1000), ((A,), 0), ((A,), 1001)):
        with pytest.raises(ValueError, match="成员或页大小"):
            await client.detail_page(ids, WINDOW, size, "", clock=remote.clock)
    for window in (TimeWindow(first + second, START), TimeWindow(first, START - second)):
        with pytest.raises(ValueError, match="整分钟"):
            await client.detail_page((A,), window, 1000, "", clock=remote.clock)
    # 从首日 23:59 开始时，实际时长不足 31 天，仍触及第 32 个日期。
    for start in (first, first + DAY - minute):
        with pytest.raises(ValueError, match="31 个日期"):
            await client.detail_page(
                (A,), TimeWindow(start, START + minute), 1000, "", clock=remote.clock
            )
    assert not remote.calls


async def test_detail_page_allows_exactly_31_dates(client: CodeBuddyClient, remote: Remote) -> None:
    remote.queue.append(page())
    window = TimeWindow(START - 31 * DAY, START)
    await client.detail_page((A,), window, 1000, "", clock=remote.clock)
    assert len(remote.calls) == 1
    assert remote.calls[0][1]["timeRange"] == {
        "startTime": "2026-11-16T00:00:00+08:00",
        "endTime": "2026-12-16T23:59:59+08:00",
    }


async def test_member_batch_size_independent_of_sample_size(
    client: CodeBuddyClient, remote: Remote
) -> None:
    ids = [UUID(int=n) for n in range(1, 293)]
    remote.queue.extend([page(), page(), page()])
    await read_details(client, ids, WINDOW, clock=remote.clock)
    await read_details(client, ids, WINDOW, batch_size=5000, clock=remote.clock)
    assert [len(body["userIds"]) for _, body in remote.calls] == [200, 92, 292]


async def test_full_days_and_absent_daily_readings(client: CodeBuddyClient, remote: Remote) -> None:
    first = START - 31 * DAY
    remote.queue.extend(
        [
            page(event(A, 0, usageTime="2026-11-16 00:00:00")),
            page(event(B, 1)),
        ]
    )
    result = await read_details(client, [A, B], TimeWindow(first, START + DAY), clock=remote.clock)
    assert [body["timeRange"] for _, body in remote.calls] == [
        {"startTime": "2026-11-16T00:00:00+08:00", "endTime": "2026-12-16T23:59:59+08:00"},
        {"startTime": "2026-12-17T00:00:00+08:00", "endTime": "2026-12-17T23:59:59+08:00"},
    ]
    # 保留明确的零消耗行，其他成员或相邻日期没有事件时不生成占位行。
    assert [(e.user_id, e.usage_time.utc, e.credit_consumed) for e in result.events] == [
        (A, first, 0),
        (B, START, 1),
    ]


@pytest.mark.parametrize("stage", ["首批", "翻页", "换批", "退避"])
async def test_rolling_start_checked_on_every_attempt(
    client: CodeBuddyClient, remote: Remote, stage: str
) -> None:
    remote.now = START + 90 * DAY
    remote.advance = timedelta(microseconds=1)
    if stage == "首批":
        remote.now += remote.advance
    elif stage == "翻页":
        remote.queue.append(page(nextPageToken=CURSOR))
    elif stage == "换批":
        remote.queue.append(page())
    else:
        remote.queue.append(httpx.Response(429, headers={"Retry-After": "0"}))
    with pytest.raises(CodeBuddyError, match="90 天"):
        await read_details(client, [A, B], WINDOW, batch_size=1, clock=remote.clock)
    assert len(remote.calls) == (0 if stage == "首批" else 1)


async def test_short_app_page_and_member_sources(client: CodeBuddyClient, remote: Remote) -> None:
    app = {"principalType": "app", "creditConsumed": 50}
    fixed = event(amount=1000, appName="应用", consumptionType="craft")
    extra = event(amount=200, packageId="加量包", consumptionType="custom")
    remote.queue.extend(
        [
            page(app, nextPageToken=CURSOR),
            page(fixed, extra, event(B, 0, packageId=None), event(B, 0, packageId="")),
        ]
    )
    result = await read_details(client, USERS, WINDOW, clock=remote.clock)
    assert result.page_counts == [1, 4] and len(result.events) == 4
    assert result.totals() == {A: Decimal(1200), B: Decimal(0)}
    first, second, third, fourth = result.events
    assert "package_id" not in first.model_fields_set
    assert second.package_id == "加量包" and fourth.package_id == ""
    assert third.package_id is None and "package_id" in third.model_fields_set
    assert remote.calls[1][1]["pageToken"] == CURSOR


async def test_identical_rows_and_exact_decimal(client: CodeBuddyClient, remote: Remote) -> None:
    row = event(amount=1e-32)
    remote.queue.extend(
        [page(event(), row, nextPageToken=CURSOR), page(row, event(B, 0.12), nextPageToken="")]
    )
    result = await read_details(client, USERS, WINDOW, clock=remote.clock)
    assert result.events[1] == result.events[2]
    assert result.totals() == {A: Decimal("1.00000000000000000000000000000002"), B: Decimal("0.12")}
    assert result.events[0].request_id == "行内请求号"
    assert result.events[0].usage_time.raw == "2026-12-17 00:00:00"
    assert result.events[0].usage_time.utc == datetime(2026, 12, 16, 16, tzinfo=UTC)


async def test_midnight_minute_ownership(client: CodeBuddyClient, remote: Remote) -> None:
    early = event(usageTime="2026-12-16 23:59:59")
    late = event(usageTime="2026-12-17 00:00:00")
    left = START - timedelta(minutes=1)
    right = START + timedelta(minutes=1)
    remote.queue.extend([page(early, early), page(late), page(early, early, late), page(late)])
    before = await read_details(client, [A], TimeWindow(left, START), clock=remote.clock)
    after = await read_details(client, [A], TimeWindow(START, right), clock=remote.clock)
    whole = await read_details(client, [A], TimeWindow(left, right), clock=remote.clock)
    assert before.events + after.events == whole.events
    assert before.totals() == {A: 2} and after.totals() == {A: 1}
    assert remote.calls[0][1]["timeRange"]["endTime"] == "2026-12-16T23:59:59+08:00"
    # 即使合并查询包含该事件，返回到相邻窗口仍须失败。
    with pytest.raises(CodeBuddyError, match="时间超出"):
        await read_details(client, [A], TimeWindow(left, START), clock=remote.clock)


@pytest.mark.parametrize("profile", [ReadProfile(), ReadProfile(daily_zone=SHANGHAI)])
async def test_missing_cursor_and_local_time_only_for_e1(
    remote: Remote, profile: ReadProfile
) -> None:
    row = event(usageTime="2026-12-16T16:00:00Z")
    remote.queue.extend([page(), page(event(), nextPageToken=""), page(row, nextPageToken="")])
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        client = CodeBuddyClient(http, "demo", SecretStr(remote.token), profile=profile)
        with pytest.raises(CodeBuddyError, match="缺少游标"):
            await read_details(client, [A], WINDOW, clock=remote.clock)
        with pytest.raises(CodeBuddyError, match="字段无效"):
            await read_details(client, [A], WINDOW, clock=remote.clock)
        result = await read_details(client, [A], WINDOW, clock=remote.clock)
        assert result.totals() == {A: 1}


@pytest.mark.parametrize(
    "fields",
    [
        {"nextPageToken": None},
        {"nextPageToken": False},
        {"nextPageToken": "  "},
        {"pageSize": True},
        {"pageSize": 1},
        {"totalCount": "0"},
        {"totalCount": 1},
        {"items": None},
        {"invalidUserIds": [str(A)]},
    ],
)
async def test_invalid_page(client: CodeBuddyClient, remote: Remote, fields: Row) -> None:
    remote.queue.append(page(**fields))
    with pytest.raises(CodeBuddyError):
        await read_details(client, [A], WINDOW, clock=remote.clock)


async def test_full_page_and_cycle(client: CodeBuddyClient, remote: Remote) -> None:
    remote.queue.extend(
        [
            page(event(), pageSize=1),
            page(event(), event(), pageSize=1, nextPageToken=""),
            page(event(), pageSize=1, nextPageToken=""),
            page(nextPageToken=CURSOR),
            page(nextPageToken="second"),
            page(nextPageToken=CURSOR),
        ]
    )
    for message in ("缺少游标", "计数"):
        with pytest.raises(CodeBuddyError, match=message):
            await read_details(client, [A], WINDOW, page_size=1, clock=remote.clock)
    result = await read_details(client, [A], WINDOW, page_size=1, clock=remote.clock)
    assert result.totals() == {A: 1}
    with pytest.raises(CodeBuddyError, match="游标循环"):
        await read_details(client, [A], WINDOW, clock=remote.clock)


@pytest.mark.parametrize("key", ["userId", "usageTime", "creditConsumed", "principalType"])
async def test_missing_event_field(client: CodeBuddyClient, remote: Remote, key: str) -> None:
    row = event()
    del row[key]
    remote.queue.append(page(row))
    with pytest.raises(CodeBuddyError, match="字段无效"):
        await read_details(client, [A], WINDOW, clock=remote.clock)


@pytest.mark.parametrize("key", ["pageSize", "totalCount", "items"])
async def test_missing_page_field(client: CodeBuddyClient, remote: Remote, key: str) -> None:
    body = page().json()
    del body["data"][key]
    remote.queue.append(httpx.Response(200, json=body))
    with pytest.raises(CodeBuddyError, match="字段无效"):
        await read_details(client, [A], WINDOW, clock=remote.clock)


@pytest.mark.parametrize(
    "changes",
    [
        {"principalType": "unknown"},
        {"userId": str(B)},
        {"userId": "bad-id"},
        {"creditConsumed": "0"},
        {"creditConsumed": True},
        {"creditConsumed": -1},
        {"creditConsumed": None},
        {"usageTime": 123456},
        {"usageTime": "2026-12-17"},
        {"usageTime": "2026-12-17 00:00:00.1"},
        {"usageTime": "2026-12-17T00:00:00+07:60"},
        {"usageTime": "2026-02-30 00:00:00"},
        {"usageTime": "2026-12-18 00:00:00"},
        {"usageTime": "2026-12-16 23:59:59"},
    ],
)
async def test_bad_event_fails_whole_read(
    client: CodeBuddyClient, remote: Remote, changes: Row
) -> None:
    remote.queue.extend([page(event(), nextPageToken=CURSOR), page(event() | changes)])
    with pytest.raises(CodeBuddyError) as exc:
        await read_details(client, [A, B], WINDOW, batch_size=1, clock=remote.clock)
    assert "虚构成员" not in str(exc.value) and CURSOR not in str(exc.value)
    assert len(remote.calls) == 2


async def test_timeout_retries_same_cursor_once(
    client: CodeBuddyClient, remote: Remote, monkeypatch: pytest.MonkeyPatch
) -> None:
    delays = []

    async def wait(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr("app.integrations.codebuddy.client.asyncio.sleep", wait)
    remote.queue.extend(
        [
            page(nextPageToken=CURSOR),
            httpx.ReadTimeout(remote.token),
            httpx.ReadTimeout(remote.token),
        ]
    )
    with pytest.raises(CodeBuddyError, match="超时") as exc:
        await read_details(client, [A], WINDOW, clock=remote.clock)
    assert remote.token not in str(exc.value)
    assert delays == [1] and remote.calls[1] == remote.calls[2]


def summary(*values: object, **changes: object) -> httpx.Response:
    items: list[Row] = [
        {"userId": str(uid), "totalUsed": value} for uid, value in zip(USERS, values, strict=False)
    ]
    return page(*items, pageSize=500, **changes)


async def deploy(
    remote: Remote,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    day: str | None = "2026-12-17",
    members: str | None = "\n".join(map(str, (*USERS, A))),
    profile: str = "e1-20261215",
) -> tuple[int, str]:
    config = tmp_path / "test.env"
    config.write_text(f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={remote.token}\n")
    path = tmp_path / "members.txt"
    if members is not None:
        path.write_text(members, encoding="utf-8", newline="")
    code = await run(
        config,
        profile=profile,
        detail_date=day,
        members_file=path if members is not None else None,
        transport=httpx.MockTransport(remote),
        clock=remote.clock,
    )
    out, err = capsys.readouterr()
    hidden = (remote.token, "demo", "虚构成员", "行内请求号", "重复记录", CURSOR, *map(str, USERS))
    assert all(text not in out + err for text in hidden)
    assert not remote.queue
    return code, out


@pytest.mark.parametrize(
    "options",
    [
        {"members": None},
        {"members": ""},
        {"members": f"{A}\ninvalid"},
        {"day": None},
        {"day": "2026-12-19"},
        {"day": "2026-12-20"},
        {"day": "2026-09-19"},
        {"day": "2026-11-31"},
        {"day": "20261217"},
        {"profile": "utc-inclusive"},
    ],
)
async def test_bad_detail_scope_never_falls_back(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str], options: dict
) -> None:
    code, out = await deploy(remote, tmp_path, capsys, **options)
    assert code == 1 and not remote.calls and "样本核对通过" not in out


@pytest.mark.parametrize(
    "bad",
    [
        "12_45678-1234-4000-8000-123456789012",
        "+2345678-1234-4000-8000-123456789012",
        "１２３４５６７８-1234-4000-8000-123456789012",
        "1234567-81234-4000-8000-123456789012",
        "12345678123440008000123456789012",
        "虚构错误内容",
        "",
        " \t ",
    ],
)
async def test_invalid_member_line_stops_entire_check(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    code, out = await deploy(remote, tmp_path, capsys, members=f"{A}\n{B}\n{bad}\n")
    assert code == 1 and not remote.calls
    assert "授权名单第 3 行为空或 UUID 格式无效" in out
    assert not bad or bad not in out
    assert "01245678-1234-4000-8000-123456789012" not in out


async def test_blank_line_in_middle_is_not_skipped(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = await deploy(remote, tmp_path, capsys, members=f"{A}\n \t \n{B}\n")
    assert code == 1 and not remote.calls and "授权名单第 2 行" in out


async def test_valid_member_case_spacing_and_terminal_newline(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    uid = "abcdef01-1234-4000-8000-123456789012"
    remote.queue.extend([page(pageSize=200), page({"userId": uid, "totalUsed": 0}, pageSize=500)])
    code, out = await deploy(remote, tmp_path, capsys, members=f" {uid.upper()} \r\n{uid}\r\n")
    assert code == 0 and uid not in out.lower()
    assert [body["userIds"] for _, body in remote.calls] == [[uid], [uid]]


async def test_valid_final_page_at_limit_is_counted(
    client: CodeBuddyClient, remote: Remote
) -> None:
    remote.queue.extend(page(nextPageToken=str(i)) for i in range(MAX_PAGES_PER_BATCH - 1))
    remote.queue.append(page(event(), nextPageToken=""))
    result = await read_details(client, [A], WINDOW, clock=remote.clock)
    assert len(remote.calls) == len(result.page_counts) == MAX_PAGES_PER_BATCH
    assert result.totals() == {A: 1}


@pytest.mark.parametrize("has_event", [False, True])
async def test_new_cursors_at_limit_abort_without_summary(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str], has_event: bool
) -> None:
    for index in range(MAX_PAGES_PER_BATCH):
        rows = [event()] if has_event and index == 0 else []
        remote.queue.append(page(*rows, pageSize=200, nextPageToken=f"{CURSOR}{index}"))
    code, out = await deploy(remote, tmp_path, capsys)
    assert code == 1 and "页上限仍有下一页" in out
    assert [path for path, _ in remote.calls] == ["detail"] * MAX_PAGES_PER_BATCH
    assert "一致=0 差异=0 无法核实=4" in out and "成员行数" not in out


async def test_cancelling_differences_pass_and_remain_visible(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    remote.queue.extend(
        [
            page(event(A, 6.25), pageSize=200, nextPageToken=CURSOR),
            page(event(A, 6.25), event(C, 7.25), event(D, 0.25), pageSize=200),
            summary(12.49, 0, 7.26, 0.25),
        ]
    )
    code, out = await deploy(remote, tmp_path, capsys)
    assert code == 0 and "样本核对通过" in out
    assert "目标=4 一致=2 差异=2 无法核实=0" in out
    assert "明细偏高=1 偏低=1 净差额=+0.00 绝对差额合计=0.02 最大个人绝对差额=0.01" in out
    assert "明细页数=2 返回行数=4 成员行数=4" in out
    assert [path for path, _ in remote.calls] == ["detail", "detail", "query"]
    for path, body in remote.calls:
        assert body["userIds"] == list(map(str, USERS))
        window = body["timeRange"] if path == "detail" else body
        assert window["startTime"] == "2026-12-17T00:00:00+08:00"
        assert window["endTime"] == "2026-12-17T23:59:59+08:00"


@pytest.mark.parametrize(
    ("rows", "value", "expected"),
    [
        ([], 0, "一致=1 差异=0 无法核实=0"),
        ([event(A, 0)], 0, "一致=1 差异=0 无法核实=0"),
        ([event(A, 0)], 1, "偏低=1 净差额=-1"),
        ([event(A, 1.009)], 1, "净差额=+0.009"),
        ([event(), event(A, 1e-32)], 1, "净差额=+0.00000000000000000000000000000001"),
    ],
)
async def test_original_amounts_without_rounding(
    remote: Remote,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    rows: list[Row],
    value: int,
    expected: str,
) -> None:
    remote.queue.extend([page(*rows, pageSize=200), summary(value)])
    code, out = await deploy(remote, tmp_path, capsys, members=str(A))
    assert code == 0 and expected in out


@pytest.mark.parametrize(
    ("last", "reason"),
    [
        (summary(1, 0, 1), "汇总缺失或无效"),
        (summary(1, 0, 1, None), "汇总缺失或无效"),
        (summary(1, 0, 1, "0"), "汇总缺失或无效"),
        (summary(1, 0, 1, 0.01), "无事件且汇总非零"),
        (summary(1, 0, 1, invalidUserIds=[str(D)]), "无效成员"),
    ],
)
async def test_one_unverifiable_member_fails_even_with_other_matches(
    remote: Remote,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    last: httpx.Response,
    reason: str,
) -> None:
    app: Row = {"principalType": "app", "userId": str(D), "creditConsumed": 5}
    remote.queue.extend([page(event(), event(C), app, pageSize=200), last])
    code, out = await deploy(remote, tmp_path, capsys)
    assert code == 1 and "样本核对通过" not in out
    assert "目标=4 一致=3 差异=0 无法核实=1" in out and reason in out


@pytest.mark.parametrize("case", ["业务码", "主体缺失", "末页", "汇总中断", "汇总截断"])
async def test_incomplete_read_never_certifies_zero(
    remote: Remote, tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    failed = httpx.Response(403, json={"requestId": str(B), "message": remote.token})
    if case == "业务码":
        remote.queue.append(httpx.Response(200, json={"code": 1, "message": remote.token}))
    elif case == "主体缺失":
        remote.queue.append(page({"userId": str(A)}, pageSize=200))
    elif case == "末页":
        remote.queue.extend([page(event(), pageSize=200, nextPageToken=CURSOR), failed])
    else:
        remote.queue.extend(
            [page(pageSize=200), failed if case == "汇总中断" else summary(0, 0, 0, totalCount=4)]
        )
    code, out = await deploy(remote, tmp_path, capsys)
    assert code == 1 and "目标=4 一致=0 差异=0 无法核实=4" in out
    assert "样本核对通过" not in out
