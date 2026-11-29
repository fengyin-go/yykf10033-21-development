"""跨模块写操作的串行化锁。

回单认领与提前结清确认都要同时改动回单、提前还款单、合同和还款记录，
两个经办并发提交时必须靠同一把锁把"检查-核销"做成临界区，
保证同一笔回单最多核销一份合同、同一份合同只被结清一次。
"""
from __future__ import annotations

import threading

# 可重入锁：确认结清内部若复用认领逻辑也不会自死锁。
SETTLE_LOCK = threading.RLock()
