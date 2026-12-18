# -*- coding: utf-8 -*-
"""融合打分与输出。

融合分(c) = 归一化[ Σ 各来源证据权重 × 该来源对 c 的匹配度 + LLM 分 × 0.5 ] × 规则系数
其中单条证据权重 = 站点权重 × 字段类型权重 × 匹配强度 × 来源对类别的匹配度，
归一化为截断到 [0, 1]（即 min(1.0, raw)）。

输出规则：
- 保留 融合分 ≥ 0.35 且 ≥ top × 0.4 的类别，按分数降序最多 3 个（受 max_tags 限制）；
- 硬约束：中图一级类目 F/T/B 且独立传记证据 < 2 条时，“传记”不得排第一；
- 低置信：最高分 < 0.5，或 top1 与 top2 差距 < 0.1 且证据来源互相冲突；
- 始终保留每类证据链（来源 → 原始类别 → 目标类别 → 匹配度 → 权重 → 分数）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .models import (
    EvidenceItem,
    FusedCategory,
    LlmVerdict,
    RuleResult,
    source_base_weight,
    source_label,
)

MIN_FUSED_SCORE = 0.35
TOP_RATIO = 0.4
MAX_OUTPUT_CATEGORIES = 3
LOW_CONF_TOP = 0.5
LOW_CONF_GAP = 0.1
LLM_SCORE_WEIGHT = 0.5
CONFLICT_EVIDENCE_MIN_WEIGHT = 0.3
CONFLICT_HIGH_SOURCE_MIN = 0.5


def fuse_categories(
    evidence: List[EvidenceItem],
    verdict: Optional[LlmVerdict],
    rules: RuleResult,
    *,
    max_categories: int = 3,
    min_fused: float = MIN_FUSED_SCORE,
    top_ratio: float = TOP_RATIO,
) -> Tuple[List[FusedCategory], List[FusedCategory], bool, bool, List[str]]:
    """返回 (入选类别列表, 全部候选列表, 是否低置信, 是否硬约束降级, 低置信原因)。"""
    llm_scores = verdict.scores if verdict is not None else {}
    llm_evidence = verdict.evidence if verdict is not None else {}

    order: List[str] = []
    chains: Dict[str, List[Dict[str, Any]]] = {}

    def _ensure(cat: str) -> None:
        if cat not in chains:
            chains[cat] = []
            order.append(cat)

    for item in evidence:
        if not item.category:
            continue
        _ensure(item.category)
        chains[item.category].append(item.to_dict())

    for cat, score in llm_scores.items():
        if score <= 0:
            continue
        _ensure(cat)
        chains[cat].append({
            "source": "llm",
            "source_label": source_label("llm"),
            "field": "裁决",
            "raw_category": "LLM 裁决",
            "category": cat,
            "match_strength": 1.0,
            "match_degree": round(float(score), 4),
            "weight": round(float(score) * LLM_SCORE_WEIGHT, 4),
            "detail": "；".join(llm_evidence.get(cat, [])[:3]),
            "source_url": "",
            "llm_evidence": list(llm_evidence.get(cat, [])),
        })

    all_candidates: List[FusedCategory] = []
    for idx, cat in enumerate(order):
        evidence_weight = sum(
            item.weight for item in evidence if item.category == cat
        )
        llm_score = float(llm_scores.get(cat, 0.0))
        raw = evidence_weight + llm_score * LLM_SCORE_WEIGHT
        if raw <= 0:
            continue
        coeff = float(rules.coefficients.get(cat, 1.0))
        fused = max(0.0, min(1.0, min(1.0, raw) * coeff))
        sources: List[str] = []
        for item in evidence:
            if item.category == cat and item.source not in sources:
                sources.append(item.source)
        if llm_score > 0 and "llm" not in sources:
            sources.append("llm")
        all_candidates.append(FusedCategory(
            category=cat,
            fused=fused,
            raw=raw,
            evidence_weight=evidence_weight,
            llm_score=llm_score,
            rule_coefficient=coeff,
            sources=sources,
            chain=chains.get(cat, []),
        ))

    all_candidates.sort(
        key=lambda fc: (-fc.fused, -fc.raw, -len(fc.chain), order.index(fc.category))
    )
    if not all_candidates:
        return [], [], True, False, ["无任何证据或 LLM 分数"]

    top = all_candidates[0].fused
    cutoff = max(min_fused, top * top_ratio)
    selected = [fc for fc in all_candidates if fc.fused >= cutoff - 1e-9]
    selected = selected[: max(0, int(max_categories))]

    hard_demoted = False
    if (
        rules.hard_constraint_clc
        and rules.biography_evidence_count < 2
        and selected
        and selected[0].category == "传记"
    ):
        other_idx = next(
            (i for i, fc in enumerate(selected) if fc.category != "传记"), None
        )
        if other_idx is not None:
            bio = selected.pop(0)
            selected.insert(other_idx, bio)
            hard_demoted = True
        else:
            # 只有传记一个类别时，按硬约束不输出（退回未分类/补检索）
            selected = []
            hard_demoted = True

    low_confidence = False
    low_reasons: List[str] = []
    if not selected:
        low_confidence = True
        low_reasons.append("无类别达到融合阈值")
    else:
        if selected[0].fused < LOW_CONF_TOP:
            low_confidence = True
            low_reasons.append(
                "最高融合分 %.2f 低于 %.2f" % (selected[0].fused, LOW_CONF_TOP)
            )
        if len(selected) >= 2 and (selected[0].fused - selected[1].fused) < LOW_CONF_GAP:
            if _sources_conflict(selected[0], selected[1], evidence):
                low_confidence = True
                low_reasons.append(
                    "top2 差距 %.2f 且证据来源冲突" % (selected[0].fused - selected[1].fused)
                )
    return selected, all_candidates, low_confidence, hard_demoted, low_reasons


def _sources_conflict(
    first: FusedCategory, second: FusedCategory, evidence: List[EvidenceItem]
) -> bool:
    """两个候选类别分别有高权重来源（来源基础权重 ≥ 0.5，即 CLC/BISAC）支持且来源互不重合。"""
    def _high_sources(cat: str) -> List[str]:
        out: List[str] = []
        for item in evidence:
            if item.category != cat:
                continue
            if not item.source.startswith("llm") and source_base_weight(item.source) >= CONFLICT_HIGH_SOURCE_MIN:
                if item.source not in out:
                    out.append(item.source)
        return out

    a = _high_sources(first.category)
    b = _high_sources(second.category)
    if not a or not b:
        return False
    return not (set(a) & set(b))


def evidence_preview(evidence: List[EvidenceItem]) -> Tuple[str, float, float]:
    """用于提前停止的粗略证据预览：返回 (最高类别, 最高分, 领先幅度)。"""
    totals: Dict[str, float] = {}
    for item in evidence:
        if item.category:
            totals[item.category] = totals.get(item.category, 0.0) + item.weight
    if not totals:
        return "", 0.0, 0.0
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    top_cat, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    return top_cat, min(1.0, top), max(0.0, min(1.0, top) - min(1.0, second))


__all__ = [
    "fuse_categories",
    "evidence_preview",
    "MIN_FUSED_SCORE",
    "TOP_RATIO",
    "LOW_CONF_TOP",
    "LOW_CONF_GAP",
    "LLM_SCORE_WEIGHT",
]
