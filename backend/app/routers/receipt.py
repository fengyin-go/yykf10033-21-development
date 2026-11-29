"""回单专项接口：还款管理侧的回单登记、金额检索与候选认领。

通用资源路由只支持字段筛选，无法表达"按回单金额找未分摊回单+候选合同"和
"认领生成提前结清待办"，因此在独立路由里承载，路由先于通用资源路由注册。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.schemas import ActionResult, ClaimPayload, ReceiptRegisterPayload, ReceiptSearchResult
from app.services import service_for
from app.services.bank_receipt import BankReceiptService, to_amount

router = APIRouter(prefix="/api/repayment/receipts", tags=["回单认领"])


def _receipt_service() -> BankReceiptService:
    service = service_for("bank_receipt")
    assert isinstance(service, BankReceiptService)
    return service


@router.get("", response_model=ReceiptSearchResult)
def search_receipts(amount: float = Query(..., description="按回单金额检索，单位元")) -> ReceiptSearchResult:
    """按回单金额检索未分摊回单，并返回当前欠款匹配的候选合同。"""
    return ReceiptSearchResult(**_receipt_service().search_by_amount(amount))


@router.post("", response_model=ActionResult)
def register_receipt(payload: ReceiptRegisterPayload) -> ActionResult:
    """还款管理登记一笔到账回单，初始为待认领，不会自动结清任何合同。"""
    values: dict[str, Any] = dict(payload.values)
    entry, problem = _receipt_service().create_entry(values)
    if problem:
        return ActionResult(ok=False, message="；".join(problem), entry=entry)
    return ActionResult(ok=True, message=f"回单{entry.get('回单编号')}已登记，等待认领", entry=entry)


@router.post("/claim", response_model=ActionResult)
def claim_receipt(payload: ClaimPayload) -> ActionResult:
    """认领回单到候选合同：生成带凭据的提前结清待办，回单进入待确认而非已核销。"""
    entry, message = _receipt_service().claim(
        payload.receipt_id, payload.contract_no, payload.operator or ""
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)
