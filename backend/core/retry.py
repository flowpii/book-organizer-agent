# -*- coding: utf-8 -*-
"""轻量重试与兜底工具。

三层兜底思路（参考 EduAgent）：
1. 业务层：节点内部对单本图书的查询/操作失败做隔离，不中断整批任务；
2. Agent 层：图调用失败时按次数重试（指数退避）；
3. 系统层：仍失败则返回友好降级响应，不把异常直接抛给前端。
"""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Optional, Tuple, Type, TypeVar

from .logger import get_logger

T = TypeVar("T")
logger = get_logger(__name__)


async def retry_async(
    func: Callable[[], Awaitable[T]],
    *,
    attempts: int = 2,
    base_delay: float = 0.5,
    retry_on: Tuple[Type[BaseException], ...] = (Exception,),
    on_retry: Optional[Callable[[int, BaseException], None]] = None,
) -> T:
    """执行异步函数，失败时重试 attempts 次（含首次）。"""
    attempts = max(1, int(attempts))
    last_error = None  # type: Optional[BaseException]
    for i in range(attempts):
        try:
            return await func()
        except retry_on as exc:  # type: ignore[misc]
            last_error = exc
            if on_retry is not None:
                try:
                    on_retry(i + 1, exc)
                except Exception:
                    pass
            logger.warning("retry.attempt_failed | attempt=%d/%d error=%s", i + 1, attempts, exc)
            if i < attempts - 1:
                await asyncio.sleep(base_delay * (2 ** i))
    assert last_error is not None
    raise last_error
