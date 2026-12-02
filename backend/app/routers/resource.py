"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/transport/berths", response_model=list[dict])
def transport_berths() -> list[dict[str, Any]]:
    """当前被占用的泊位看板，同一泊位同一时段只会出现一辆车。"""
    service = require_service("transport")
    return service.berth_board()


@router.get("/transport/relations/{relation}", response_model=dict)
def transport_relation(relation: str) -> dict[str, Any]:
    """按接送关系查看空趟、原路线和已完成 / 待重接的宾客。"""
    service = require_service("transport")
    trace = service.relation_trace(relation)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"接送关系 {relation} 不存在")
    return trace


@router.get("/venue/vouchers", response_model=list[dict])
def venue_vouchers() -> list[dict[str, Any]]:
    """场地面审签发的泊位接续凭单及当前使用车辆。"""
    service = require_service("venue")
    return service.domain_snapshot()["vouchers"]


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


def action_values(payload: ActionPayload) -> dict[str, Any]:
    """动作参数兼容 values / params / fields / 顶层字段四种写法。

    通用工作台传 values，现场脚本或第三方调度直接平铺字段时也能被读到。
    """
    merged: dict[str, Any] = {}
    for source in (
        payload.values,
        getattr(payload, "params", None),
        getattr(payload, "fields", None),
    ):
        if isinstance(source, dict):
            merged.update(source)
    merged.update(payload.model_extra or {})
    return merged


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(entry_id, payload.action.strip(), action_values(payload))
    return ActionResult(ok=entry is not None, message=message, entry=entry)
