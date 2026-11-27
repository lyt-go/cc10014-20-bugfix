"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, start_permit

# 专用固定路径必须先于通用 /api/{module} 资源路由注册，避免被动态路径抢先匹配。
ROUTERS = [start_permit, resource]
