# -*- coding: utf-8 -*-
"""统一图书类别分类机制。

模块：
- taxonomy：统一类别表（闭集）与各来源类别映射（中图分类号 / BISAC / 豆瓣标签 / 百科信息框）；
- models：来源权重表、证据、规则结果、融合结果与最终结果模型；
- providers：豆瓣 / 百度百科 / 原版 BISAC / 书城（预留）证据检索（含超时降级）；
- rules：标题模式、责任方式、体裁结构、硬约束、一致性奖励、短评关键词；
- llm_judge：LLM 初判、标签归一（缓存）、证据裁决、复核投票；
- fusion：融合打分、top-3 筛选、低置信判定与证据链；
- pipeline：分阶段检索编排（阶段 0/1/2/3 + 提前停止 + 结果缓存）。
"""
from .fusion import fuse_categories, evidence_preview
from .models import (
    ClassificationOutcome,
    EvidenceItem,
    FusedCategory,
    LlmVerdict,
    RawSourceResult,
    RuleResult,
    SOURCE_SPECS,
)
from .pipeline import (
    batch_initial_judgments,
    cache_key,
    classify_book,
    reset_classification_cache,
    reset_label_cache,
)
from .taxonomy import CATEGORIES, CATEGORY_SET, is_target_category, map_bisac, map_clc, map_douban_tag

__all__ = [
    "CATEGORIES",
    "CATEGORY_SET",
    "SOURCE_SPECS",
    "ClassificationOutcome",
    "EvidenceItem",
    "FusedCategory",
    "LlmVerdict",
    "RawSourceResult",
    "RuleResult",
    "classify_book",
    "batch_initial_judgments",
    "cache_key",
    "fuse_categories",
    "evidence_preview",
    "is_target_category",
    "map_bisac",
    "map_clc",
    "map_douban_tag",
    "reset_classification_cache",
    "reset_label_cache",
]
