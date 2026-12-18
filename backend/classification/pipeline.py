# -*- coding: utf-8 -*-
"""分类管线编排：解析信息 → 初判 → 分阶段检索 → 证据映射 → 规则层 → LLM 裁决/复核 → 融合输出。

阶段：
- 阶段 0：有 ISBN → 豆瓣 ISBN 精确匹配（匹配强度 1.0）；命中的条目详情提供原作名/出版社等；
- 阶段 1：总是用中文书名（+作者）查豆瓣（标签/短评），联网开启时并发查百度百科信息框与书城分类；
- 阶段 2：初判为译作或阶段 1 证据最高分 < 0.5 时，用豆瓣详情中的“原作名”（绝不由 LLM 猜测）
  和 ISBN 查 Google Books / OpenLibrary 获取原版 BISAC/主题分类；
- 阶段 3：LLM 裁决后若不确定性高或 top2 融合分差 < 0.1，换提示词复核投票（仍不确定则标记低置信）。

提前停止：阶段 1 后证据最高分 ≥ 0.8 且领先 ≥ 0.2 时不再做阶段 2。
缓存：按 ISBN 或 书名+作者 缓存最终结果（低置信结果不缓存）。
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import get_settings
from ..core import llm_factory
from ..core.logger import get_logger
from . import fusion, llm_judge, providers
from .models import (
    MATCH_STRENGTH_TITLE_AUTHOR,
    ClassificationOutcome,
    EvidenceItem,
    LlmVerdict,
    RawSourceResult,
    source_base_weight,
)
from .rules import apply_rules, extract_review_signals
from .taxonomy import (
    clc_class_letter,
    map_baike_value,
    map_bisac,
    map_clc,
    map_douban_tag,
)

logger = get_logger(__name__)

# 豆瓣标签按原顺序的显著性衰减（前几位更能代表图书类别）
_TAG_SALIENCE = (1.0, 0.97, 0.94, 0.85, 0.70, 0.50, 0.30)
_EARLY_STOP_TOP = 0.80
_EARLY_STOP_LEAD = 0.20
_STAGE2_EVIDENCE_THRESHOLD = 0.50
_CACHE_VERSION = "cls:v2"

_RESULT_CACHE: Any = None
_RESULT_CACHE_PATH = ""


def reset_classification_cache() -> None:
    """清空结果缓存对象（测试隔离用）。"""
    global _RESULT_CACHE, _RESULT_CACHE_PATH
    _RESULT_CACHE = None
    _RESULT_CACHE_PATH = ""


def _get_result_cache():
    global _RESULT_CACHE, _RESULT_CACHE_PATH
    settings = get_settings()
    try:
        path = str(Path(settings.data_dir) / "classification_cache.json")
    except Exception:
        return None
    if _RESULT_CACHE is None or _RESULT_CACHE_PATH != path:
        from book_organizer.cache import JsonCache

        _RESULT_CACHE = JsonCache(path=path, enabled=True)
        _RESULT_CACHE_PATH = path
    return _RESULT_CACHE


def cache_key(parsed: Any) -> str:
    from book_organizer.textutil import normalize_compare

    isbn = re.sub(r"\D", "", str(getattr(parsed, "isbn", "") or ""))
    if isbn:
        return "%s:isbn:%s" % (_CACHE_VERSION, isbn)
    title = normalize_compare(
        getattr(parsed, "title", "") or getattr(parsed, "clean_stem", "")
        or getattr(parsed, "stem", "")
    )
    author = normalize_compare(getattr(parsed, "author", "") or "")
    return "%s:book:%s|%s" % (_CACHE_VERSION, title, author)


def _suggestion_to_dict(suggestion: Any) -> Dict[str, str]:
    return {
        "subject_id": str(getattr(suggestion, "subject_id", "") or ""),
        "title": str(getattr(suggestion, "title", "") or ""),
        "author": str(getattr(suggestion, "author", "") or ""),
        "year": str(getattr(suggestion, "year", "") or ""),
        "url": str(getattr(suggestion, "url", "") or ""),
    }


def _outcome_to_cache(outcome: ClassificationOutcome) -> Dict[str, Any]:
    match = None
    if outcome.match is not None:
        match = {
            "suggestion": _suggestion_to_dict(outcome.match.suggestion),
            "score": float(getattr(outcome.match, "score", 0.0) or 0.0),
            "title_score": float(getattr(outcome.match, "title_score", 0.0) or 0.0),
            "author_score": getattr(outcome.match, "author_score", None),
        }
    return {
        "status": outcome.status,
        "categories": list(outcome.categories),
        "low_confidence": bool(outcome.low_confidence),
        "book_type": outcome.book_type,
        "message": outcome.message,
        "tags": list(outcome.tags),
        "match": match,
        "evidence_chain": outcome.evidence_chain,
        "rules": outcome.rules,
    }


def _outcome_from_cache(parsed: Any, data: Dict[str, Any]) -> ClassificationOutcome:
    from book_organizer.models import MatchInfo, Suggestion

    match = None
    raw_match = data.get("match")
    if isinstance(raw_match, dict):
        try:
            suggestion = Suggestion(**(raw_match.get("suggestion") or {}))
            match = MatchInfo(
                suggestion=suggestion,
                score=float(raw_match.get("score") or 0.0),
                title_score=float(raw_match.get("title_score") or 0.0),
                author_score=raw_match.get("author_score"),
            )
        except Exception:
            match = None
    return ClassificationOutcome(
        parsed=parsed,
        status=str(data.get("status") or "unmatched"),
        categories=list(data.get("categories") or []),
        match=match,
        tags=list(data.get("tags") or []),
        message=str(data.get("message") or ""),
        low_confidence=bool(data.get("low_confidence")),
        confidence="low" if data.get("low_confidence") else "high",
        book_type=str(data.get("book_type") or ""),
        evidence_chain=list(data.get("evidence_chain") or []),
        rules=list(data.get("rules") or []),
        debug={"cached": True},
    )


def _book_info(parsed: Any) -> Dict[str, Any]:
    return {
        "filename": getattr(parsed, "filename", "") or "",
        "title": getattr(parsed, "title", "") or "",
        "author": getattr(parsed, "author", "") or "",
        "isbn": getattr(parsed, "isbn", "") or "",
        "stem": getattr(parsed, "stem", "") or "",
        "clean_stem": getattr(parsed, "clean_stem", "") or "",
    }


def _salience(rank: int) -> float:
    if rank < len(_TAG_SALIENCE):
        return _TAG_SALIENCE[rank]
    return 0.25


async def _map_sources(
    raw_results: List[RawSourceResult],
    parsed: Any,
    *,
    use_llm: bool,
) -> Tuple[List[EvidenceItem], List[str], List[str], List[str], List[Dict[str, Any]]]:
    """把各来源原始类别映射为目标类别证据。

    返回 (证据列表, 清洗后的豆瓣标签, 豆瓣短评, 中图分类号列表, LLM 归一调试信息)。
    """
    from book_organizer.classifier import clean_tags

    items: List[EvidenceItem] = []
    cleaned_tags: List[str] = []
    reviews: List[str] = []
    clc_codes: List[str] = []
    pending: List[Dict[str, Any]] = []
    unknown_terms: List[str] = []
    douban_strength = 0.0

    def _add(source: str, category: str, raw: str, *, strength: float, degree: float,
             detail: str, url: str, field: str) -> None:
        items.append(EvidenceItem(
            source=source,
            category=category,
            raw_category=raw,
            match_strength=strength,
            match_degree=max(0.0, min(1.0, degree)),
            detail=detail,
            source_url=url,
            field=field,
        ))

    def _queue(source: str, raw: str, *, strength: float, scale: float,
               detail: str, url: str, field: str) -> None:
        pending.append({
            "source": source, "raw": raw, "strength": strength, "scale": scale,
            "detail": detail, "url": url, "field": field,
        })
        if raw not in unknown_terms:
            unknown_terms.append(raw)

    for res in raw_results:
        if res is None or not res.found:
            continue
        source = res.source
        meta = res.metadata or {}

        if source == "douban_tags":
            douban_strength = float(res.match_strength or 0.0)
            raw_tags = [str(it.get("raw") or "") for it in res.raw_items]
            cleaned = clean_tags(
                raw_tags,
                titles=[getattr(parsed, "title", ""), meta.get("title", "")],
                authors=[getattr(parsed, "author", ""), meta.get("author", "")],
            )
            # 返回给前端的 tags 保持豆瓣原始标签（与旧版一致）；证据映射用清洗后的标签
            cleaned_tags = list(raw_tags)
            for rank, tag in enumerate(cleaned):
                mapped = map_douban_tag(tag)
                salience = _salience(rank)
                detail = "豆瓣标签 #%d「%s」" % (rank + 1, tag)
                if mapped:
                    for cat, degree in mapped:
                        _add(source, cat, tag, strength=douban_strength,
                             degree=degree * salience, detail=detail,
                             url=res.source_url, field="常用标签")
                else:
                    _queue(source, tag, strength=douban_strength, scale=salience,
                           detail=detail, url=res.source_url, field="常用标签")
            reviews = list(meta.get("reviews") or [])
            continue

        if source == "clc":
            for it in res.raw_items:
                raw = str(it.get("raw") or "").strip()
                if not raw:
                    continue
                clc_codes.append(raw)
                mapped = map_clc(raw)
                detail = "%s（%s）" % (it.get("detail") or "中图分类号", raw)
                if mapped:
                    for cat, degree in mapped:
                        _add(source, cat, raw, strength=float(res.match_strength),
                             degree=degree, detail=detail, url=res.source_url,
                             field=it.get("field") or "中图分类号")
                else:
                    _queue(source, raw, strength=float(res.match_strength), scale=1.0,
                           detail=detail, url=res.source_url,
                           field=it.get("field") or "中图分类号")
            continue

        mapper = map_douban_tag if source == "bookstore" else None
        for it in res.raw_items:
            raw = str(it.get("raw") or "").strip()
            if not raw:
                continue
            degree_scale = 1.0
            if source == "bisac":
                mapped = map_bisac(raw)
            elif source == "baike":
                mapped = map_baike_value(raw)
            else:
                mapped = mapper(raw) if mapper else []
            detail = it.get("detail") or source
            if mapped:
                for cat, degree in mapped:
                    _add(source, cat, raw, strength=float(res.match_strength),
                         degree=degree * degree_scale, detail=detail,
                         url=res.source_url, field=it.get("field") or "")
            else:
                _queue(source, raw, strength=float(res.match_strength),
                       scale=degree_scale, detail=detail, url=res.source_url,
                       field=it.get("field") or "")

    # 未知来源类别交给 LLM 标签归一（可缓存）
    normalized_debug: List[Dict[str, Any]] = []
    if unknown_terms and use_llm:
        try:
            normalized = await llm_judge.normalize_terms(unknown_terms)
        except Exception:
            normalized = {}
        for entry in pending:
            cats = normalized.get(entry["raw"]) or []
            normalized_debug.append({
                "raw": entry["raw"], "source": entry["source"],
                "categories": [{"category": c, "match": d} for c, d in cats],
            })
            for cat, degree in cats:
                _add(
                    entry["source"], cat, entry["raw"],
                    strength=float(entry["strength"]),
                    degree=float(degree) * float(entry["scale"]),
                    detail="%s（LLM 归一）" % entry["detail"],
                    url=entry["url"], field=entry["field"],
                )

    # 豆瓣短评关键词信号（弱证据）
    review_strength = douban_strength or MATCH_STRENGTH_TITLE_AUTHOR
    for signal in extract_review_signals(reviews):
        hits = int(signal.get("hits") or 0)
        degree = float(signal.get("degree") or 0.8) * min(1.0, 0.5 + 0.12 * max(0, hits))
        _add(
            "douban_reviews", signal["category"], "短评关键词",
            strength=review_strength, degree=degree,
            detail="豆瓣短评关键词「%s」命中 %d 条：%s" % (
                signal["category"], hits, signal.get("sample") or "",
            ),
            url="", field="书评/短评",
        )

    return items, cleaned_tags, reviews, clc_codes, normalized_debug


async def batch_initial_judgments(
    parsed_list: List[Any], *, concurrency: int = 3
) -> List[Optional[Dict[str, Any]]]:
    """批量初判：先对所有样本统一做（不联网的）LLM 初判，再逐本检索。"""
    if not llm_factory.llm_enabled() or not parsed_list:
        return [None] * len(parsed_list)
    sem = asyncio.Semaphore(max(1, int(concurrency)))

    async def _one(parsed: Any) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                return await llm_judge.initial_judgment(_book_info(parsed))
            except Exception:
                return None

    results = await asyncio.gather(*[_one(p) for p in parsed_list])
    return list(results)


def _output_limit(max_tags: Any) -> int:
    try:
        limit = int(max_tags)
    except (TypeError, ValueError):
        limit = 3
    if limit <= 0 or limit > 3:
        return 3
    return limit


def _top2_gap_with_verdict(
    items: List[EvidenceItem], verdict: Optional[LlmVerdict]
) -> Tuple[float, float]:
    totals: Dict[str, float] = {}
    for item in items:
        if item.category:
            totals[item.category] = totals.get(item.category, 0.0) + item.weight
    if verdict is not None:
        for cat, score in verdict.scores.items():
            totals[cat] = totals.get(cat, 0.0) + float(score) * fusion.LLM_SCORE_WEIGHT
    if not totals:
        return 0.0, 0.0
    ranked = sorted(totals.values(), reverse=True)
    top = min(1.0, ranked[0])
    second = min(1.0, ranked[1]) if len(ranked) > 1 else 0.0
    return top, max(0.0, top - second)


def _build_match(parsed: Any, metadata: Dict[str, Any]) -> Any:
    from book_organizer.models import MatchInfo, Suggestion

    sid = str(metadata.get("subject_id") or "")
    if not sid:
        return None
    strength = float(metadata.get("match_strength") or MATCH_STRENGTH_TITLE_AUTHOR)
    suggestion = Suggestion(
        subject_id=sid,
        title=str(metadata.get("title") or getattr(parsed, "title", "") or ""),
        author=str(metadata.get("author") or getattr(parsed, "author", "") or ""),
        year=str(metadata.get("year") or ""),
        url=str(metadata.get("url") or ("https://book.douban.com/subject/%s/" % sid)),
    )
    return MatchInfo(
        suggestion=suggestion,
        score=round(strength, 4),
        title_score=round(strength, 4),
        author_score=None,
        query=getattr(parsed, "title", "") or "",
    )


async def classify_book(
    parsed: Any,
    client: Any,
    *,
    max_tags: Any = 3,
    strategy: str = "smart",
    min_score: float = 0.72,
    no_cache: bool = False,
    initial: Optional[Dict[str, Any]] = None,
    use_llm: Optional[bool] = None,
    web_enabled: Optional[bool] = None,
    toc_text: str = "",
    timeout: Optional[float] = None,
) -> ClassificationOutcome:
    """对一本书执行完整分类管线，返回与引擎 Classification 兼容的结果。"""
    settings = get_settings()
    if use_llm is None:
        use_llm = llm_factory.llm_enabled()
    if web_enabled is None:
        web_enabled = bool(
            use_llm and getattr(settings, "classification_web_enabled", True)
        )
    if timeout is None:
        timeout = float(getattr(settings, "classification_source_timeout", 4.0))
    book_info = _book_info(parsed)

    # 结果缓存
    cache = None if no_cache else _get_result_cache()
    key = cache_key(parsed)
    if cache is not None:
        try:
            cached = cache.get(key)
        except Exception:
            cached = None
        if isinstance(cached, dict):
            return _outcome_from_cache(parsed, cached)

    # LLM 初判（不联网；批量模式下由调用方预先算好传入）
    if initial is None and use_llm:
        try:
            initial = await llm_judge.initial_judgment(book_info)
        except Exception:
            initial = None

    # 阶段 0/1：豆瓣（+ 百度百科 / 书城，联网开启时并发）
    tasks: List["asyncio.Future[Any]"] = [
        asyncio.ensure_future(asyncio.to_thread(
            providers.douban_evidence,
            parsed, client,
            min_score=min_score,
            timeout=timeout,
            fetch_details=bool(web_enabled),
            fetch_reviews=bool(web_enabled),
        ))
    ]
    baike_index = None
    bookstore_index = None
    if web_enabled and getattr(parsed, "title", ""):
        baike_index = len(tasks)
        tasks.append(asyncio.ensure_future(asyncio.to_thread(
            providers.baike_evidence, parsed.title, timeout=timeout
        )))
        bookstore_index = len(tasks)
        tasks.append(asyncio.ensure_future(asyncio.to_thread(
            providers.bookstore_evidence, parsed.title, timeout=timeout
        )))
    results = await asyncio.gather(*tasks, return_exceptions=True)

    douban_problem: Optional[BaseException] = None
    douban_res: Optional[RawSourceResult] = None
    first = results[0]
    if isinstance(first, BaseException):
        douban_problem = first
    elif isinstance(first, RawSourceResult):
        douban_res = first
    raw_results: List[RawSourceResult] = []
    if douban_res is not None and douban_res.found:
        raw_results.append(douban_res)
    if baike_index is not None:
        baike_res = results[baike_index]
        if isinstance(baike_res, list):
            raw_results.extend(r for r in baike_res if isinstance(r, RawSourceResult))
    if bookstore_index is not None:
        store_res = results[bookstore_index]
        if isinstance(store_res, RawSourceResult) and store_res.found:
            raw_results.append(store_res)

    items, tags, reviews, clc_codes, norm_debug = await _map_sources(
        raw_results, parsed, use_llm=use_llm
    )
    metadata: Dict[str, Any] = (
        dict(douban_res.metadata or {}) if douban_res is not None and douban_res.found else {}
    )

    # 提前停止判断（阶段 1 证据预览）
    preview_cat, preview_top, preview_lead = fusion.evidence_preview(items)
    stage2_early_stopped = bool(
        preview_top >= _EARLY_STOP_TOP and preview_lead >= _EARLY_STOP_LEAD
    )

    # 阶段 2：译作或证据不足 → 原作名/ISBN 查原版 BISAC（原作名只来自豆瓣详情，不猜）
    bisac_used = False
    original_title = str(metadata.get("original_title") or "").strip()
    is_translation = bool(initial and initial.get("is_translation"))
    stage2_reason = ""
    if web_enabled and not stage2_early_stopped:
        if is_translation or preview_top < _STAGE2_EVIDENCE_THRESHOLD:
            isbn_for_bisac = str(
                getattr(parsed, "isbn", "") or metadata.get("isbn") or ""
            ).strip()
            if original_title or isbn_for_bisac:
                try:
                    bisac_res = await asyncio.to_thread(
                        providers.bisac_evidence,
                        original_title=original_title,
                        original_author="",
                        isbn=isbn_for_bisac,
                        timeout=timeout,
                    )
                except Exception:
                    bisac_res = None
                if bisac_res is not None and bisac_res.found:
                    bisac_items, _, _, _, bisac_norm = await _map_sources(
                        [bisac_res], parsed, use_llm=use_llm
                    )
                    items.extend(bisac_items)
                    norm_debug.extend(bisac_norm)
                    bisac_used = True
                    stage2_reason = "初判译作" if is_translation else "阶段1证据不足"
                else:
                    stage2_reason = "原版分类来源无结果"
            else:
                stage2_reason = "无可靠原作名/ISBN，跳过原版检索"
        else:
            stage2_reason = "阶段1证据充分，跳过阶段2"
    elif stage2_early_stopped:
        stage2_reason = "提前停止（阶段1证据 top≥0.8 且领先≥0.2）"

    # 规则层
    clc_letter = ""
    for code in clc_codes:
        letter = clc_class_letter(code)
        if letter:
            clc_letter = letter
            break
    rules = apply_rules(
        getattr(parsed, "stem", "") or getattr(parsed, "title", ""),
        items,
        clc_letter=clc_letter,
        toc_text=toc_text,
        reviews=reviews,
    )

    # LLM 证据裁决
    verdict: Optional[LlmVerdict] = None
    reviewed = False
    verdict_source = ""
    evidence_pack = [it.to_dict() for it in items][:40]
    if use_llm:
        try:
            verdict = await llm_judge.adjudicate(
                book_info, evidence_pack, rule_notes=list(rules.notes), initial=initial
            )
        except Exception:
            verdict = None
        if verdict is not None:
            verdict_source = "adjudicate"
        else:
            verdict = llm_judge.fallback_verdict_from_initial(initial)
            if verdict is not None:
                verdict_source = "initial_fallback"
                rules.notes.append("LLM 裁决无有效输出，降级使用初判候选（低置信）")
        if verdict is not None and verdict_source == "adjudicate":
            top, gap = _top2_gap_with_verdict(items, verdict)
            if verdict.uncertainty == "high" or (top > 0 and gap < fusion.LOW_CONF_GAP):
                try:
                    review = await llm_judge.review_verdict(
                        book_info, evidence_pack,
                        rule_notes=list(rules.notes), initial=initial, first=verdict,
                    )
                except Exception:
                    review = None
                if review is not None:
                    verdict = llm_judge.merge_verdicts(verdict, review)
                    reviewed = True
                    verdict_source = "review"
                    rules.notes.append(
                        "LLM 复核投票：不确定性=%s，top2 差距=%.2f"
                        % (review.uncertainty, gap)
                    )

    # 融合输出
    limit = _output_limit(max_tags)
    selected, all_candidates, low_conf, hard_demoted, low_reasons = fusion.fuse_categories(
        items, verdict, rules, max_categories=limit
    )
    # 离线模式按旧版规则运行（只有豆瓣标签一类弱来源），不因融合分偏低而标记低置信
    if not use_llm:
        low_conf = False
        low_reasons = []
    if hard_demoted:
        rules.notes.append(
            "硬约束：中图一级类目为 %s 且独立传记证据不足 2 条，传记不排第一"
            % (rules.hard_constraint_clc or "?")
        )
    if low_reasons:
        rules.notes.append("低置信：" + "；".join(low_reasons))

    # 来源全部失败：豆瓣异常且没有任何证据或 LLM 结论 → 标记 error
    if douban_problem is not None and not items and verdict is None:
        error_text = str(douban_problem) or type(douban_problem).__name__
        return ClassificationOutcome(
            parsed=parsed,
            status="error",
            error=error_text,
            message=error_text,
            tags=tags,
            low_confidence=False,
            confidence="low",
            rules=list(rules.notes),
            debug={
                "use_llm": use_llm,
                "web_enabled": web_enabled,
                "douban_error": error_text,
            },
        )

    match = _build_match(parsed, metadata) if metadata.get("subject_id") else None
    categories = [fc.category for fc in selected]
    if categories:
        status = "classified"
    elif metadata.get("subject_id"):
        status = "untagged"
    else:
        status = "unmatched"

    if status == "classified":
        display_title = (
            getattr(match.suggestion, "title", "") if match is not None else ""
        ) or getattr(parsed, "title", "") or getattr(parsed, "filename", "")
        who = ""
        if match is not None and getattr(match.suggestion, "author", ""):
            who = " / " + match.suggestion.author
        base_message = "匹配《%s》%s" % (display_title, who)
        if low_conf:
            message = "%s（低置信：%s，建议人工复核或补充检索）" % (
                base_message, "；".join(low_reasons or ["证据不足"])
            )
        else:
            message = base_message
    elif status == "untagged":
        message = "已匹配豆瓣条目，但未得到达到阈值的可用分类"
    else:
        message = "未在豆瓣找到足够相似的图书"

    confidence = "low" if low_conf else "high"
    outcome = ClassificationOutcome(
        parsed=parsed,
        status=status,
        categories=categories,
        match=match,
        tags=tags,
        message=message,
        error=None,
        low_confidence=low_conf,
        confidence=confidence,
        book_type=verdict.book_type if verdict is not None else "",
        evidence_chain=[fc.to_dict() for fc in selected],
        rules=list(rules.notes),
        debug={
            "use_llm": use_llm,
            "web_enabled": web_enabled,
            "cached": False,
            "initial": initial,
            "verdict_source": verdict_source,
            "reviewed": reviewed,
            "verdict": (
                {
                    "scores": verdict.scores,
                    "evidence": verdict.evidence,
                    "book_type": verdict.book_type,
                    "uncertainty": verdict.uncertainty,
                    "reason": verdict.reason,
                }
                if verdict is not None else None
            ),
            "fused": [fc.to_dict() for fc in all_candidates],
            "low_reasons": list(low_reasons),
            "hard_demoted": hard_demoted,
            "clc_letter": clc_letter,
            "clc_codes": list(clc_codes),
            "original_title": original_title,
            "stage2_reason": stage2_reason,
            "bisac_used": bisac_used,
            "early_stopped": stage2_early_stopped,
            "normalized": norm_debug,
            "sources": {
                "douban": bool(metadata.get("subject_id")),
                "baike": any(r.source == "baike" for r in raw_results),
                "clc": bool(clc_codes),
                "bisac": bisac_used,
                "reviews": bool(reviews),
            },
        },
    )

    # 写入缓存（低置信结果不缓存，便于补充检索后重试）
    if cache is not None and not low_conf:
        try:
            cache.set(key, _outcome_to_cache(outcome))
        except Exception:
            pass
    return outcome


def reset_label_cache() -> None:
    llm_judge.reset_label_cache()


__all__ = [
    "classify_book",
    "batch_initial_judgments",
    "cache_key",
    "reset_classification_cache",
    "reset_label_cache",
    "providers",
]
