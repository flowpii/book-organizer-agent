# -*- coding: utf-8 -*-
"""规则层：标题模式、责任方式、体裁结构、硬约束、一致性奖励、短评关键词信号。

规则以“系数”形式作用于融合分：
- 传记标题 / 语录标题：对应类别 ×1.15；
- 编著/编选/汇编等汇编类责任方式：传记 ×0.65（削弱个人专著/传记），语录 ×1.1；
- 目录结构信号（生平+思想+影响且多人物）：传记 ×1.1；
- 一致性奖励：≥2 个高权重来源（来源基础权重 ≥0.7，即中图分类号、BISAC）结论一致 → ×1.2；
- 硬约束：中图一级类目为 F/T/B 且传记证据不足 2 条独立来源时，不允许“传记”排第一。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from .models import EvidenceItem, RuleResult, source_base_weight
from .taxonomy import category_keywords

# ---------------------------------------------------------------------- 标题模式
_BIO_CONTAINS_RE = re.compile(r"(评传|自传|回忆录|大传|年谱|传记|小传|画传|人物志)")
_BIO_FICTION_SUFFIX_RE = re.compile(
    r"(水浒传|英雄传|正传|外传|全传|传奇|演义|公案|白蛇传|封神传|儿女英雄传|说岳全传)$"
)
_QUOTE_TITLE_RE = re.compile(
    r"(语录|箴言|名言|金句|警句|格言|演讲录|谈话录|对话录|如是说|微言|(?:[^，,。！？!?]{1,12})的话)"
)
_RESP_COMPILE_RE = re.compile(
    r"(?:^|[.\s_\-—（(\[【])(编著|主编|编选|选编|汇编|编译|整理|编)(?:$|[.\s_\-—）)\]】])"
)
_RESP_COMPILE_CONTAINS_RE = re.compile(r"(编著|主编|编选|选编|汇编|编译)")
_TOC_PERSON_RE = re.compile(r"(生平|生平简介|人物生平|思想|学术思想|主要思想|影响|历史影响)")

# 一致性奖励的高权重来源阈值（来源基础权重 = site_weight × field_weight）
HIGH_WEIGHT_SOURCE_MIN = 0.70
# 传记独立证据：单条证据权重下限
BIO_EVIDENCE_MIN_WEIGHT = 0.30
# 硬约束触发的中图一级类目
HARD_CONSTRAINT_CLASSES = {"F", "T", "B"}


def detect_title_categories(text: str) -> List[str]:
    """从书名+副标题（整个文件名主干）检测规则类别：传记 / 语录。"""
    text = str(text or "").strip()
    if not text:
        return []
    found: List[str] = []
    bio = bool(_BIO_CONTAINS_RE.search(text))
    if not bio:
        # 以“传”结尾（如“苏东坡传”“史蒂夫·乔布斯传”），排除传统小说名
        stripped = re.sub(r"[.。\s]+$", "", text)
        if stripped.endswith("传") and len(stripped) >= 3 and not _BIO_FICTION_SUFFIX_RE.search(stripped):
            bio = True
    if bio:
        found.append("传记")
    if _QUOTE_TITLE_RE.search(text):
        found.append("语录")
    return found


def detect_compilation(text: str) -> bool:
    """责任方式是否为编著/主编/汇编等（而非“著”）。"""
    text = str(text or "")
    if not text:
        return False
    if _RESP_COMPILE_CONTAINS_RE.search(text):
        return True
    return bool(_RESP_COMPILE_RE.search(text))


def detect_toc_bio_signal(toc_text: str, title: str = "") -> bool:
    """目录结构信号：含“生平+思想+影响”等章节，且书名/目录指向多人（合传/思想评传）。"""
    toc_text = str(toc_text or "")
    if not toc_text:
        return False
    hits = set(_TOC_PERSON_RE.findall(toc_text))
    multi_person = bool(re.search(r"(多人|合传|群像|诸子|百家|人物群像|思想家)", toc_text + " " + str(title or "")))
    has_chapters = bool(re.search(r"(目录|第一章|第二章|第1章|第2章)", toc_text))
    return len(hits) >= 2 and (multi_person or has_chapters)


def extract_review_signals(reviews: List[str]) -> List[Dict[str, Any]]:
    """从豆瓣短评中抽取弱类别信号（关键词命中）。"""
    if not reviews:
        return []
    keywords = category_keywords()
    hits: Dict[str, Dict[str, Any]] = {}
    for review in reviews:
        text = str(review or "")
        if not text:
            continue
        used: List[Tuple[int, int]] = []
        for keyword, cat, degree in keywords:
            if len(keyword) < 2 or keyword not in text:
                continue
            start = text.find(keyword)
            end = start + len(keyword)
            # 已被更长的关键词覆盖则跳过
            if any(s <= start and end <= e for s, e in used):
                continue
            used.append((start, end))
            entry = hits.setdefault(cat, {"category": cat, "hits": 0, "degree": 0.0, "sample": ""})
            entry["hits"] += 1
            entry["degree"] = max(entry["degree"], float(degree))
            if not entry["sample"]:
                entry["sample"] = text[:60]
    signals = sorted(hits.values(), key=lambda x: (x["hits"], x["degree"]), reverse=True)
    return signals[:6]


def _bump(coeffs: Dict[str, float], category: str, factor: float) -> None:
    coeffs[category] = round(coeffs.get(category, 1.0) * factor, 4)


def apply_rules(
    stem: str,
    evidence: List[EvidenceItem],
    *,
    clc_letter: str = "",
    toc_text: str = "",
    reviews: List[str] | None = None,
) -> RuleResult:
    """基于文件名与已映射证据计算规则系数、硬约束条件与短评信号。"""
    result = RuleResult()
    text = str(stem or "")

    result.title_categories = detect_title_categories(text)
    if "传记" in result.title_categories:
        _bump(result.coefficients, "传记", 1.15)
        result.notes.append("标题含传记类字样 → 传记 ×1.15")
    if "语录" in result.title_categories:
        _bump(result.coefficients, "语录", 1.15)
        result.notes.append("标题含语录类字样 → 语录 ×1.15")

    result.is_compilation = detect_compilation(text)
    if result.is_compilation:
        _bump(result.coefficients, "传记", 0.65)
        _bump(result.coefficients, "语录", 1.10)
        result.notes.append("责任方式为编著/编选/汇编 → 传记 ×0.65、语录 ×1.10")

    result.toc_bio_signal = detect_toc_bio_signal(toc_text, text)
    if result.toc_bio_signal:
        _bump(result.coefficients, "传记", 1.10)
        result.notes.append("目录含生平+思想+影响且为多人结构 → 传记 ×1.10")

    # 传记独立证据计数（来源去重）与高权重来源一致性奖励
    bio_sources: List[str] = []
    category_sources: Dict[str, List[str]] = {}
    for item in evidence:
        if not item.category:
            continue
        if item.source not in category_sources.setdefault(item.category, []):
            category_sources[item.category].append(item.source)
        if item.category == "传记" and item.weight >= BIO_EVIDENCE_MIN_WEIGHT and item.source != "llm":
            if item.source not in bio_sources:
                bio_sources.append(item.source)
    result.biography_evidence_count = len(bio_sources)

    for category, sources in category_sources.items():
        high = [s for s in sources if source_base_weight(s) >= HIGH_WEIGHT_SOURCE_MIN]
        if len(high) >= 2:
            _bump(result.coefficients, category, 1.2)
            result.notes.append(
                "高权重来源一致（%s）→ %s ×1.2" % ("、".join(high), category)
            )

    # 硬约束：F/T/B 一级类目下，传记证据不足 2 条独立来源时禁止传记排第一
    letter = str(clc_letter or "").strip().upper()[:1]
    if letter in HARD_CONSTRAINT_CLASSES:
        result.hard_constraint_clc = letter
        if result.biography_evidence_count < 2:
            result.notes.append(
                "中图一级类目为 %s 且独立传记证据不足 2 条 → 传记不得排第一" % letter
            )
        else:
            result.notes.append(
                "中图一级类目为 %s 但已有 %d 条独立传记证据 → 不触发硬约束"
                % (letter, result.biography_evidence_count)
            )

    result.review_signals = extract_review_signals(reviews or [])
    return result


__all__ = [
    "apply_rules",
    "detect_title_categories",
    "detect_compilation",
    "detect_toc_bio_signal",
    "extract_review_signals",
]
