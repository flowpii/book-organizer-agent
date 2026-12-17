# -*- coding: utf-8 -*-
"""Organizer Agent 的 LangGraph 状态图。

START → load_context → scan_directory
      → (error/empty → generate_response) / classify_books
      → (error → generate_response) / evaluate_plan → generate_plan
      → (无可执行 → generate_response)
      → (auto_confirm → execute_plan) / await_confirm [interrupt HitL]
      → (confirm → execute_plan / cancel → generate_response)
execute_plan → generate_report → save_report → save_memory → END
generate_response → save_memory → END
"""
from __future__ import annotations

from typing import Any, Optional

from langgraph.graph import END, START, StateGraph

from ...core.memory import get_memory_saver
from . import nodes
from .state import OrganizerState

_compiled_graph: Any = None
_compiled_saver: Any = None


def build_organizer_graph() -> Any:
    builder = StateGraph(OrganizerState)

    builder.add_node("load_context", nodes.load_context)
    builder.add_node("scan_directory", nodes.scan_directory)
    builder.add_node("classify_books", nodes.classify_books)
    builder.add_node("evaluate_plan", nodes.evaluate_plan)
    builder.add_node("generate_plan", nodes.generate_plan)
    builder.add_node("await_confirm", nodes.await_confirm)
    builder.add_node("execute_plan", nodes.execute_plan)
    builder.add_node("generate_report", nodes.generate_report)
    builder.add_node("generate_response", nodes.generate_response)
    builder.add_node("save_report", nodes.save_report)
    builder.add_node("save_memory", nodes.save_memory)

    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "scan_directory")
    builder.add_conditional_edges(
        "scan_directory",
        nodes.route_after_scan,
        {"generate_response": "generate_response", "classify_books": "classify_books"},
    )
    builder.add_conditional_edges(
        "classify_books",
        nodes.route_after_classify,
        {"generate_response": "generate_response", "evaluate_plan": "evaluate_plan"},
    )
    builder.add_edge("evaluate_plan", "generate_plan")
    builder.add_conditional_edges(
        "generate_plan",
        nodes.route_after_plan,
        {
            "generate_response": "generate_response",
            "await_confirm": "await_confirm",
            "execute_plan": "execute_plan",
        },
    )
    builder.add_conditional_edges(
        "await_confirm",
        nodes.route_after_confirm,
        {"execute_plan": "execute_plan", "generate_response": "generate_response"},
    )
    builder.add_edge("execute_plan", "generate_report")
    builder.add_edge("generate_report", "save_report")
    builder.add_edge("save_report", "save_memory")
    builder.add_edge("generate_response", "save_memory")
    builder.add_edge("save_memory", END)

    saver = get_memory_saver("organizer")
    return builder.compile(checkpointer=saver)


def get_organizer_graph() -> Any:
    """懒加载并缓存编译后的状态图；记忆 saver 被重置时自动重建。"""
    global _compiled_graph, _compiled_saver
    saver = get_memory_saver("organizer")
    if _compiled_graph is None or _compiled_saver is not saver:
        _compiled_graph = build_organizer_graph()
        _compiled_saver = saver
    return _compiled_graph
