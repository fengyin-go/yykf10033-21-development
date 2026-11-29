"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class ClaimPayload(BaseModel):
    """回单认领入参：把一张未分摊回单绑定到一份候选合同。"""
    receipt_id: int
    contract_no: str
    operator: str | None = None


class ReceiptRegisterPayload(BaseModel):
    """还款管理登记回单入参。"""
    values: dict[str, Any] = Field(default_factory=dict)


class ReceiptSearchResult(BaseModel):
    amount: float
    items: list[dict[str, Any]]
    total: int
    candidates: list[dict[str, Any]]
