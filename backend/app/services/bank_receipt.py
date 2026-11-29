"""银行回单领域服务：回单登记、按金额检索未分摊回单、候选合同匹配与认领。

业务规则：
- 回单先在还款管理登记到账，未确认归属前保持"待认领"，不能自动核为已结清。
- 按回单金额检索时，只返回未分摊的回单，并附上当前欠款恰好等于该金额的候选合同。
- 认领只是把回单与一份合同做待确认绑定，同时在提前还款模块生成带凭据的待办；
  真正核销发生在提前还款"确认结清"，两处动作都在同一把锁内做二次核实。
- 同一笔回单只准核销一份合同；已结清的合同不再占用这份回单。
"""
from __future__ import annotations

import datetime as _dt
from typing import Any

import app.store as _store_mod
from app.services.base import BaseModuleService
from app.services.locks import SETTLE_LOCK

# 金额按元记账，浮点比较统一收敛到分。
_AMOUNT_TOLERANCE = 0.005


def to_amount(value: Any) -> float:
    """把各模块里字符串/数字混用的金额转成 float，无法解析时按 0 处理。"""
    if value is None or value == "—":
        return 0.0
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def same_amount(left: Any, right: Any) -> bool:
    return abs(to_amount(left) - to_amount(right)) <= _AMOUNT_TOLERANCE


def _today() -> str:
    return _dt.date.today().isoformat()


def find_contract(contract_no: str) -> dict[str, Any] | None:
    for row in _store_mod.store.rows("contract"):
        if row.get("合同编号") == contract_no:
            return row
    return None


def outstanding_debt(contract_no: str) -> float:
    """当前欠款：该合同名下未结清还款记录的（应还-实还）合计。"""
    total = 0.0
    for row in _store_mod.store.rows("repayment"):
        if row.get("关联合同") != contract_no:
            continue
        if row.get("status") == "已结清":
            continue
        total += max(to_amount(row.get("应还金额")) - to_amount(row.get("实还金额")), 0.0)
    return round(total, 2)


def contract_candidates(amount: float) -> list[dict[str, Any]]:
    """当前欠款恰好等于回单金额、且尚未结清的合同候选。"""
    candidates: list[dict[str, Any]] = []
    for contract in _store_mod.store.rows("contract"):
        contract_no = str(contract.get("合同编号") or "")
        if not contract_no or contract.get("status") == "已结清":
            continue
        debt = outstanding_debt(contract_no)
        if debt <= 0 or not same_amount(debt, amount):
            continue
        open_rows = [
            row for row in _store_mod.store.rows("repayment")
            if row.get("关联合同") == contract_no and row.get("status") != "已结清"
        ]
        candidates.append({
            "合同编号": contract_no,
            "关联申请": contract.get("关联申请", ""),
            "合同状态": contract.get("合同状态", contract.get("status", "")),
            "当前欠款": debt,
            "应还日期": open_rows[0].get("应还日期", "—") if open_rows else "—",
            "逾期天数": open_rows[0].get("逾期天数", "0") if open_rows else "0",
            "还款记录": [int(row.get("id", 0)) for row in open_rows],
        })
    return candidates


class BankReceiptService(BaseModuleService):
    MODULE = "bank_receipt"
    ENTITY = "银行回单"
    OPERATION_TERM = "认领回单"
    LIST_FIELDS = [
        "回单编号", "回单金额", "到账日期", "付款方", "付款账号", "收款账号",
        "合同编号", "认领合同", "认领人员", "认领日期", "核销状态", "备注说明",
    ]
    REQUIRED_FIELDS = ["回单编号", "回单金额", "到账日期", "付款方"]
    STATUS_ORDER = ["待认领", "已认领", "已核销"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------------
    # 登记与查询
    # ------------------------------------------------------------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = _store_mod.store.rows(self.MODULE)
        receipt_no = str(values.get("回单编号") or "").strip()
        if any(row.get("回单编号") == receipt_no for row in rows):
            return None, [f"回单编号 {receipt_no} 已登记，请勿重复录入"]
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field, "") for field in self.LIST_FIELDS})
        entry["回单金额"] = to_amount(values.get("回单金额"))
        entry["status"] = "待认领"
        entry["核销状态"] = "未分摊"
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def search_by_amount(self, amount: Any) -> dict[str, Any]:
        """按回单金额检索未分摊回单，并为每张回单附上可认领的候选合同。"""
        target = to_amount(amount)
        receipts: list[dict[str, Any]] = []
        for row in _store_mod.store.rows(self.MODULE):
            if row.get("核销状态") != "未分摊":
                continue
            if not same_amount(row.get("回单金额"), target):
                continue
            receipts.append(dict(row))
        # 候选合同对同一金额只算一次，避免同金额多张回单重复计算欠款。
        candidates = contract_candidates(target) if target > 0 else []
        return {
            "amount": target,
            "items": receipts,
            "total": len(receipts),
            "candidates": candidates,
        }

    # ------------------------------------------------------------------
    # 认领：回单 + 候选合同 -> 提前结清待办（不自动结清）
    # ------------------------------------------------------------------
    def claim(self, receipt_id: int, contract_no: str, operator: str) -> tuple[dict[str, Any] | None, str]:
        contract_no = (contract_no or "").strip()
        operator = (operator or "提前还款经办").strip() or "提前还款经办"
        with SETTLE_LOCK:
            receipt = _store_mod.store.find(self.MODULE, receipt_id)
            if receipt is None:
                return None, f"银行回单 {receipt_id} 不存在或已归档"
            # 幂等：同一回单同一合同仍有有效待办时，重复认领直接返回原待办。
            # 注意要先于"回单已占用"检查，且已失效（驳回）待办不阻塞重新认领。
            existing = self._find_active_todo(receipt_id, contract_no)
            if existing is not None:
                return existing, f"回单{receipt.get('回单编号')}对该合同的认领待办已存在，请勿重复认领"
            if receipt.get("核销状态") != "未分摊":
                return None, (
                    f"回单{receipt.get('回单编号')}已被认领/核销"
                    f"（占用合同：{receipt.get('认领合同') or '—'}），同一笔到账不能重复认领"
                )
            contract = find_contract(contract_no)
            if contract is None:
                return None, f"合同 {contract_no} 不存在，无法认领"
            if contract.get("status") == "已结清":
                return None, f"合同 {contract_no} 已结清，不能再认领回单冲账"
            amount = to_amount(receipt.get("回单金额"))
            debt = outstanding_debt(contract_no)
            if debt <= 0:
                return None, f"合同 {contract_no} 当前无欠款，无需提前结清"
            if not same_amount(debt, amount):
                return None, (
                    f"回单金额 {amount:.2f} 元与合同 {contract_no} 当前欠款 "
                    f"{debt:.2f} 元不一致，不能认领"
                )

            todo = self._create_settle_todo(receipt, contract, debt, operator)
            receipt["status"] = "已认领"
            receipt["pending"] = True
            receipt["认领合同"] = contract_no
            receipt["认领人员"] = operator
            receipt["认领日期"] = _today()
            receipt["核销状态"] = "待确认"
            receipt["备注说明"] = (
                f"{receipt.get('备注说明') or ''} 已认领至{contract_no}，待提前还款确认结清"
            ).strip()
            return todo, (
                f"回单{receipt.get('回单编号')}已认领至{contract_no}，"
                "提前结清待办已生成，确认前回单不会核销合同"
            )

    # ------------------------------------------------------------------
    def _find_active_todo(self, receipt_id: int, contract_no: str) -> dict[str, Any] | None:
        """查找同一回单+合同仍有效的待办；已驳回/已结清的历史待办不阻塞重新认领。"""
        for row in _store_mod.store.rows("early_settle"):
            if (
                row.get("回单ID") == receipt_id
                and row.get("关联合同") == contract_no
                and row.get("status") not in ("已驳回", "已结清")
            ):
                return row
        return None

    def _create_settle_todo(
        self,
        receipt: dict[str, Any],
        contract: dict[str, Any],
        debt: float,
        operator: str,
    ) -> dict[str, Any]:
        rows = _store_mod.store.rows("early_settle")
        todo = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "status": "待审批",
            "pending": True,
            "abnormal": False,
            "关联合同": contract.get("合同编号"),
            "剩余本金": f"{debt:.2f}",
            "申请日期": _today(),
            "违约金": "0",
            "实还日期": "—",
            "处理状态": "待确认结清",
            "经办人员": operator,
            # 还款管理确认的回单凭据，随提前结清待办保留，确认时据此核销。
            "回单ID": int(receipt.get("id", 0)),
            "回单编号": receipt.get("回单编号", ""),
            "回单金额": to_amount(receipt.get("回单金额")),
            "回单到账日期": receipt.get("到账日期", ""),
            "认领时欠款": debt,
            "备注说明": (
                f"回单{receipt.get('回单编号')}认领生成，付款方{receipt.get('付款方', '')}，"
                f"认领时欠款{debt:.2f}元，待确认结清"
            ),
        }
        rows.append(todo)
        return todo
