# -*- coding: utf-8 -*-
"""Librarian Agent 的 LangGraph 状态图。

START → load_context → classify_question
      → (help → generate_answer) / retrieve_context → generate_answer
      → save_memory → END
"""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from ...core.memory import get_memory_saver
from . import nodes
from .state import LibrarianState

_compiled_graph: Any = None
_compiled_saver: Any = None


def build_librarian_graph() -> Any:
    builder = StateGraph(LibrarianState)
    builder.add_node("load_context", nodes.load_context)
    builder.add_node("classify_question", nodes.classify_question)
    builder.add_node("retrieve_context", nodes.retrieve_context)
    builder.add_node("generate_answer", nodes.generate_answer)
    builder.add_node("save_memory", nodes.save_memory)

    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "classify_question")
    builder.add_conditional_edges(
        "classify_question",
        nodes.route_after_classify,
        {"generate_answer": "generate_answer", "retrieve_context": "retrieve_context"},
    )
    builder.add_edge("retrieve_context", "generate_answer")
    builder.add_edge("generate_answer", "save_memory")
    builder.add_edge("save_memory", END)

    saver = get_memory_saver("librarian")
    return builder.compile(checkpointer=saver)


def get_librarian_graph() -> Any:
    global _compiled_graph, _compiled_saver
    saver = get_memory_saver("librarian")
    if _compiled_graph is None or _compiled_saver is not saver:
        _compiled_graph = build_librarian_graph()
        _compiled_saver = saver
    return _compiled_graph
