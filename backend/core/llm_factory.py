# -*- coding: utf-8 -*-
"""可选 LLM 工厂。

未配置 DEEPSEEK_API_KEY 时全部功能走确定性的规则模式；
配置后仅用于意图路由兜底与图书助手回答润色，任何异常都会静默降级。
"""
from __future__ import annotations

from typing import Optional

from ..config import get_settings
from .logger import get_logger

logger = get_logger(__name__)


def llm_enabled() -> bool:
    return bool(get_settings().llm_enabled)


async def llm_complete(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.0,
    max_tokens: int = 900,
    model: Optional[str] = None,
) -> Optional[str]:
    """调用 OpenAI 兼容的对话接口；未启用或失败时返回 None。"""
    cfg = get_settings()
    if not cfg.llm_enabled or not cfg.llm_api_key:
        return None
    try:
        from langchain_core.messages import HumanMessage, SystemMessage
        from langchain_openai import ChatOpenAI

        llm = ChatOpenAI(
            model=model or cfg.llm_model,
            api_key=cfg.llm_api_key,
            base_url=cfg.llm_base_url,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=30,
            max_retries=1,
        )
        resp = await llm.ainvoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ])
        content = getattr(resp, "content", "")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) if isinstance(part, dict) else str(part)
                for part in content
            )
        text = str(content or "").strip()
        return text or None
    except Exception as exc:  # 任何异常都降级为规则模式
        logger.warning("llm.call_failed | error=%s", exc)
        return None
