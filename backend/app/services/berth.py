"""泊位与接续凭单的共享逻辑。

场地记录是泊位的签发方，车辆安排是泊位的使用方；凭单在两边都要读写，
所以把凭单查找、占用核验和名单拆分放在这个共享模块里，避免两个领域服务互相依赖。
"""
from __future__ import annotations

from typing import Any, Iterable

from app.store import store

TRANSPORT = "transport"
VENUE = "venue"

VOUCHER_FIELDS = (
    "泊位接续凭单",
    "凭单编号",
    "凭单状态",
    "泊位编号",
    "接车入口",
    "可用时段",
    "接续时段",
    "关联车辆安排",
)

OCCUPIED_STATUSES = {"占用", "使用中", "已占用", "待接", "已接到"}
VOUCHER_FREE = {"", "可用", "空闲", "已释放", "未使用"}
VOUCHER_USED = {"使用中", "已使用", "已核销"}


def text(values: dict[str, Any], *names: str) -> str:
    """按字段别名取值，允许调用方使用更贴近现场的写法。

    名单也可能是数组，这里统一拼成顿号分隔的字符串，后续由 split_names 拆分。
    """
    for name in names:
        value = values.get(name)
        if isinstance(value, (list, tuple, set)):
            return "、".join(str(item).strip() for item in value if str(item).strip())
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def integer(values: dict[str, Any], *names: str) -> int | None:
    raw = text(values, *names)
    if not raw:
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


def split_names(value: Any) -> list[str]:
    """名单支持逗号、顿号、分号和空白分隔。"""
    if isinstance(value, (list, tuple, set)):
        raw = [str(item) for item in value]
    else:
        cleaned = str(value or "").replace("，", ",").replace("、", ",")
        cleaned = cleaned.replace("；", ",").replace(";", ",")
        raw = cleaned.split(",")
    return [item.strip() for item in raw if str(item).strip()]


def contains_names(roster: Any, names: Iterable[str]) -> bool:
    allowed = set(split_names(roster))
    return not allowed or set(names) <= allowed


def remaining_seats(row: dict[str, Any]) -> int:
    capacity = integer(row, "可载席位数", "可载人数", "容量")
    loaded = integer(row, "已载人数", "已载客人数") or 0
    if capacity is None:
        default = integer(row, "剩余席位")
        if default is None:
            return 4 - loaded
        return default
    return max(capacity - loaded, 0)


def berth_state(row: dict[str, Any]) -> str:
    return text(row, "泊位状态", "占位状态") or "空闲"


def is_occupied(row: dict[str, Any]) -> bool:
    return berth_state(row) in OCCUPIED_STATUSES


def row_berth(row: dict[str, Any]) -> str:
    return text(row, "泊位编号", "泊位")


def row_slot(row: dict[str, Any]) -> str:
    return text(row, "泊位占用时段", "泊位时段", "可用时段", "接续时段")


def row_voucher(row: dict[str, Any]) -> str:
    return text(row, "泊位接续凭单", "占位凭单", "凭单编号")


def row_relation(row: dict[str, Any]) -> str:
    return text(row, "接送关系编号", "接送关系", "原接送关系")


def occupying_rows(berth: str, slot: str) -> list[dict[str, Any]]:
    """同一泊位、同一时段仍在占用的车辆。调用方必须处于写事务中。"""
    return [
        row for row in store.rows(TRANSPORT)
        if is_occupied(row)
        and row_berth(row) == berth
        and (not slot or row_slot(row) == slot)
    ]


def voucher_records() -> list[dict[str, Any]]:
    """把场地记录和它签发的历史凭单都当作凭单来源。

    调度队按凭单编号查找时，先从最近签发到最早签发遍历；
    顶层场地记录在重新签发后会被改写，所以历史副本排在前面更稳妥。
    """
    records: list[dict[str, Any]] = []
    for venue in store.rows(VENUE):
        for issued in reversed(venue.get("_vouchers") or []):
            if isinstance(issued, dict):
                records.append(issued)
        records.append(venue)
    return records


def voucher_number(record: dict[str, Any]) -> str:
    return text(record, "泊位接续凭单", "凭单编号", "凭单号")


def voucher_state(record: dict[str, Any]) -> str:
    return text(record, "凭单状态", "接续状态") or "可用"


def find_voucher(number: str) -> dict[str, Any] | None:
    if not number:
        return None
    for record in voucher_records():
        if voucher_number(record) == number:
            return record
    return None


def voucher_available(record: dict[str, Any] | None) -> bool:
    return record is not None and voucher_state(record) in VOUCHER_FREE


def set_voucher(
    record: dict[str, Any],
    *,
    status: str,
    vehicle: str = "",
    slot: str = "",
    berth: str = "",
) -> None:
    targets: dict[int, dict[str, Any]] = {id(record): record}
    number = voucher_number(record)
    targets.update({id(other): other for other in voucher_records()
                    if voucher_number(other) == number})
    for ticket in targets.values():
        if berth:
            ticket["泊位编号"] = berth
        if slot:
            ticket["可用时段"] = slot
            ticket["接续时段"] = slot
        # 同一编号可能同时存在于场地记录和历史凭单里，查找会命中任意一份，
        # 所以同编号的所有副本都要同步状态，否则会出现一张可用、一张已使用的两张凭单。
        ticket["凭单状态"] = status
        ticket["关联车辆安排"] = vehicle
        ticket.setdefault("泊位接续凭单", number)
        ticket.setdefault("凭单编号", number)


def attach_voucher(record: dict[str, Any], vehicle_row: dict[str, Any]) -> None:
    number = voucher_number(record)
    for field in ("泊位接续凭单", "占位凭单", "凭单编号"):
        vehicle_row[field] = number


def pick_free_voucher(berth: str, slot: str) -> dict[str, Any] | None:
    for record in voucher_records():
        if not voucher_number(record):
            continue
        if voucher_state(record) not in VOUCHER_FREE:
            continue
        if text(record, "泊位编号") not in ("", berth):
            continue
        record_slot = text(record, "可用时段", "接续时段", "泊位占用时段")
        if record_slot and record_slot != slot:
            continue
        return record
    return None


def release_voucher(vehicle_row: dict[str, Any]) -> None:
    """空趟没接到人，凭单退回可用，下一辆车仍可凭同一时段接续。"""
    number = row_voucher(vehicle_row)
    found = find_voucher(number)
    if found:
        set_voucher(found, status="可用", vehicle="", slot=row_slot(vehicle_row),
                    berth=row_berth(vehicle_row))