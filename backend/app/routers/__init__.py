"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import receipt, resource

# 回单专项路由含固定路径 /api/repayment/receipts，必须先于通配的资源路由注册，
# 否则会被 /api/{module} 动态路径抢先匹配。
ROUTERS = [receipt, resource]
