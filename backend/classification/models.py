# -*- coding: utf-8 -*-
"""分类证据与结果的数据模型、来源权重表。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------- 来源权重表
# 证据权重 = 站点权重 × 字段类型权重 × 匹配强度（× 来源对类别的匹配度）。
# 证据可信度主要取决于字段类型（编目分类 > 标签 > 书评文本 > LLM 推断）。
SOURCE_SPECS: Dict[str, Dict[str, Any]] = {
    "clc": {
        "label": "中图分类号",
        "site_weight": 0.90,
        "field_weight": 0.90,
    },
    "bisac": {
        "label": "原版 BISAC/ONIX",
        "site_weight": 0.85,
        "field_weight": 0.85,
    },
    "baike": {
        "label": "百度百科信息框",
        "site_weight": 0.60,
        "field_weight": 0.60,
    },
    "douban_tags": {
        "label": "豆瓣常用标签",
        "site_weight": 0.70,
        "field_weight": 0.60,
    },
    "bookstore": {
        "label": "书城分类",
        "site_weight": 0.50,
        "field_weight": 0.50,
    },
    "douban_reviews": {
        "label": "豆瓣书评/短评",
        "site_weight": 0.60,
        "field_weight": 0.30,
    },
    "llm": {
        "label": "LLM 推断",
        "site_weight": 0.50,
        "field_weight": 0.50,
    },
}

# 匹配强度：本地图书与证据所指向图书的匹配方式
MATCH_STRENGTH_ISBN = 1.0          # ISBN 精确匹配
MATCH_STRENGTH_TITLE_AUTHOR = 0.9  # 书名 + 作者匹配
MATCH_STRENGTH_TITLE_FUZZY = 0.6   # 仅书名模糊匹配


def source_label(source: str) -> str:
    return str((SOURCE_SPECS.get(source) or {}).get("label") or source)


def source_base_weight(source: str) -> float:
    spec = SOURCE_SPECS.get(source) or {}
    return float(spec.get("site_weight", 0.5)) * float(spec.get("field_weight", 0.5))


def source_site_weight(source: str) -> float:
    return float((SOURCE_SPECS.get(source) or {}).get("site_weight", 0.5))


@dataclass
class EvidenceItem:
    """一条已映射到目标类别的证据。"""

    source: str
    category: str
    raw_category: str = ""
    match_strength: float = MATCH_STRENGTH_TITLE_AUTHOR
    match_degree: float = 1.0
    detail: str = ""
    source_url: str = ""
    field: str = ""            # 来源内的字段名，如“类别/题材/标签”

    @property
    def weight(self) -> float:
        return source_base_weight(self.source) * float(self.match_strength) * float(self.match_degree)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "source_label": source_label(self.source),
            "field": self.field,
            "raw_category": self.raw_category,
            "category": self.category,
            "match_strength": round(float(self.match_strength), 4),
            "match_degree": round(float(self.match_degree), 4),
            "weight": round(self.weight, 4),
            "detail": self.detail,
            "source_url": self.source_url,
        }


@dataclass
class RawSourceResult:
    """一个证据来源的原始检索结果（尚未映射到目标类别）。"""

    source: str
    found: bool = False
    # 原始类别项：dict(raw=原始文本, field=字段名或标签序号, detail=补充说明)
    raw_items: List[Dict[str, Any]] = field(default_factory=list)
    match_strength: float = MATCH_STRENGTH_TITLE_AUTHOR
    notes: List[str] = field(default_factory=list)
    # 元数据（豆瓣详情等）
    metadata: Dict[str, Any] = field(default_factory=dict)
    source_url: str = ""


@dataclass
class LlmVerdict:
    """LLM 裁决/复核输出。"""

    scores: Dict[str, float] = field(default_factory=dict)
    evidence: Dict[str, List[str]] = field(default_factory=dict)
    book_type: str = "其他"
    uncertainty: str = "medium"
    reason: str = ""


@dataclass
class RuleResult:
    """规则层输出。"""

    title_categories: List[str] = field(default_factory=list)
    is_compilation: bool = False
    toc_bio_signal: bool = False
    hard_constraint_clc: str = ""      # 触发硬约束的中图一级类目字母：F / T / B
    biography_evidence_count: int = 0  # 独立传记证据条数
    coefficients: Dict[str, float] = field(default_factory=dict)  # 类别 → 规则系数
    notes: List[str] = field(default_factory=list)
    review_signals: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class FusedCategory:
    category: str
    fused: float
    raw: float
    evidence_weight: float
    llm_score: float
    rule_coefficient: float
    sources: List[str] = field(default_factory=list)
    chain: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category,
            "score": round(self.fused, 4),
            "raw": round(self.raw, 4),
            "evidence_weight": round(self.evidence_weight, 4),
            "llm_score": round(self.llm_score, 4),
            "rule_coefficient": round(self.rule_coefficient, 4),
            "sources": list(self.sources),
            "evidence_chain": list(self.chain),
        }


@dataclass
class ClassificationOutcome:
    """一次分类的最终结果（与引擎 Classification 字段兼容，供节点层直接使用）。"""

    parsed: Any
    status: str  # classified / unmatched / untagged / error
    categories: List[str] = field(default_factory=list)
    match: Any = None
    tags: List[str] = field(default_factory=list)
    message: str = ""
    error: Optional[str] = None

    # 扩展信息
    low_confidence: bool = False
    confidence: str = "high"  # high / low
    book_type: str = ""
    evidence_chain: List[Dict[str, Any]] = field(default_factory=list)
    rules: List[str] = field(default_factory=list)
    debug: Dict[str, Any] = field(default_factory=dict)
