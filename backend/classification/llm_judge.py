# -*- coding: utf-8 -*-
"""LLM 调用：初判（不联网）、标签归一（可缓存）、证据裁决、复核投票。

约束：
- 输出类别必须是统一类别表（闭集）中的类别；
- 裁决输出 JSON：{"scores":[{"category":"管理","score":0.0,"evidence":["..."]}],
  "book_type":"语录汇编 | 专著 | 传记 | 其他","uncertainty":"low | medium | high"}；
- 每个分数必须附证据来源；temperature=0；
- 任何调用失败/输出非法都返回 None，由管线降级到纯证据融合。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core import llm_factory
from ..core.logger import get_logger
from .models import LlmVerdict
from .taxonomy import CATEGORY_SET, category_table_text

logger = get_logger(__name__)

BOOK_TYPES = ("语录汇编", "专著", "传记", "其他")
UNCERTAINTY_LEVELS = ("low", "medium", "high")

# 标签归一缓存：原始类别文本 → [(目标类别, 匹配度)]
_LABEL_CACHE: Dict[str, List[Tuple[str, float]]] = {}
_LABEL_CACHE_LIMIT = 2000

# ---------------------------------------------------------------------- JSON 解析
def parse_json_object(text: Optional[str]) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    cleaned = re.sub(r"```(?:json)?|```", "", str(text)).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _clamp(value: Any, lo: float = 0.0, hi: float = 1.0, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN
        return default
    return max(lo, min(hi, num))


def _clean_category(name: Any) -> str:
    return re.sub(r"\s+", "", str(name or "")).strip(" 　,，、;；/\\")


# ---------------------------------------------------------------------- 调用 1：初判
_INITIAL_SYSTEM = (
    "你是资深图书分类专家。你会收到一本本地电子书的文件名解析信息（书名、作者、出版社、ISBN 等），"
    "请在不联网的前提下，依据书名、副标题、作者身份、出版社/丛书等线索进行初判。\n"
    "要求：\n"
    "1. 候选类别只能从给定的《统一类别表》中选择，严禁自造类别；\n"
    "2. 选择 5 个最可能的候选类别并按可能性从高到低排序；\n"
    "3. 判断该书是否为译作（is_translation）；\n"
    "4. 只输出一个 JSON 对象，不要输出任何解释性文字。\n"
    '输出格式：{"candidates":[{"category":"管理","reason":"..."}],'
    '"is_translation":false,"reason":"一句话总体理由"}'
)


def build_book_info_text(book_info: Dict[str, Any]) -> str:
    labels = [
        ("文件名", "filename"), ("书名", "title"), ("作者", "author"),
        ("译者", "translator"), ("出版社", "publisher"),
        ("ISBN", "isbn"), ("丛书", "series"),
    ]
    lines = []
    for label, key in labels:
        value = str(book_info.get(key) or "").strip()
        if value:
            lines.append("%s：%s" % (label, value))
    return "\n".join(lines) or "（无解析信息）"


async def initial_judgment(book_info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """LLM 初判：不联网，从统一类别表选 5 个候选类别 + 理由，并判断是否译作。"""
    if not llm_factory.llm_enabled():
        return None
    user = (
        "《统一类别表》：%s\n\n"
        "《本地图书信息》：\n%s\n\n"
        "请按上述格式输出 JSON。"
        % (category_table_text(), build_book_info_text(book_info))
    )
    try:
        text = await llm_factory.llm_complete(
            _INITIAL_SYSTEM, user, temperature=0.0, max_tokens=700
        )
    except Exception as exc:
        logger.debug("classification.llm_initial_failed | error=%s", exc)
        return None
    data = parse_json_object(text)
    if not data:
        return None
    candidates: List[Dict[str, str]] = []
    seen = set()
    raw_candidates = data.get("candidates")
    if isinstance(raw_candidates, list):
        for item in raw_candidates:
            if isinstance(item, dict):
                cat = _clean_category(item.get("category") or item.get("name"))
                reason = str(item.get("reason") or "").strip()
            else:
                cat, reason = _clean_category(item), ""
            if cat in CATEGORY_SET and cat not in seen:
                seen.add(cat)
                candidates.append({"category": cat, "reason": reason})
            if len(candidates) >= 5:
                break
    if not candidates:
        return None
    return {
        "candidates": candidates,
        "is_translation": bool(data.get("is_translation")),
        "reason": str(data.get("reason") or "").strip(),
    }


# ---------------------------------------------------------------------- 调用 2：标签归一
_NORMALIZE_SYSTEM = (
    "你是图书类别归一器。给定一组来自不同来源的原始类别/标签文本，以及《统一类别表》，"
    "请把每个原始文本映射到统一类别表中的类别（可映射到多个候选），并给出 0~1 的匹配度。\n"
    "要求：\n"
    "1. 目标类别必须来自《统一类别表》，严禁自造类别；\n"
    "2. 无法对应任何目标类别时，categories 为空数组；\n"
    "3. 只输出一个 JSON 对象，不要输出其他文字。\n"
    '输出格式：{"mappings":[{"raw":"原始文本","categories":[{"category":"管理","match":0.8}]}]}'
)


def reset_label_cache() -> None:
    _LABEL_CACHE.clear()


async def normalize_terms(terms: List[str]) -> Dict[str, List[Tuple[str, float]]]:
    """把未知原始类别文本批量交给 LLM 归一；结果缓存在内存中。"""
    result: Dict[str, List[Tuple[str, float]]] = {}
    pending: List[str] = []
    for term in terms:
        term = str(term or "").strip()
        if not term:
            continue
        if term in _LABEL_CACHE:
            result[term] = list(_LABEL_CACHE[term])
        elif term not in pending:
            pending.append(term)
    if not pending or not llm_factory.llm_enabled():
        return result

    user = (
        "《统一类别表》：%s\n\n"
        "《待归一原始文本》：%s\n\n"
        "请按上述格式输出 JSON。"
        % (category_table_text(), json.dumps(pending, ensure_ascii=False))
    )
    try:
        text = await llm_factory.llm_complete(
            _NORMALIZE_SYSTEM, user, temperature=0.0, max_tokens=900
        )
    except Exception as exc:
        logger.debug("classification.llm_normalize_failed | error=%s", exc)
        return result
    data = parse_json_object(text)
    if not data:
        return result
    mappings = data.get("mappings")
    parsed: Dict[str, List[Tuple[str, float]]] = {}
    if isinstance(mappings, dict):
        iterable = [{"raw": k, "categories": v} for k, v in mappings.items()]
    elif isinstance(mappings, list):
        iterable = mappings
    else:
        iterable = []
    for entry in iterable:
        if not isinstance(entry, dict):
            continue
        raw = str(entry.get("raw") or entry.get("term") or "").strip()
        if not raw or raw not in pending:
            continue
        cats: List[Tuple[str, float]] = []
        raw_cats = entry.get("categories") or entry.get("targets") or []
        if isinstance(raw_cats, list):
            for item in raw_cats:
                if isinstance(item, dict):
                    cat = _clean_category(item.get("category") or item.get("name"))
                    degree = _clamp(item.get("match", item.get("degree", 0.8)), 0.1, 1.0, 0.8)
                else:
                    cat, degree = _clean_category(item), 0.8
                if cat in CATEGORY_SET and all(cat != c for c, _ in cats):
                    cats.append((cat, round(degree, 4)))
        parsed[raw] = cats
    for raw, cats in parsed.items():
        if len(_LABEL_CACHE) >= _LABEL_CACHE_LIMIT:
            _LABEL_CACHE.clear()
        _LABEL_CACHE[raw] = list(cats)
        result[raw] = list(cats)
    return result


# ---------------------------------------------------------------------- 调用 2：证据裁决
_ADJUDICATE_SYSTEM = (
    "你是图书分类裁决专家。你会收到一本图书的基本信息、按统一规则整理好的证据包"
    "（每条证据含来源、来源权重、来源原始类别、映射后的目标类别及匹配度）以及规则层提示。\n"
    "你的任务：只依据证据包为候选类别打分（0~1），并给出每个分数的证据依据。\n"
    "硬性要求：\n"
    "1. 类别必须从《统一类别表》中选择，严禁自造类别；\n"
    "2. 每个分数必须至少有 1 条证据依据，依据须引用证据包中的具体证据（来源+原始类别/字段）；"
    "没有证据支撑的类别不得出现或必须给 0 分；\n"
    "3. 不要把来源权重当作唯一标准，要结合字段类型与匹配强度；书名/副标题等规则提示可作辅助依据；\n"
    "4. book_type 只能是：语录汇编、专著、传记、其他；uncertainty 只能是：low、medium、high；\n"
    "5. 只输出一个 JSON 对象，不要输出任何其他文字。\n"
    '输出格式：{"scores":[{"category":"管理","score":0.0,"evidence":["..."]}],'
    '"book_type":"其他","uncertainty":"medium","reason":"一句话理由"}'
)


def _format_evidence_pack(items: List[Dict[str, Any]]) -> str:
    lines: List[str] = []
    for idx, item in enumerate(items, 1):
        source = item.get("source_label") or item.get("source") or ""
        raw = item.get("raw_category") or ""
        cat = item.get("category") or ""
        degree = item.get("match_degree")
        weight = item.get("weight")
        detail = item.get("detail") or ""
        line = "%d. [%s] 原始类别=%s → 目标类别=%s 匹配度=%s 权重=%s" % (
            idx, source, raw or "-", cat, degree, weight,
        )
        if detail:
            line += "（%s）" % detail
        lines.append(line)
    if not lines:
        return "（无外部证据）"
    return "\n".join(lines)


def _adjudicate_user(
    book_info: Dict[str, Any],
    evidence_pack: List[Dict[str, Any]],
    rule_notes: List[str],
    initial: Optional[Dict[str, Any]],
    prior: Optional[LlmVerdict] = None,
) -> str:
    parts = [
        "《统一类别表》：%s" % category_table_text(),
        "《本地图书信息》：\n%s" % build_book_info_text(book_info),
        "《证据包》：\n%s" % _format_evidence_pack(evidence_pack),
    ]
    if rule_notes:
        parts.append("《规则层提示》：\n- " + "\n- ".join(rule_notes))
    if initial and initial.get("candidates"):
        cands = "、".join(str(c.get("category")) for c in initial["candidates"])
        parts.append("《初判候选类别（仅供参考）》：%s" % cands)
    if prior is not None:
        prior_scores = "、".join(
            "%s=%s" % (k, round(v, 2)) for k, v in sorted(prior.scores.items(), key=lambda kv: -kv[1])
        )
        parts.append(
            "《上一轮裁决（仅供参考，请独立复核，不要盲从）》：%s；不确定性=%s"
            % (prior_scores or "无", prior.uncertainty)
        )
    parts.append("请输出裁决 JSON。")
    return "\n\n".join(parts)


def parse_verdict(text: Optional[str]) -> Optional[LlmVerdict]:
    """解析并校验裁决 JSON；无任何合法分数时返回 None。"""
    data = parse_json_object(text)
    if not data:
        return None
    scores: Dict[str, float] = {}
    evidence: Dict[str, List[str]] = {}
    raw_scores = data.get("scores")
    if isinstance(raw_scores, dict):
        raw_scores = [
            {"category": k, "score": v, "evidence": []} for k, v in raw_scores.items()
        ]
    if isinstance(raw_scores, list):
        for entry in raw_scores:
            if not isinstance(entry, dict):
                continue
            cat = _clean_category(entry.get("category") or entry.get("name"))
            if cat not in CATEGORY_SET:
                continue
            score = _clamp(entry.get("score"), 0.0, 1.0, 0.0)
            ev = entry.get("evidence")
            ev_list: List[str] = []
            if isinstance(ev, str):
                ev_list = [ev.strip()] if ev.strip() else []
            elif isinstance(ev, list):
                ev_list = [str(x).strip() for x in ev if str(x).strip()]
            if not ev_list and score > 0:
                # 每个分数必须附证据，否则视为 0 分
                score = 0.0
            if cat in scores:
                if score <= scores[cat]:
                    continue
            scores[cat] = round(score, 4)
            if ev_list:
                evidence[cat] = ev_list[:4]
    scores = {k: v for k, v in scores.items() if v > 0}
    if not scores:
        return None
    book_type = str(data.get("book_type") or "").strip()
    if book_type not in BOOK_TYPES:
        book_type = "其他"
    uncertainty = str(data.get("uncertainty") or "").strip().lower()
    if uncertainty not in UNCERTAINTY_LEVELS:
        uncertainty = "medium"
    return LlmVerdict(
        scores=scores,
        evidence=evidence,
        book_type=book_type,
        uncertainty=uncertainty,
        reason=str(data.get("reason") or "").strip(),
    )


async def adjudicate(
    book_info: Dict[str, Any],
    evidence_pack: List[Dict[str, Any]],
    *,
    rule_notes: Optional[List[str]] = None,
    initial: Optional[Dict[str, Any]] = None,
    prior: Optional[LlmVerdict] = None,
    model: Optional[str] = None,
    extra_instruction: str = "",
) -> Optional[LlmVerdict]:
    """证据裁决（temperature=0）；失败或非法输出返回 None。"""
    if not llm_factory.llm_enabled():
        return None
    system = _ADJUDICATE_SYSTEM
    if extra_instruction:
        system = system + "\n" + extra_instruction
    user = _adjudicate_user(book_info, evidence_pack, rule_notes or [], initial, prior)
    try:
        text = await llm_factory.llm_complete(
            system, user, temperature=0.0, max_tokens=1000, model=model
        )
    except Exception as exc:
        logger.debug("classification.llm_adjudicate_failed | error=%s", exc)
        return None
    return parse_verdict(text)


_REVIEW_EXTRA = (
    "本轮为复核投票：请以怀疑视角重新审查证据包，特别检查："
    "是否有来源结论互相冲突、是否把低权重来源（书评/百科/书城）当成了主要依据、"
    "是否忽略了中图分类号/原版 BISAC 等高权重证据、是否存在书名规则与证据矛盾。"
    "请独立给出分数，不要照抄上一轮结论。"
)


async def review_verdict(
    book_info: Dict[str, Any],
    evidence_pack: List[Dict[str, Any]],
    *,
    rule_notes: Optional[List[str]] = None,
    initial: Optional[Dict[str, Any]] = None,
    first: Optional[LlmVerdict] = None,
) -> Optional[LlmVerdict]:
    """复核：更换提示词与（可配置的）更强模型再次投票。"""
    from ..config import get_settings

    review_model = getattr(get_settings(), "llm_review_model", "") or None
    try:
        return await adjudicate(
            book_info,
            evidence_pack,
            rule_notes=rule_notes,
            initial=initial,
            prior=first,
            model=review_model,
            extra_instruction=_REVIEW_EXTRA,
        )
    except Exception as exc:
        logger.debug("classification.llm_review_failed | error=%s", exc)
        return None


def merge_verdicts(first: LlmVerdict, second: LlmVerdict) -> LlmVerdict:
    """两轮投票合并：同类分数取平均（缺省一侧按 0 计），证据取并集。"""
    scores: Dict[str, float] = {}
    evidence: Dict[str, List[str]] = {}
    for cat in set(first.scores) | set(second.scores):
        s1 = first.scores.get(cat, 0.0)
        s2 = second.scores.get(cat, 0.0)
        score = round((s1 + s2) / 2.0, 4)
        if score <= 0:
            continue
        scores[cat] = score
        evs: List[str] = []
        for ev in (first.evidence.get(cat, []) + second.evidence.get(cat, [])):
            if ev not in evs:
                evs.append(ev)
        evidence[cat] = evs[:5]
    if not scores:
        return first
    uncertainty = first.uncertainty
    if second.uncertainty == "high" or first.uncertainty == "high":
        uncertainty = "high"
    elif second.uncertainty == "medium" and first.uncertainty == "medium":
        uncertainty = "medium"
    elif first.uncertainty == second.uncertainty:
        uncertainty = first.uncertainty
    else:
        uncertainty = "medium"
    book_type = first.book_type if first.book_type == second.book_type else first.book_type
    if not all(s > 0 for s in scores.values()):
        scores = {k: v for k, v in scores.items() if v > 0}
    return LlmVerdict(
        scores=scores,
        evidence=evidence,
        book_type=book_type if book_type in BOOK_TYPES else "其他",
        uncertainty=uncertainty,
        reason=(first.reason or second.reason),
    )


def fallback_verdict_from_initial(initial: Optional[Dict[str, Any]]) -> Optional[LlmVerdict]:
    """LLM 裁决失败时，用初判候选降级为低权重 LLM 推断（会触发低置信标记）。"""
    if not initial or not initial.get("candidates"):
        return None
    base_scores = [0.80, 0.65, 0.55, 0.45, 0.40]
    scores: Dict[str, float] = {}
    evidence: Dict[str, List[str]] = {}
    for idx, item in enumerate(initial["candidates"][:5]):
        cat = item.get("category")
        if cat not in CATEGORY_SET or cat in scores:
            continue
        scores[cat] = base_scores[min(idx, len(base_scores) - 1)]
        reason = item.get("reason") or initial.get("reason") or "LLM 初判"
        evidence[cat] = ["LLM 初判（未联网）：%s" % reason]
    if not scores:
        return None
    return LlmVerdict(
        scores=scores,
        evidence=evidence,
        book_type="其他",
        uncertainty="high",
        reason=initial.get("reason") or "LLM 初判降级",
    )


__all__ = [
    "parse_json_object",
    "parse_verdict",
    "initial_judgment",
    "normalize_terms",
    "reset_label_cache",
    "adjudicate",
    "review_verdict",
    "merge_verdicts",
    "fallback_verdict_from_initial",
    "build_book_info_text",
]
