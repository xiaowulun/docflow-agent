"""
Feishu 状态接口
"""

from fastapi import APIRouter

from apps.api.app.services.feishu_bot import get_feishu_bot_service

router = APIRouter()


@router.get("/status")
async def get_feishu_status():
    return get_feishu_bot_service().status()
