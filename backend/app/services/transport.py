"""婚车调度领域服务。

在通用排车状态机之外，这一层负责现场接乘：泊位领取、空趟回执、泊位释放、
迟到宾客按原接送关系重接。所有占用核验都在同一个写事务里完成，
同一泊位同一时段只允许一辆车接客。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import berth
from app.store import store


class TransportService(BaseModuleService):
    MODULE = "transport"
    ENTITY = "车辆安排"
    OPERATION_TERM = "排车确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["车辆型号", "司机安排", "接送路线", "到达时间", "登记编号", "负责人", "生效版本", "备注说明",
                   "泊位编号", "泊位占用时段", "泊位状态", "泊位接续凭单", "名单", "接到名单", "完成接送人数",
                   "回执状态", "接送关系编号"]
    REQUIRED_FIELDS = ["车辆型号", "司机安排", "接送路线"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已空趟", "已重接", "已撤回"]
    ACTION_RULES = {"排车确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    DOMAIN_FIELDS = [
        "泊位编号", "泊位占用时段", "泊位状态", "泊位接续凭单", "泊位释放状态", "清场回执编号",
        "名单", "领取名单", "接到名单", "可载席位数", "已载人数", "完成接送人数",
        "回执状态", "空趟原因", "实到人数", "接送关系编号", "关联空趟", "关联空趟回执",
        "重接状态", "接车入口", "迟到宾客", "上行车辆安排",
    ]
    DOMAIN_ACTIONS = {
        "领取泊位", "泊位接续", "泊位领取", "接续泊位", "占用泊位", "泊位安排", "安排泊位",
        "空趟回执", "登记空趟", "空趟上报", "空趟登记", "到场回执", "接车回执", "空趟",
        "释放泊位", "泊位释放", "空趟释放", "空趟清场", "泊位清场", "清场", "释放泊位占用",
        "重新接送", "迟到重接", "重接安排", "接送重排", "重试接送", "安排重接", "恢复接送",
        "登车确认", "接到确认", "确认登车",
    }

    # ---------- 通用动作接入 ----------

    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        # 领取和释放都会改动场地凭单，必须和车辆安排放在同一个写事务里。
        with store.edit(self.MODULE, "venue"):
            return self._run_action(entry_id, action, values)

    def create_entry(self, values: dict[str, Any]):
        with store.edit(self.MODULE, "venue"):
            return self._create_entry(values)

    def _domain_action(self, entry: dict[str, Any], action: str, values: dict[str, Any]):
        if action in {"领取泊位", "泊位接续", "泊位领取", "接续泊位", "占用泊位", "泊位安排", "安排泊位"}:
            return self._claim_berth(entry, values)
        if action in {"空趟回执", "登记空趟", "空趟上报", "空趟登记", "到场回执", "接车回执", "空趟"}:
            return self._arrival_receipt(entry, values, require_positive=False)
        if action in {"登车确认", "接到确认", "确认登车"}:
            return self._arrival_receipt(entry, values, require_positive=True)
        if action in {"释放泊位", "泊位释放", "空趟释放", "空趟清场", "泊位清场", "清场", "释放泊位占用"}:
            return self._release_berth(entry, values)
        if action in {"重新接送", "迟到重接", "重接安排", "接送重排", "重试接送", "安排重接", "恢复接送"}:
            return self._retry_ride(entry, values)
        return None

    # ---------- 泊位领取 ----------

    def _claim_berth(self, entry: dict[str, Any], values: dict[str, Any]):
        berth_id = berth.text(values, "泊位编号", "泊位") or berth.row_berth(entry)
        slot = berth.text(values, "泊位占用时段", "泊位时段", "可用时段", "接续时段") or berth.row_slot(entry)
        if not berth_id or not slot:
            return None, "领取泊位需要泊位编号和泊位占用时段"

        names = berth.split_names(
            berth.text(values, "名单", "宾客名单", "上客名单", "领取名单")
        )
        roster = berth.split_names(entry.get("名单"))
        if names and roster and not berth.contains_names(entry.get("名单"), names):
            outside = [name for name in names if name not in roster]
            return None, f"宾客 {'、'.join(outside)} 不在该车辆名单内，不能领取泊位"
        if names and len(names) > berth.remaining_seats(entry):
            return None, (
                f"车辆 {self._vehicle(entry)} 只剩 {berth.remaining_seats(entry)} 席，"
                f"无法一次接走 {len(names)} 位宾客"
            )

        same_berth = berth.row_berth(entry) == berth_id and berth.row_slot(entry) == slot
        if berth.is_occupied(entry) and same_berth:
            # 同一辆车重发领取：保持占位，不额外占用第二个泊位。
            return entry, f"车辆 {self._vehicle(entry)} 已占用泊位 {berth_id}（{slot}），本次未重复占位"

        rivals = [row for row in berth.occupying_rows(berth_id, slot) if row["id"] != entry["id"]]
        if rivals:
            rival = rivals[0]
            return None, (
                f"泊位 {berth_id} 在 {slot} 已由车辆安排 {self._vehicle(rival)} 占用，"
                "同一泊位同一时段只允许一辆车接客"
            )

        explicit_number = berth.text(values, "泊位接续凭单", "凭单编号", "占位凭单")
        number = explicit_number or berth.row_voucher(entry)
        ticket = berth.find_voucher(number) if number else None
        if explicit_number and ticket is None:
            return None, f"泊位接续凭单 {explicit_number} 不存在或尚未签发"
        if ticket is not None:
            state = berth.voucher_state(ticket)
            owner = berth.text(ticket, "关联车辆安排")
            stale = False
            if state in berth.VOUCHER_USED and owner and owner != self._vehicle(entry):
                stale = True
            ticket_berth = berth.text(ticket, "泊位编号")
            ticket_slot = berth.text(ticket, "可用时段", "接续时段")
            if (ticket_berth and ticket_berth != berth_id) or (ticket_slot and ticket_slot != slot):
                stale = True
            if stale:
                if explicit_number:
                    if state in berth.VOUCHER_USED and owner and owner != self._vehicle(entry):
                        return None, f"泊位接续凭单 {explicit_number} 已由车辆 {owner} 使用，不能一单两车"
                    return None, (
                        f"凭单 {explicit_number} 对应泊位 {ticket_berth or '未指定'}、"
                        f"时段 {ticket_slot or '未指定'}，与申请的 {berth_id}（{slot}）不符"
                    )
                # 记录里遗留的是上一趟用过的凭单，这趟换泊位时按新泊位重新找可用凭单。
                ticket = berth.pick_free_voucher(berth_id, slot)
            if ticket is not None:
                berth.attach_voucher(ticket, entry)
                berth.set_voucher(ticket, status="使用中", vehicle=self._vehicle(entry),
                                  slot=slot, berth=berth_id)
        elif not explicit_number:
            ticket = berth.pick_free_voucher(berth_id, slot)
            if ticket is not None:
                berth.attach_voucher(ticket, entry)
                berth.set_voucher(ticket, status="使用中", vehicle=self._vehicle(entry),
                                  slot=slot, berth=berth_id)

        entry["泊位编号"] = berth_id
        entry["泊位占用时段"] = slot
        entry["泊位状态"] = "占用"
        entry["泊位释放状态"] = ""
        entry["领取名单"] = "、".join(names)
        if names and not entry.get("名单"):
            entry["名单"] = "、".join(names)
        if entry.get("status") in ("草稿", "待确认") or not entry.get("status"):
            entry["status"] = "已确认"
        entry["pending"] = False
        return entry, f"车辆 {self._vehicle(entry)} 已领取泊位 {berth_id}（{slot}），可进入现场接乘"

    # ---------- 到场回执 ----------

    def _arrival_receipt(
        self, entry: dict[str, Any], values: dict[str, Any], *, require_positive: bool
    ):
        picked = berth.split_names(
            berth.text(values, "接到名单", "登车名单", "名单", "宾客名单")
        )
        count = berth.integer(values, "实到人数", "接到人数", "登车人数", "到达人数")
        if count is None:
            count = len(picked)
        if require_positive and count <= 0:
            return None, "登车确认需要至少一位实际登车的宾客"
        if count < 0:
            return None, "实到人数不能为负数"

        if count == 0:
            if entry.get("回执状态") == "已接到":
                return None, "该车已有实际登车记录，不能改记为空趟"
            reason = berth.text(values, "空趟原因", "原因", "未接原因", "到场说明")
            if not reason:
                return None, "零名宾客的到场结果必须说明空趟原因"
            if entry.get("回执状态") == "空趟" and entry.get("空趟原因") == reason:
                # 回执重发：不新增占用，也不把空趟计为完成。
                return entry, f"空趟回执已登记：{reason}；本次重发未重复占位"
            entry["回执状态"] = "空趟"
            entry["空趟原因"] = reason
            entry["实到人数"] = 0
            entry["接到名单"] = ""
            entry["完成接送人数"] = 0
            entry["status"] = "已空趟"
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, f"车辆 {self._vehicle(entry)} 登记为空趟：{reason}；完成接送人数记 0"

        # 有实际登车才允许记有效接送。
        if entry.get("回执状态") == "空趟" or entry.get("status") == "已空趟":
            return None, (
                "旧空趟回执不能直接改记为已完成；请按原接送关系重新安排接送，"
                "由实际登车的那趟车确认"
            )
        if not picked:
            return None, "有宾客登车时需要在接到名单中写明登车宾客"
        roster = berth.split_names(entry.get("名单"))
        if roster and not berth.contains_names(entry.get("名单"), picked):
            outside = [name for name in picked if name not in roster]
            return None, f"宾客 {'、'.join(outside)} 不在该车辆名单内，不能确认登车"
        already = entry.get("回执状态") == "已接到"
        recorded = berth.split_names(entry.get("接到名单"))
        if already and set(picked) & set(recorded):
            return None, f"宾客 {'、'.join(sorted(set(picked) & set(recorded)))} 已确认登车，不能重复确认"
        capacity = berth.integer(entry, "可载席位数", "可载人数", "容量")
        if capacity is not None and len(recorded) + len(picked) > capacity:
            return None, f"车辆共 {capacity} 席，已接 {len(recorded)} 人，无法再确认 {len(picked)} 位登车"

        entry["回执状态"] = "已接到" if not already else "已接到"
        entry["接到名单"] = "、".join(berth.split_names(entry.get("接到名单")) + picked)
        entry["完成接送人数"] = len(berth.split_names(entry["接到名单"]))
        entry["实到人数"] = len(berth.split_names(entry["接到名单"]))
        entry["已载人数"] = len(berth.split_names(entry["接到名单"]))
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        return entry, f"车辆 {self._vehicle(entry)} 已接到 {'、'.join(picked)}，计入完成接送 {entry['完成接送人数']} 人"

    # ---------- 空趟后的泊位释放 ----------

    def _release_berth(self, entry: dict[str, Any], values: dict[str, Any]):
        if entry.get("回执状态") != "空趟" and not entry.get("空趟原因"):
            if entry.get("泊位释放状态") != "已释放":
                return None, "尚未登记空趟回执，不能释放泊位"
        receipt = berth.text(values, "空趟回执编号", "清场回执编号", "释放回执编号")
        if receipt:
            used = [row for row in store.rows(self.MODULE)
                    if row["id"] != entry["id"] and berth.text(row, "清场回执编号") == receipt]
            if used:
                return None, (
                    f"空趟回执 {receipt} 已用于车辆 {self._vehicle(used[0])}，"
                    "重发不能占住第二辆车"
                )
            entry["清场回执编号"] = receipt

        if entry.get("泊位释放状态") == "已释放":
            # 重发释放：幂等处理，不领取、不占用任何车辆或泊位。
            entry["泊位状态"] = "空闲"
            return entry, f"车辆 {self._vehicle(entry)} 的泊位已释放，本次重发未重复占位"

        if not berth.is_occupied(entry):
            entry["泊位状态"] = "空闲"
            entry["泊位释放状态"] = "已释放"
            return entry, f"车辆 {self._vehicle(entry)} 未占用泊位，无需释放"

        slot = berth.row_slot(entry)
        number = berth.row_voucher(entry)
        ticket = berth.find_voucher(number)
        owner = berth.text(ticket, "关联车辆安排") if ticket else ""
        # 凭单已被别的车辆接续使用时不能再退回可用，否则会出现一单两车。
        if ticket is not None and owner and owner != self._vehicle(entry):
            entry["泊位编号"] = entry.get("泊位编号") or ""
            entry["泊位状态"] = "空闲"
            entry["泊位释放状态"] = "已释放"
            return entry, (
                f"车辆 {self._vehicle(entry)} 的泊位已释放；凭单 {number} 已由 {owner} 接续，未重复释放"
            )
        if ticket is not None:
            berth.set_voucher(ticket, status="可用", vehicle="",
                              slot=slot, berth=berth.row_berth(entry))
        entry["泊位状态"] = "空闲"
        entry["泊位释放状态"] = "已释放"
        entry["pending"] = True
        return entry, (
            f"车辆 {self._vehicle(entry)} 空趟后已释放泊位 {berth.row_berth(entry) or ''}"
            f"{f'（{slot}）' if slot else ''}，凭单退回可用供下一辆车接续"
        )

    # ---------- 迟到宾客按原关系重接 ----------

    def _retry_ride(self, entry: dict[str, Any], values: dict[str, Any]):
        relation = (
            berth.text(values, "接送关系编号", "接送关系", "原接送关系")
            or berth.row_relation(entry)
        )
        if not relation:
            return None, "重接需要接送关系编号，用于关联迟到人员与原来的空趟"

        trips = [row for row in store.rows(self.MODULE) if berth.row_relation(row) == relation]
        empties = [row for row in trips if row.get("回执状态") == "空趟"]
        if not empties:
            return None, f"接送关系 {relation} 没有空趟记录，不能凭空重接"

        origin = empties[-1]
        late_names = berth.split_names(
            berth.text(values, "迟到宾客", "迟到人员", "名单", "宾客名单")
        )
        roster = berth.split_names(origin.get("名单"))
        if not late_names:
            boarded = set()
            for row in trips:
                if row.get("回执状态") == "已接到":
                    boarded.update(berth.split_names(row.get("接到名单")))
            late_names = [name for name in roster if name not in boarded]
            if not late_names:
                return None, f"接送关系 {relation} 的名单已全部接到，没有可重接的迟到宾客"
        if roster:
            outside = [name for name in late_names if name not in roster]
            if outside:
                return None, f"宾客 {'、'.join(outside)} 不属于接送关系 {relation} 的原名单"

        # 同一宾客不能在两趟车里各确认一次。
        confirmed = set()
        for row in trips:
            if row.get("回执状态") == "已接到" or int(row.get("完成接送人数") or 0) > 0:
                confirmed.update(berth.split_names(row.get("接到名单")))
        duplicated = sorted(set(late_names) & confirmed)
        if duplicated:
            return None, f"宾客 {'、'.join(duplicated)} 已确认接到，不能重复确认"

        active = [
            row for row in trips
            if row.get("重接状态") in ("已安排", "待执行")
            and row.get("回执状态") not in ("空趟", "已接到")
        ]
        if active:
            return None, (
                f"接送关系 {relation} 已有待执行的重接安排（车辆 {self._vehicle(active[0])}），"
                "不能重复确认"
            )

        target_id = berth.integer(values, "车辆安排", "车辆安排编号", "车辆安排ID")
        target = store.find(self.MODULE, target_id) if target_id else entry
        if target is None:
            return None, f"车辆安排 {target_id} 不存在或已归档"

        if target["id"] == origin["id"]:
            # 原车空趟后又要重接：先另立一趟，旧空趟保持原样，泊位占用也只落在新趟上。
            target = self._clone_for_retry(origin, target)

        if not target.get("可载席位数") and not target.get("剩余席位"):
            # 没有显式席位时沿用原车容量，避免把重接安排到明显超载的车。
            target["可载席位数"] = origin.get("可载席位数")
            target["已载人数"] = 0
        if len(late_names) > berth.remaining_seats(target):
            return None, (
                f"车辆 {self._vehicle(target)} 只剩 {berth.remaining_seats(target)} 席，"
                f"无法安排 {len(late_names)} 位迟到宾客"
            )

        berth_id = berth.text(values, "泊位编号", "泊位") or berth.row_berth(target)
        slot = berth.text(values, "泊位占用时段", "泊位时段", "可用时段") or berth.row_slot(target)
        # 重接时记录里的凭单往往是上一趟用过的；只有显式传入的凭单才当作本次可用，
        # 否则按新泊位重新领一张可用凭单。
        number = berth.text(values, "泊位接续凭单", "凭单编号")
        if not number and berth.row_berth(target) == berth_id and berth.row_slot(target) == slot:
            number = berth.row_voucher(target)
        if not berth_id or not slot:
            return None, "重接需要泊位编号和泊位占用时段，才能进入现场接乘"
        claim_values = {
            "泊位编号": berth_id,
            "泊位占用时段": slot,
            "名单": late_names,
            "泊位接续凭单": number,
        }
        claimed, message = self._claim_berth(target, claim_values)
        if claimed is None:
            return None, f"重接无法领取泊位：{message}"

        target["接送关系编号"] = relation
        target["关联空趟"] = origin["id"]
        target["关联空趟回执"] = berth.text(origin, "清场回执编号", "空趟回执编号") or f"AIR-{origin['id']}"
        if not target.get("接送路线"):
            target["接送路线"] = origin.get("接送路线")
        target["接送路线"] = target.get("接送路线") or origin.get("接送路线")
        target["名单"] = "、".join(late_names)
        target["迟到宾客"] = "、".join(late_names)
        target["重接状态"] = "已安排"
        target["status"] = "已重接"
        target["回执状态"] = ""
        target["完成接送人数"] = 0
        target["接到名单"] = ""
        target["pending"] = True
        target["abnormal"] = False
        return target, (
            f"接送关系 {relation} 已按原路线安排重接：车辆 {self._vehicle(target)}，"
            f"迟到宾客 {'、'.join(late_names)}；旧空趟保持空趟，不计完成"
        )

    def _clone_for_retry(self, origin: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
        """原车空趟后重新上客：另立一趟，旧空趟和旧泊位占用保持原样可查。

        新趟复制原车的车辆信息，但重接只接迟到的人，席位按这趟重新计算，
        避免沿用原趟已载人数导致「只剩一席」被重复扣减。
        """
        rows = store.rows(self.MODULE)
        clone = {
            key: value for key, value in origin.items()
            if not key.startswith("_") and key not in {
                "泊位编号", "泊位占用时段", "泊位状态", "泊位释放状态", "泊位接续凭单",
                "领取名单", "接到名单", "完成接送人数", "回执状态", "空趟原因", "实到人数",
                "清场回执编号", "重接状态", "关联空趟", "关联空趟回执", "迟到宾客",
            }
        }
        clone["id"] = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        clone["车辆型号"] = target.get("车辆型号") or origin.get("车辆型号")
        clone["司机安排"] = target.get("司机安排") or origin.get("司机安排")
        clone["登记编号"] = target.get("登记编号") or origin.get("登记编号")
        clone["已载人数"] = 0
        clone["可载席位数"] = target.get("可载席位数") or origin.get("可载席位数")
        clone["名单"] = ""
        clone["status"] = "已重接"
        rows.append(clone)
        return clone

    # ---------- 关系查询 ----------

    def relation_trace(self, relation: str) -> dict[str, Any] | None:
        rows = [row for row in store.rows(self.MODULE) if berth.row_relation(row) == relation]
        if not rows:
            return None
        origin = next((row for row in rows if row.get("回执状态") == "空趟"), None)
        boarded = set()
        for row in rows:
            if row.get("回执状态") == "已接到":
                boarded.update(berth.split_names(row.get("接到名单")))
        pending = []
        if origin:
            pending = [name for name in berth.split_names(origin.get("名单")) if name not in boarded]
        return {
            "relation": relation,
            "origin": origin,
            "trips": rows,
            "completed_names": sorted(boarded),
            "pending_names": pending,
            "completed_count": sum(int(row.get("完成接送人数") or 0) for row in rows),
        }

    def berth_board(self) -> list[dict[str, Any]]:
        return [
            {
                "车辆安排": row["id"],
                "登记编号": row.get("登记编号", ""),
                "泊位编号": berth.row_berth(row),
                "泊位占用时段": berth.row_slot(row),
                "泊位状态": berth.berth_state(row),
                "泊位接续凭单": berth.row_voucher(row),
                "名单": row.get("名单", ""),
                "回执状态": row.get("回执状态", ""),
            }
            for row in store.rows(self.MODULE)
            if berth.is_occupied(row)
        ]

    @staticmethod
    def _vehicle(row: dict[str, Any]) -> str:
        return str(row.get("登记编号") or row.get("id"))
