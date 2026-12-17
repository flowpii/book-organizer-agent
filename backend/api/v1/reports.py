# -*- coding: utf-8 -*-
"""整理报告接口。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status

from ...db import store
from ..deps import get_current_user

router = APIRouter()


@router.get("")
def list_reports(
    limit: int = 50,
    session_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    reports = store.list_reports(
        user_id=user_id, limit=max(1, min(int(limit), 200)), session_id=session_id
    )
    return {"reports": reports, "total": len(reports)}


@router.get("/{report_id}")
def get_report(
    report_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    report = store.get_report(report_id, user_id=user_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="报告不存在")
    return {"report": report}
