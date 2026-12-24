"""M0-05 和 M2-00 部署端只读联调。仅在已授权的标准服务环境显式运行。"""

import argparse
import asyncio
import logging
import re
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.enterprise import enterprise_client
from app.integrations.codebuddy.usage import SHANGHAI, ReadProfile, TimeWindow
from app.usage.details import read_details
from app.usage.reader import MemberReport, UsageReader, UsageResult, exact_sum

DAY = timedelta(days=1)
MEMBER_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.ASCII | re.IGNORECASE)
PROFILES = {
    "utc-exclusive": (ReadProfile(name="utc-exclusive"), False),
    "utc-inclusive": (ReadProfile(name="utc-inclusive"), True),
    "e1-20261215": (
        ReadProfile(
            daily_zone=SHANGHAI,
            batch_per_page=True,
            legacy_unlimited=True,
            e1_details=True,
            name="e1-20261215",
        ),
        True,
    ),
}


class CheckOutput:
    """每次联调独立收集不可输出的成员标识，统一过滤请求号。"""

    def __init__(self) -> None:
        self.excluded: set[UUID] = set()
        self.directory_verified = False

    def request_id(self, value: str | None) -> str:
        if not self.directory_verified or not value:
            return "—"
        try:
            parsed = UUID(value)
        except ValueError:
            return "—"
        if parsed.version != 4 or str(parsed) != value or parsed in self.excluded:
            return "—"
        return value

    def summarize(self, label: str, report: MemberReport) -> None:
        refs = [self.request_id(rid) for batch in report.batches for rid in batch.request_ids]
        print(
            f"{label} 返回={len(report.items)}/{len(report.targets)} "
            f"无效={len(report.invalid_ids)} 缺失={len(report.missing_ids)} 请求={' '.join(refs)}"
        )
        for batch in report.batches:
            if batch.error:
                raise CodeBuddyError(batch.error, batch.request_ids[-1])


async def directory(
    client: CodeBuddyClient, scan: int, output: CheckOutput
) -> tuple[set[UUID], list[str | None]]:
    ids: set[UUID] = set()
    refs: list[str | None] = []
    names: Counter[str] = Counter()
    disabled = missing_joined = 0
    total = None
    number = 1
    while True:
        page, rid = await client.members(number)
        print(f"C1 第{scan}轮 第{number}页 {len(page.items)}/{page.total_count}")
        refs.append(rid)
        if total is not None and total != page.total_count:
            raise CodeBuddyError("目录总数变化", rid)
        total = page.total_count
        for row in page.items:
            if row.user_id in ids:
                raise CodeBuddyError("目录 UUID 重复", rid)
            ids.add(row.user_id)
            output.excluded.add(row.user_id)
            if row.user_name:
                names[row.user_name] += 1
            disabled += not row.enabled
            missing_joined += row.joined_at is None
        if len(ids) == total:
            break
        number += 1
    duplicates = sum(n > 1 for n in names.values())
    print(f"C1 同名组={duplicates} 禁用={disabled} 无加入时间={missing_joined}")
    return ids, refs


async def check(
    client: CodeBuddyClient,
    output: CheckOutput,
    *,
    end_inclusive: bool,
    clock: Callable[[], datetime],
) -> bool:
    try:
        first, initial_refs = await directory(client, 1, output)
    except CodeBuddyError as error:
        if error.retry_after is None:
            raise
        print(f"C1 {error}，按退避提示从首页重读 请求={output.request_id(error.request_id)}")
        await asyncio.sleep(error.retry_after)
        first, initial_refs = await directory(client, 1, output)
    second, recheck_refs = await directory(client, 2, output)
    if first != second:
        raise CodeBuddyError("两轮目录 UUID 集合不同")
    # 首页的请求号也可能是后续页的成员 UUID。
    output.directory_verified = True
    for scan, refs in enumerate((initial_refs, recheck_refs), start=1):
        print(f"C1 第{scan}轮各页请求={' '.join(output.request_id(rid) for rid in refs)}")
    ids = sorted(first)
    reader = UsageReader(client, end_inclusive=end_inclusive, clock=clock)
    cycle = await reader.cycle()
    data = cycle.data
    print(
        f"C2 {data.cycle_mode} 起点={data.cycle_start} 末秒={data.cycle_end} "
        f"下期={data.next_cycle_start} {output.request_id(cycle.request_id)}"
    )
    now = cycle.observed_at.replace(microsecond=0)
    today = now.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0)
    if cycle.window:
        start = cycle.window.start.astimezone(SHANGHAI)
        if not start < now < cycle.window.end_exclusive:
            raise CodeBuddyError("当前周期与本地截点无法组成有效窗口")
    else:
        start = today - DAY
        print("C2 空周期，改用自定义窗口")
    if not ids:
        raise CodeBuddyError("空目录，无法验证成员用量及限额")

    current = await reader.usage(ids, TimeWindow(start, now + DAY))
    output.summarize("C3 当前段", current.report)
    cutoff = current.window.end_exclusive
    print(f"C2 请求终点包含={end_inclusive} 本地排他截点={cutoff.isoformat()}")
    print(f"C3 明确零值={sum(v == 0 for v in current.verified.values())}")
    limits = await reader.limits(ids)
    output.summarize("C4 限额", limits)
    kinds = Counter(item.cycle_limit.kind for item in limits.items.values())
    operators = sum(bool(item.operator) for item in limits.items.values())
    times = sum(bool(item.operated_at) for item in limits.items.values())
    matched = sum(
        item.cycle_limit.kind != "unknown"
        and uid in current.report.items
        and item.cycle_limit == current.report.items[uid].cycle_limit
        for uid, item in limits.items.items()
    )
    print(
        f"C4 有限={kinds['limited']} 不限量={kinds['unlimited']} 未知={kinds['unknown']} "
        f"有操作人={operators} 有操作时间={times} 两路已知且一致={matched}/{len(ids)}"
    )

    # 用已结束的窗口比较，不受当天用量变化影响。
    boundary = min(start, today - DAY)
    print(f"C2 整日分界={boundary.isoformat()}")
    previous = await reader.usage(ids, TimeWindow(boundary - DAY, boundary))
    output.summarize("C3 分界前一日", previous.report)
    following = await reader.usage(ids, TimeWindow(boundary, boundary + DAY))
    output.summarize("C3 分界后一日", following.report)
    combined = await reader.usage(ids, TimeWindow(boundary - DAY, boundary + DAY))
    output.summarize("C3 合并", combined.report)
    left, right, whole = previous.verified, following.verified, combined.verified
    common = left.keys() & right.keys() & whole.keys()
    # 比较上游原始数值，不能先舍入到显示精度或把缺失值当零。
    equal = sum(Fraction(left[i]) + Fraction(right[i]) == whole[i] for i in common)
    print(f"C2 相邻之和与合并相等={equal}/{len(ids)}，终点语义仍需独立边界事件")

    # 虚构 UUID 只参与反例，不把限额接口返回的占位行当作成员资格。
    member, fake = ids[0], uuid4()
    output.excluded.add(fake)
    sample = [member, fake]
    probe = await reader.usage(sample, previous.window)
    output.summarize("C3 无效样本", probe.report)
    limit_probe = await reader.limits(sample)
    output.summarize("C4 无效样本", limit_probe)
    print(f"C4 虚构 UUID 返回限额行={fake in limit_probe.items}")
    usage_matches = member in left and probe.verified.get(member) == left[member]
    baseline = limits.items.get(member)
    limits_match = (
        baseline is not None
        and baseline.cycle_limit.kind != "unknown"
        and all(
            member in report.items and report.items[member].cycle_limit == baseline.cycle_limit
            for report in (probe.report, limit_probe)
        )
    )
    print(f"混合样本 在册用量一致={usage_matches} 两路限额已知且一致={limits_match}")
    return (
        matched == equal == len(ids)
        and current.status == "complete"
        and probe.report.invalid_ids == {fake}
        and usage_matches
        and limits_match
        and not limit_probe.missing_ids
    )


def read_authorized_members(path: Path) -> tuple[UUID, ...]:
    targets: dict[UUID, None] = {}
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, start=1):
            value = line.strip()
            # UUID() 也能接受含下划线的数字，先核对原文，避免改变授权目标。
            if not MEMBER_UUID.fullmatch(value):
                raise CodeBuddyError(f"授权名单第 {number} 行为空或 UUID 格式无效")
            targets[UUID(value)] = None
    if not targets:
        raise CodeBuddyError("授权名单为空")
    return tuple(targets)


async def check_details(
    client: CodeBuddyClient,
    day: str,
    members_file: Path,
    clock: Callable[[], datetime],
) -> bool:
    # 明细模式只访问授权名单，不读全员目录，也不公开任何请求号。
    selected = date.fromisoformat(day)
    if not client.profile.e1_details or selected.isoformat() != day:
        raise ValueError
    start = datetime.combine(selected, time.min, SHANGHAI)
    window = TimeWindow(start, start + DAY)
    targets = read_authorized_members(members_file)
    try:
        details = await read_details(client, targets, window, page_size=200, clock=clock)
        print(
            f"C3 明细页数={len(details.page_counts)} 返回行数={sum(details.page_counts)} "
            f"成员行数={len(details.events)}"
        )
        summary = await UsageReader(client, end_inclusive=True, clock=clock).usage(targets, window)
        if summary.window != window:
            raise CodeBuddyError("汇总与明细区间不符")
    except CodeBuddyError:
        print(f"C3 目标={len(targets)} 一致=0 差异=0 无法核实={len(targets)}")
        raise
    return summarize_details(details.totals(), summary)


def summarize_details(totals: dict[UUID, Decimal], summary: UsageResult) -> bool:
    """按同一历史整日逐人核实，输出无身份信息的差额统计。"""
    report = summary.report
    targets = report.targets
    failures: dict[UUID, str] = {}
    for batch in report.batches:
        if batch.error:
            failures.update(dict.fromkeys(batch.user_ids, batch.error))
    readings = summary.verified
    differences: list[Decimal] = []
    reasons: Counter[str] = Counter()
    matched = 0
    for uid in targets:
        if uid in failures:
            reasons[failures[uid]] += 1
        elif uid in report.invalid_ids:
            reasons["无效成员"] += 1
        elif uid not in readings:
            reasons["汇总缺失或无效"] += 1
        elif uid not in totals:
            if readings[uid] == 0:
                matched += 1
            else:
                reasons["无事件且汇总非零"] += 1
        else:
            delta = exact_sum((totals[uid], readings[uid].copy_negate()))
            if delta:
                differences.append(delta)
            else:
                matched += 1

    print(
        f"C3 目标={len(targets)} 一致={matched} 差异={len(differences)} 无法核实={reasons.total()}"
    )
    if differences:
        absolute = [value.copy_abs() for value in differences]
        higher = sum(value > 0 for value in differences)
        print(
            f"明细偏高={higher} 偏低={len(differences) - higher} "
            f"净差额={exact_sum(differences):+f} 绝对差额合计={exact_sum(absolute):f} "
            f"最大个人绝对差额={max(absolute):f} Credits"
        )
    for reason, count in reasons.items():
        print(f"无法核实 {reason}={count}")
    return not reasons


async def run(
    config: Path,
    *,
    profile: str,
    detail_date: str | None = None,
    members_file: Path | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    output = CheckOutput()
    try:
        if profile not in PROFILES:
            raise ValueError
        rules, inclusive = PROFILES[profile]
        async with enterprise_client(config, transport=transport, profile=rules) as client:
            print(f"读取配置={profile}")
            if detail_date is None and members_file is None:
                ok = await check(client, output, end_inclusive=inclusive, clock=clock)
            elif detail_date is not None and members_file is not None:
                ok = await check_details(client, detail_date, members_file, clock)
            else:
                raise ValueError
    except CodeBuddyError as error:
        print(f"联调中止，{error} 请求={output.request_id(error.request_id)}")
        return 1
    except OSError, ValueError, OverflowError:
        print("请核对受控配置、标准服务地址和查询时间，明细对账需 E1、日期及非空授权名单")
        return 1
    print("样本核对通过" if ok else "存在缺项或差异，需复核")
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--env-file", type=Path, required=True, help="已授权企业的受控配置文件")
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--detail-date", help="仅对账 E1 已结束的北京时间整日 YYYY-MM-DD")
    parser.add_argument(
        "--members-file", type=Path, help="与 --detail-date 同用，每行一个授权 UUID"
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    raise SystemExit(
        asyncio.run(
            run(
                args.env_file,
                profile=args.profile,
                detail_date=args.detail_date,
                members_file=args.members_file,
            )
        )
    )
