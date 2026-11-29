"""提前还款领域服务：回单认领生成待办，确认结清时二次核实后原子核销。

关键规则：
- 待办由还款管理的回单认领生成，回单编号/金额/到账日期等凭据随单保留。
- "确认结清"在全局结算锁内重新核实：待办仍未结清、回单仍处于待确认且绑定本合同、
  合同仍未结清、当前欠款仍与回单金额一致，任一条件不成立都拒绝核销。
- 确认成功后同一笔回单只核销这一份合同；回单、原还款记录与结清凭据都沿原合同保留。
- 两个经办同时提交时，锁与二次核实保证只有一笔回单核销成功。
"""
from __future__ import annotations

from typing import Any

import app.store as _store_mod
from app.services.base import BaseModuleService
from app.services.bank_receipt import find_contract, outstanding_debt, same_amount, to_amount
from app.services.locks import SETTLE_LOCK


class EarlySettleService(BaseModuleService):
    MODULE = "early_settle"
    ENTITY = "提前还款单"
    OPERATION_TERM = "确认结清"
    LIST_FIELDS = [
        "关联合同", "剩余本金", "申请日期", "违约金", "实还日期", "处理状态", "经办人员",
        "回单编号", "回单金额", "回单到账日期", "认领时欠款", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联合同", "剩余本金", "申请日期"]
    STATUS_ORDER = ["草稿", "待审批", "已结清", "已驳回"]
    ACTION_RULES = {
        "审批结清": "已结清",
        "确认结清": "已结清",
        "退回协商": "草稿",
        "执行结清": "已驳回",
    }
    NEGATIVE_ACTIONS: list[str] = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "确认结清":
            return self.confirm_settle(entry_id)
        return super().run_action(entry_id, action)

    def confirm_settle(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """带二次核实的结清：只允许带有效回单凭据的待办核销一份合同。"""
        with SETTLE_LOCK:
            todo = _store_mod.store.find(self.MODULE, entry_id)
            if todo is None:
                return None, f"提前还款单 {entry_id} 不存在或已归档"

            # 1. 待办自身状态核实，已结清的不能重复核销。
            if todo.get("status") == "已结清":
                return None, (
                    f"提前还款单 {entry_id} 已结清"
                    f"（回单{todo.get('回单编号', '—')}），不能重复核销"
                )
            receipt_id = todo.get("回单ID")
            if not receipt_id:
                return None, (
                    f"提前还款单 {entry_id} 缺少还款管理确认的回单凭据，"
                    "请先在还款记录中按回单金额检索并认领"
                )

            # 2. 回单核实：必须仍存在、仍是待确认状态、且绑定的正是本合同。
            receipt = _store_mod.store.find("bank_receipt", int(receipt_id))
            if receipt is None:
                return None, f"回单凭据（ID {receipt_id}）不存在，无法确认结清"
            contract_no = str(todo.get("关联合同") or "")
            if receipt.get("核销状态") == "已分摊":
                return None, (
                    f"回单{receipt.get('回单编号')}已核销合同"
                    f"{receipt.get('认领合同') or '—'}，同一笔到账只准核销一份合同"
                )
            if receipt.get("核销状态") != "待确认" or receipt.get("认领合同") != contract_no:
                return None, (
                    f"回单{receipt.get('回单编号')}当前归属"
                    f"{receipt.get('认领合同') or '待认领'}，与待办合同 {contract_no} 不一致"
                )

            # 3. 合同与当前欠款核实：确认时点重新计算，不认领后发生变化的旧数据。
            contract = find_contract(contract_no)
            if contract is None:
                return None, f"合同 {contract_no} 不存在，无法确认结清"
            if contract.get("status") == "已结清":
                self._release_receipt(receipt, contract_no, reason="合同已由其他回单结清")
                return None, (
                    f"合同 {contract_no} 已通过回单"
                    f"{contract.get('结清回单编号', '另一笔')}结清，本回单不再占用该合同"
                )
            debt = outstanding_debt(contract_no)
            if debt <= 0:
                self._release_receipt(receipt, contract_no, reason="合同已无欠款")
                return None, f"合同 {contract_no} 当前已无欠款，无需用本回单结清"
            if not same_amount(debt, receipt.get("回单金额")):
                return None, (
                    f"合同 {contract_no} 当前欠款 {debt:.2f} 元与回单金额 "
                    f"{to_amount(receipt.get('回单金额')):.2f} 元不一致，拒绝核销"
                )

            # 4. 全部核实通过，执行原子核销：回单 -> 提前还款单 -> 合同 -> 还款记录。
            self._apply_settlement(todo, receipt, contract, debt)
            return todo, (
                f"合同 {contract_no} 已用回单{receipt.get('回单编号')}确认结清，"
                f"核销金额 {debt:.2f} 元，凭据已沿原合同保留"
            )

    # ------------------------------------------------------------------
    def _apply_settlement(
        self,
        todo: dict[str, Any],
        receipt: dict[str, Any],
        contract: dict[str, Any],
        debt: float,
    ) -> None:
        contract_no = str(todo.get("关联合同") or "")
        # 回单标记已核销：同一笔到账到此为止只绑定一份合同。
        receipt["status"] = "已核销"
        receipt["pending"] = False
        receipt["abnormal"] = False
        receipt["核销状态"] = "已分摊"
        receipt["认领合同"] = contract_no

        # 提前还款单落为已结清，完整保留回单凭据与认领/确认时的欠款快照。
        todo["status"] = "已结清"
        todo["pending"] = False
        todo["abnormal"] = False
        todo["处理状态"] = "已回单结清"
        todo["实还日期"] = str(receipt.get("到账日期") or "")
        todo["剩余本金"] = "0"
        todo["确认时欠款"] = debt
        todo["备注说明"] = (
            f"{todo.get('备注说明') or ''} 确认结清时核实当前欠款{debt:.2f}元，"
            f"回单{receipt.get('回单编号')}核销成功"
        ).strip()

        # 合同结清，并记录是哪笔回单完成的结清（原结清凭据沿原合同保留）。
        contract["status"] = "已结清"
        contract["pending"] = False
        contract["abnormal"] = False
        contract["合同状态"] = "已提前结清"
        contract["结清回单编号"] = receipt.get("回单编号", "")
        contract["结清日期"] = str(receipt.get("到账日期") or "")
        contract["备注说明"] = (
            f"{contract.get('备注说明') or ''} 回单{receipt.get('回单编号')}"
            f"（{to_amount(receipt.get('回单金额')):.2f}元）提前结清"
        ).strip()

        # 该合同名下未结清的还款记录逐笔标记结清，实还金额/日期按回单补登，原记录保留。
        for row in _store_mod.store.rows("repayment"):
            if row.get("关联合同") != contract_no or row.get("status") == "已结清":
                continue
            row["status"] = "已结清"
            row["pending"] = False
            row["abnormal"] = False
            row["实还日期"] = str(receipt.get("到账日期") or "")
            row["实还金额"] = row.get("应还金额", 0)
            row["还款方式"] = "回单提前结清"
            row["备注说明"] = (
                f"{row.get('备注说明') or ''} 回单{receipt.get('回单编号')}核销结清"
            ).strip()

    def _release_receipt(self, receipt: dict[str, Any], contract_no: str, *, reason: str) -> None:
        """合同已不可用时释放回单占用，让它能重新检索、认领其他候选合同。"""
        receipt["status"] = "待认领"
        receipt["pending"] = True
        receipt["核销状态"] = "未分摊"
        receipt["认领合同"] = ""
        receipt["认领人员"] = ""
        receipt["认领日期"] = ""
        receipt["备注说明"] = (
            f"{receipt.get('备注说明') or ''} 原认领{contract_no}失效（{reason}），回单退回待认领"
        ).strip()
        for row in _store_mod.store.rows(self.MODULE):
            if row.get("回单ID") == receipt.get("id") and row.get("关联合同") == contract_no:
                row["status"] = "已驳回"
                row["pending"] = False
                row["abnormal"] = True
                row["处理状态"] = "已失效"
                row["备注说明"] = (
                    f"{row.get('备注说明') or ''} {reason}，回单占用已释放"
                ).strip()
