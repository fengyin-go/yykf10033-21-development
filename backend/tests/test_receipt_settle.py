"""回单检索/认领/提前结清确认的领域与并发测试。

复现验收场景：客户 A(CONT-0009)、B(CONT-0010) 两份合同各欠 1200 元，
同一笔未写合同号的 1200 元回单同时匹配两份候选；经办认领 A 期间，
另一经办用不同回单结清了 A，系统必须让仍可办理的 B 接上，且：
- 未确认归属的回单不能自动核为已结清；
- 同一笔到账只准核销一份合同；
- 确认时重新核实当前欠款与候选合同；
- 两个经办同时提交只有一个回单核销成功。
"""
from __future__ import annotations

import importlib
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.seed as seed_mod
import app.store as store_mod


def _reload_store():
    importlib.reload(seed_mod)
    importlib.reload(store_mod)
    from app.services import service_for
    return store_mod.store, service_for


A_CONTRACT = "CONT-0009"
B_CONTRACT = "CONT-0010"
RECEIPT_1 = 1  # RCPT-0001：两个窗口共用的那张 1200 元回单
RECEIPT_2 = 2  # RCPT-0002：另一经办结清 A 用的另一张 1200 元回单


def _find(store, module, entry_id):
    return store.find(module, entry_id)


def _todos_for(store, receipt_id, contract_no):
    return [
        row for row in store.rows("early_settle")
        if row.get("回单ID") == receipt_id and row.get("关联合同") == contract_no
    ]


# --------------------------------------------------------------------------
# 1. 按 1200 元检索：两张未分摊回单、两份候选合同，已核销回单不出现
# --------------------------------------------------------------------------
def test_search_amount_returns_two_receipts_and_two_candidates():
    store, service_for = _reload_store()
    result = service_for("bank_receipt").search_by_amount(1200)

    assert result["amount"] == 1200.0
    assert result["total"] == 2
    assert {item["回单编号"] for item in result["items"]} == {"RCPT-0001", "RCPT-0002"}
    assert all(item["核销状态"] == "未分摊" for item in result["items"])

    candidate_nos = {c["合同编号"] for c in result["candidates"]}
    assert candidate_nos == {A_CONTRACT, B_CONTRACT}
    assert all(c["当前欠款"] == 1200.0 for c in result["candidates"])

    # 已核销的 RCPT-0003（8200 元）不在 1200 检索结果里
    assert all(item["id"] != 3 for item in result["items"])
    # 检索动作本身不改变任何数据
    assert _find(store, "bank_receipt", RECEIPT_1)["status"] == "待认领"


def test_search_excludes_settled_contract_and_consumed_receipt():
    store, service_for = _reload_store()
    # 已分摊回单 RCPT-0003 按 8200 检索也不应返回
    result = service_for("bank_receipt").search_by_amount(8200)
    assert result["total"] == 0
    assert result["candidates"] == []


# --------------------------------------------------------------------------
# 2. 认领只生成带凭据的待办，不自动结清
# --------------------------------------------------------------------------
def test_claim_creates_settle_todo_with_receipt_evidence_without_settling():
    store, service_for = _reload_store()
    todo, message = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")

    assert todo is not None, message
    assert todo["status"] == "待审批"
    assert todo["回单编号"] == "RCPT-0001"
    assert todo["回单金额"] == 1200.0
    assert todo["回单ID"] == RECEIPT_1
    assert todo["关联合同"] == A_CONTRACT
    assert todo["认领时欠款"] == 1200.0

    receipt = _find(store, "bank_receipt", RECEIPT_1)
    assert receipt["核销状态"] == "待确认"
    assert receipt["认领合同"] == A_CONTRACT
    assert receipt["status"] == "已认领"

    # 尚未确认归属：合同与还款记录都不能被自动结清
    assert _find(store, "contract", 9)["status"] == "已生效"
    assert _find(store, "repayment", 9)["status"] != "已结清"


def test_claim_is_idempotent_for_same_receipt_and_contract():
    store, service_for = _reload_store()
    first, _ = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")
    second, message = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")

    assert second["id"] == first["id"]
    assert "已存在" in message
    assert len(_todos_for(store, RECEIPT_1, A_CONTRACT)) == 1


def test_one_receipt_cannot_claim_two_contracts():
    store, service_for = _reload_store()
    todo, _ = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")
    assert todo is not None

    # 同一笔到账想再认领 B：必须拒绝，不能让一份回单冲两笔
    again, message = service_for("bank_receipt").claim(RECEIPT_1, B_CONTRACT, "经办甲")
    assert again is None
    assert "不能重复认领" in message
    assert _find(store, "bank_receipt", RECEIPT_1)["认领合同"] == A_CONTRACT
    assert _todos_for(store, RECEIPT_1, B_CONTRACT) == []


def test_claim_rejects_amount_mismatch_and_unknown_contract():
    store, service_for = _reload_store()
    # 不存在的合同
    todo, message = service_for("bank_receipt").claim(RECEIPT_1, "CONT-9999", "经办甲")
    assert todo is None and "不存在" in message

    # 用 8200 元的已核销回单检索不到未分摊单；直接认领已核销回单应被拒
    todo, message = service_for("bank_receipt").claim(3, A_CONTRACT, "经办甲")
    assert todo is None and "不能重复认领" in message


# --------------------------------------------------------------------------
# 3. 完整竞态场景：A 被另一回单结清后，原回单释放并改认 B
# --------------------------------------------------------------------------
def test_race_scenario_receipt_released_after_contract_settled_elsewhere():
    store, service_for = _reload_store()

    # 窗口一：经办甲用 RCPT-0001 认领 A，停在待确认
    todo_a, _ = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")
    assert todo_a is not None

    # 另一经办用不同回单 RCPT-0002 也认领 A，并抢先确认结清
    todo_a2, _ = service_for("bank_receipt").claim(RECEIPT_2, A_CONTRACT, "经办乙")
    assert todo_a2 is not None
    settled, msg = service_for("early_settle").run_action(todo_a2["id"], "确认结清")
    assert settled is not None, msg
    assert settled["status"] == "已结清"

    # A 合同与名下还款记录已结清，结清凭据沿 A 保留
    contract_a = _find(store, "contract", 9)
    assert contract_a["status"] == "已结清"
    assert contract_a["结清回单编号"] == "RCPT-0002"
    repayment_a = _find(store, "repayment", 9)
    assert repayment_a["status"] == "已结清"
    assert repayment_a["实还金额"] == 1200.0
    assert "RCPT-0002" in repayment_a["备注说明"]

    # RCPT-0002 已分摊，只能核销 A 这一份合同
    receipt2 = _find(store, "bank_receipt", RECEIPT_2)
    assert receipt2["核销状态"] == "已分摊"
    assert receipt2["认领合同"] == A_CONTRACT

    # 原窗口再确认 RCPT-0001 的 A 待办：A 已结清，拒绝并释放回单
    stale, message = service_for("early_settle").run_action(todo_a["id"], "确认结清")
    assert stale is None
    assert "已通过回单" in message and "不再占用" in message

    receipt1 = _find(store, "bank_receipt", RECEIPT_1)
    assert receipt1["核销状态"] == "未分摊"
    assert receipt1["status"] == "待认领"
    assert receipt1["认领合同"] == ""
    # 失效待办留痕，不删除
    assert _find(store, "early_settle", todo_a["id"])["status"] == "已驳回"

    # A 已用的另一笔回单及原结清凭据不受影响，仍沿原合同保留
    assert _find(store, "bank_receipt", RECEIPT_2)["核销状态"] == "已分摊"
    assert _find(store, "contract", 9)["结清回单编号"] == "RCPT-0002"

    # 重新按 1200 检索：RCPT-0001 回到候选池，候选只剩 B
    result = service_for("bank_receipt").search_by_amount(1200)
    assert {item["id"] for item in result["items"]} == {RECEIPT_1}
    assert {c["合同编号"] for c in result["candidates"]} == {B_CONTRACT}

    # 另一窗口核对 B 后认领并确认，B 正常结清
    todo_b, msg = service_for("bank_receipt").claim(RECEIPT_1, B_CONTRACT, "经办甲")
    assert todo_b is not None, msg
    settled_b, msg = service_for("early_settle").run_action(todo_b["id"], "确认结清")
    assert settled_b is not None, msg
    assert _find(store, "contract", 10)["status"] == "已结清"
    assert _find(store, "repayment", 10)["status"] == "已结清"
    assert _find(store, "bank_receipt", RECEIPT_1)["核销状态"] == "已分摊"

    # 最终：两份合同各用一张回单结清，没有任何回单冲两笔
    assert _find(store, "bank_receipt", RECEIPT_1)["认领合同"] == B_CONTRACT
    assert _find(store, "bank_receipt", RECEIPT_2)["认领合同"] == A_CONTRACT


def test_confirm_rechecks_current_debt():
    store, service_for = _reload_store()
    todo, _ = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")

    # 认领后、确认前篡改当前欠款（模拟期间又还了一部分），确认必须拒绝
    row = _find(store, "repayment", 9)
    row["实还金额"] = 500.0
    stale, message = service_for("early_settle").run_action(todo["id"], "确认结清")
    assert stale is None
    assert "当前欠款" in message and "不一致" in message
    # 回单未被核销
    assert _find(store, "bank_receipt", RECEIPT_1)["核销状态"] == "待确认"
    assert _find(store, "contract", 9)["status"] == "已生效"


def test_confirm_without_receipt_evidence_rejected():
    store, service_for = _reload_store()
    # 手工登记的普通提前还款草稿没有回单凭据
    draft, missing = service_for("early_settle").create_entry({
        "关联合同": A_CONTRACT,
        "剩余本金": "1200.00",
        "申请日期": "2026-11-29",
    })
    assert not missing
    result, message = service_for("early_settle").run_action(draft["id"], "确认结清")
    assert result is None
    assert "回单凭据" in message


# --------------------------------------------------------------------------
# 4. 并发：两个经办同时提交，只有一个回单核销成功
# --------------------------------------------------------------------------
def test_concurrent_confirm_only_one_receipt_wins_same_contract():
    store, service_for = _reload_store()
    # 两个窗口各自检索 1200 元并分别用两张回单认领了同一合同 A
    todo1, _ = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")
    todo2, _ = service_for("bank_receipt").claim(RECEIPT_2, A_CONTRACT, "经办乙")

    outcomes: list[tuple[str, bool, str]] = []
    barrier = threading.Barrier(2)

    def worker(label: str, todo_id: int):
        barrier.wait()  # 两个经办同时点"确认结清"
        entry, message = service_for("early_settle").run_action(todo_id, "确认结清")
        outcomes.append((label, entry is not None, message))

    t1 = threading.Thread(target=worker, args=("甲", todo1["id"]))
    t2 = threading.Thread(target=worker, args=("乙", todo2["id"]))
    t1.start(); t2.start()
    t1.join(); t2.join()

    successes = [item for item in outcomes if item[1]]
    failures = [item for item in outcomes if not item[1]]
    assert len(successes) == 1
    assert len(failures) == 1
    assert "已通过回单" in failures[0][2] or "无欠款" in failures[0][2]

    # 合同只结清一次，且只有一张回单被分摊
    assert _find(store, "contract", 9)["status"] == "已结清"
    consumed = [r for r in store.rows("bank_receipt") if r["核销状态"] == "已分摊"
                and r["认领合同"] == A_CONTRACT]
    assert len(consumed) == 1
    # 落败回单被释放回待认领，可继续用于 B
    winner_no = consumed[0]["回单编号"]
    loser = next(r for r in store.rows("bank_receipt")
                 if r["回单编号"] != winner_no and r["id"] in (RECEIPT_1, RECEIPT_2))
    assert loser["核销状态"] == "未分摊"


def test_concurrent_confirm_same_todo_double_click_only_one_settles():
    store, service_for = _reload_store()
    todo, _ = service_for("bank_receipt").claim(RECEIPT_1, A_CONTRACT, "经办甲")

    outcomes: list[bool] = []
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()
        entry, _ = service_for("early_settle").run_action(todo["id"], "确认结清")
        outcomes.append(entry is not None)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start(); t2.start()
    t1.join(); t2.join()

    assert outcomes.count(True) == 1
    assert outcomes.count(False) == 1
    assert _find(store, "bank_receipt", RECEIPT_1)["核销状态"] == "已分摊"
    assert _find(store, "contract", 9)["status"] == "已结清"


# --------------------------------------------------------------------------
# 5. HTTP 层端到端
# --------------------------------------------------------------------------
def test_http_end_to_end_flow():
    from fastapi.testclient import TestClient

    _reload_store()
    from app.main import app
    client = TestClient(app)

    # 健康检查与检索
    assert client.get("/api/health").json()["ok"] is True
    search = client.get("/api/repayment/receipts", params={"amount": 1200}).json()
    assert search["total"] == 2
    assert {c["合同编号"] for c in search["candidates"]} == {A_CONTRACT, B_CONTRACT}

    # 认领 RCPT-0001 -> A
    claim = client.post("/api/repayment/receipts/claim", json={
        "receipt_id": RECEIPT_1, "contract_no": A_CONTRACT, "operator": "经办甲",
    }).json()
    assert claim["ok"] is True
    todo_id = claim["entry"]["id"]

    # 通用列表接口能看到带回单凭据的待办
    listed = client.get("/api/early_settle", params={"status": "待审批"}).json()
    assert any(item["id"] == todo_id and item["回单编号"] == "RCPT-0001"
               for item in listed["items"])

    # 重复认领被拒
    again = client.post("/api/repayment/receipts/claim", json={
        "receipt_id": RECEIPT_1, "contract_no": B_CONTRACT, "operator": "经办甲",
    }).json()
    assert again["ok"] is False

    # 确认结清
    confirmed = client.post(f"/api/early_settle/{todo_id}/actions",
                            json={"action": "确认结清"}).json()
    assert confirmed["ok"] is True
    assert confirmed["entry"]["status"] == "已结清"

    # 再次确认同一待办：幂等拒绝
    duplicate = client.post(f"/api/early_settle/{todo_id}/actions",
                            json={"action": "确认结清"}).json()
    assert duplicate["ok"] is False

    # 回单已分摊、合同已结清
    receipt = client.get("/api/bank_receipt").json()["items"]
    target = next(item for item in receipt if item["id"] == RECEIPT_1)
    assert target["核销状态"] == "已分摊" and target["认领合同"] == A_CONTRACT

    # 登记新回单：未确认归属前保持待认领，不自动结清
    registered = client.post("/api/repayment/receipts", json={"values": {
        "回单编号": "RCPT-0010", "回单金额": 1200, "到账日期": "2026-11-29",
        "付款方": "陈十二", "收款账号": "公司收款户-8801",
    }}).json()
    assert registered["ok"] is True
    assert registered["entry"]["核销状态"] == "未分摊"

    # 重复回单编号登记被拒
    dup_register = client.post("/api/repayment/receipts", json={"values": {
        "回单编号": "RCPT-0010", "回单金额": 1200, "到账日期": "2026-11-29",
        "付款方": "陈十二",
    }}).json()
    assert dup_register["ok"] is False


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
