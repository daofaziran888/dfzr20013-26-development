"""场地面审领域服务。

场地记录除了通用的场地确认状态机，还负责签发泊位接续凭单：
凭单绑定今天的接车入口和可用时段，调度队凭它进入现场接乘。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import berth
from app.store import store


class VenueService(BaseModuleService):
    MODULE = "venue"
    ENTITY = "场地记录"
    OPERATION_TERM = "确认场地"
    ACTION_HOLD = None
    LIST_FIELDS = ["场地名称", "可用档期", "容纳人数", "设施清单", "登记编号", "负责人", "生效版本", "备注说明",
                   "泊位接续凭单", "凭单状态", "泊位编号", "接车入口", "可用时段", "关联车辆安排"]
    REQUIRED_FIELDS = ["场地名称", "可用档期", "容纳人数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认场地": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    DOMAIN_FIELDS = [
        "泊位接续凭单", "凭单编号", "凭单状态", "泊位编号", "接车入口",
        "可用时段", "接续时段", "关联车辆安排", "_vouchers",
    ]
    DOMAIN_ACTIONS = {"签发凭单", "泊位接续", "签发泊位接续凭单", "释放凭单"}

    def _domain_action(self, entry: dict[str, Any], action: str, values: dict[str, Any]):
        if action in {"签发凭单", "泊位接续", "签发泊位接续凭单"}:
            return self._issue_voucher(entry, values)
        if action == "释放凭单":
            return self._release_voucher(entry, values)
        return None

    def _issue_voucher(self, entry: dict[str, Any], values: dict[str, Any]):
        slot = (
            berth.text(values, "可用时段", "接续时段", "泊位占用时段", "接续档期")
            or berth.text(entry, "可用时段", "接续时段")
            or berth.text(entry, "可用档期")
        )
        if not slot:
            return None, "签发泊位接续凭单需要可用时段"
        entrance = (
            berth.text(values, "接车入口", "入口", "接站区")
            or berth.text(entry, "接车入口")
            or "主入口"
        )
        berth_id = berth.text(values, "泊位编号", "泊位") or berth.text(entry, "泊位编号")

        number = (
            berth.text(values, "泊位接续凭单", "凭单编号", "凭单号")
            or berth.text(entry, "泊位接续凭单", "凭单编号")
        )
        if number:
            existing = berth.find_voucher(number)
            if existing is not None:
                state = berth.voucher_state(existing)
                owner = berth.text(existing, "关联车辆安排")
                same_ticket = berth.voucher_number(entry) == number
                if state in berth.VOUCHER_USED or (owner and not same_ticket):
                    return None, (
                        f"凭单号 {number} 已被车辆 {owner or '其他安排'} 使用，不能重复签发"
                    )
                if existing is not entry and not same_ticket:
                    return None, f"凭单号 {number} 已由场地 {existing.get('场地名称', existing.get('id'))} 签发，不能跨场地重复使用"
            # 同一场地已经签发过其他凭单时，把旧凭单放入历史，避免编号复用后状态串号。
            history = entry.setdefault("_vouchers", [])
            current = berth.text(entry, "泊位接续凭单")
            if current and current != number and not any(
                berth.voucher_number(item) == current for item in history if isinstance(item, dict)
            ):
                history.append(self._voucher_copy(entry))
        else:
            issued = sum(1 for item in entry.get("_vouchers") or [] if isinstance(item, dict)) + 1
            code = berth.text(entry, "登记编号") or f"VENU-{entry['id']}"
            number = f"{code}-B{issued:03d}"

        ticket = entry
        ticket["泊位接续凭单"] = number
        ticket["凭单编号"] = number
        ticket["凭单状态"] = "可用"
        ticket["可用时段"] = slot
        ticket["接续时段"] = slot
        ticket["接车入口"] = entrance
        if berth_id:
            ticket["泊位编号"] = berth_id
        ticket["关联车辆安排"] = ""
        ticket["status"] = "已确认" if entry.get("status") in ("草稿", "待确认") else entry.get("status")
        ticket["pending"] = False
        ticket["abnormal"] = False
        return entry, (
            f"场地 {entry.get('场地名称', entry['id'])} 已签发泊位接续凭单 {number}："
            f"{entrance}，可用时段 {slot}"
        )

    def _release_voucher(self, entry: dict[str, Any], values: dict[str, Any]):
        number = berth.text(values, "泊位接续凭单", "凭单编号") or berth.text(entry, "泊位接续凭单")
        if not number:
            return None, "该场地还没有可释放的泊位接续凭单"
        ticket = berth.find_voucher(number)
        if ticket is None:
            return None, f"泊位接续凭单 {number} 不存在"
        owner = berth.text(ticket, "关联车辆安排")
        if owner:
            return None, f"凭单 {number} 正由车辆 {owner} 使用，需等空趟清场后再退回"
        berth.set_voucher(ticket, status="可用", vehicle="",
                          slot=berth.text(entry, "可用时段"), berth=berth.text(entry, "泊位编号"))
        entry["凭单状态"] = "可用"
        entry["关联车辆安排"] = ""
        return entry, f"泊位接续凭单 {number} 已退回可用，下一辆要上客的车仍可接续"

    @staticmethod
    def _voucher_copy(entry: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in entry.items() if key != "_vouchers"}

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["vouchers"] = [
            {
                "场地": entry.get("场地名称", ""),
                "凭单编号": berth.voucher_number(entry),
                "凭单状态": berth.voucher_state(entry),
                "泊位编号": berth.text(entry, "泊位编号"),
                "接车入口": berth.text(entry, "接车入口"),
                "可用时段": berth.text(entry, "可用时段", "接续时段", "泊位占用时段", "可用档期"),
                "关联车辆安排": berth.text(entry, "关联车辆安排"),
            }
            for entry in store.rows(self.MODULE)
            if berth.voucher_number(entry)
        ]
        return snapshot
