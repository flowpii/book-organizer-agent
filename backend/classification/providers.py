# -*- coding: utf-8 -*-
"""证据来源检索（阶段 0/1/2）。

当前可用的源头：
- 豆瓣：检索候选（书名/作者）、条目详情（原作名/出版社/丛书等）、常用标签、短评；
- 百度百科：信息框的“类别/题材/分类”与“中图分类号”字段（仅采信这两类字段，其余不采信）；
- 原版 BISAC/ONIX：Google Books / OpenLibrary 的品类信息（译作阶段 2 使用，尽力而为）；
- 书城分类：预留接口（当前无可用公开来源，返回缺失）。

所有网络来源都带短超时，失败/超时按“缺失”处理，不阻塞主流程；
唯一例外是豆瓣检索全部失败且没有任何其他证据时向上抛错，便于节点层标记为 error。
"""
from __future__ import annotations

import json
import re
from html import unescape
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from ..core.logger import get_logger
from .models import (
    MATCH_STRENGTH_ISBN,
    MATCH_STRENGTH_TITLE_AUTHOR,
    MATCH_STRENGTH_TITLE_FUZZY,
    RawSourceResult,
)

logger = get_logger(__name__)

DOUBAN_SUBJECT_URL = "https://book.douban.com/subject/%s/"
DOUBAN_COMMENTS_URL = "https://book.douban.com/subject/%s/comments/?status=P&sort=new_score"
BAIKE_URL = "https://baike.baidu.com/item/%s"
GOOGLE_BOOKS_URL = "https://www.googleapis.com/books/v1/volumes?q=%s"
OPENLIBRARY_URL = "https://openlibrary.org/api/books?bibkeys=ISBN:%s&format=json&jscmd=data"

_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/json,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def http_get(url: str, timeout: float = 5.0) -> Optional[str]:
    """默认 HTTP 获取（测试可替换本函数注入假页面）。"""
    try:
        import requests

        resp = requests.get(url, headers=_HTTP_HEADERS, timeout=timeout)
        if getattr(resp, "status_code", 0) != 200:
            return None
        resp.encoding = resp.encoding or "utf-8"
        return resp.text
    except Exception as exc:
        logger.debug("classification.http_get_failed | url=%s error=%s", url, exc)
        return None


def _strip_tags(html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", html or "", flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


# ---------------------------------------------------------------------- 豆瓣
_DOUBAN_DETAIL_RE = re.compile(
    r'<span class="pl">\s*([^<]{1,20}?)\s*</span>\s*[:：]?\s*(.*?)(?:<br\s*/?>|</div>|</li>)',
    re.S | re.I,
)
_DOUBAN_FIELDS = {"原作名", "作者", "出版社", "出版年", "出版时间", "译者", "ISBN",
                  "丛书", "页数", "定价", "装帧", "副标题", "出品方"}
_DOUBAN_SHORT_RE = re.compile(r'<span class="short">([\s\S]*?)</span>', re.I)


def parse_douban_details(html: str) -> Dict[str, str]:
    """解析豆瓣条目页的信息栏字段（原作名/出版社/ISBN/丛书等）。"""
    result: Dict[str, str] = {}
    for raw_name, raw_value in _DOUBAN_DETAIL_RE.findall(html or ""):
        name = re.sub(r"[\s:：]+", "", unescape(raw_name))
        if name not in _DOUBAN_FIELDS or name in result:
            continue
        value = _strip_tags(raw_value)
        if value:
            result[name] = value
    return result


def parse_douban_reviews(html: str, limit: int = 12) -> List[str]:
    texts = []
    for raw in _DOUBAN_SHORT_RE.findall(html or ""):
        text = _strip_tags(raw)
        if text and text not in texts:
            texts.append(text)
        if len(texts) >= limit:
            break
    return texts


def douban_reviews(subject_id: str, *, timeout: float = 5.0) -> List[str]:
    sid = str(subject_id or "").strip()
    if not sid:
        return []
    html = http_get(DOUBAN_COMMENTS_URL % sid, timeout=timeout)
    return parse_douban_reviews(html or "")


def douban_evidence(
    parsed: Any,
    client: Any,
    *,
    min_score: float = 0.72,
    timeout: float = 5.0,
    fetch_details: bool = True,
    fetch_reviews: bool = True,
) -> RawSourceResult:
    """阶段 0/1：豆瓣检索 → 最佳候选 → 详情/标签/短评。

    返回 RawSourceResult(source="douban_tags")，metadata 含：
    subject_id/title/author/year/url/original_title/publisher/isbn/details/tags/reviews/match_strength。
    """
    from book_organizer.classifier import author_similarity, score_candidate, title_similarity
    from book_organizer.queries import build_search_queries

    subject_id = ""
    title = ""
    author = ""
    year = ""
    url = ""
    strength = 0.0
    result = RawSourceResult(source="douban_tags")

    # 阶段 0：ISBN 精确匹配
    if getattr(parsed, "isbn", None):
        lookup = client.lookup_isbn(parsed.isbn)  # 豆瓣异常向上传播
        if lookup is not None and getattr(lookup, "subject_id", ""):
            subject_id = str(lookup.subject_id)
            title = str(getattr(lookup, "title", "") or "")
            strength = MATCH_STRENGTH_ISBN
            url = DOUBAN_SUBJECT_URL % subject_id

    # 阶段 1：书名（+作者）检索
    if not subject_id:
        queries: List[Tuple[str, str, Optional[str]]] = []
        if parsed.title:
            queries.append((parsed.title, parsed.title, parsed.author))
        for q in build_search_queries(parsed):
            queries.append((q, q, None))
        seen_q = set()
        candidates: Dict[str, Tuple[Any, float, float, Optional[float]]] = {}
        order: List[str] = []
        errors: List[Exception] = []
        for query, q_title, q_author in queries[:5]:
            key = (query, q_author or "")
            if key in seen_q:
                continue
            seen_q.add(key)
            try:
                suggestions = client.search(query)
            except Exception as exc:  # 豆瓣网络错误：记录，若最终无任何证据再抛出
                errors.append(exc)
                continue
            for suggestion in suggestions or []:
                sid = str(getattr(suggestion, "subject_id", "") or "")
                if not sid:
                    continue
                score, t_score, a_score = score_candidate(q_title, q_author, suggestion)
                prev = candidates.get(sid)
                if prev is None:
                    candidates[sid] = (suggestion, score, t_score, a_score)
                    order.append(sid)
                elif score > prev[1]:
                    candidates[sid] = (suggestion, score, t_score, a_score)
            if len(candidates) >= 8:
                break

        if errors and not candidates:
            raise errors[0]

        best = None
        for sid in order:
            suggestion, score, t_score, a_score = candidates[sid]
            title_sim = title_similarity(parsed.title, getattr(suggestion, "title", ""))
            author_sim = (
                author_similarity(parsed.author, getattr(suggestion, "author", ""))
                if getattr(parsed, "author", None) and getattr(suggestion, "author", "")
                else None
            )
            strong = score >= min_score
            fuzzy = title_sim >= 0.6
            if not (strong or fuzzy):
                continue
            # 太长的包含式误配（如“华为基本法”匹配到无关长标题）
            nt = getattr(suggestion, "title", "") or ""
            q_title_norm = re.sub(r"\W+", "", parsed.title or "").lower()
            t_norm = re.sub(r"\W+", "", nt).lower()
            if q_title_norm and t_norm and q_title_norm in t_norm and len(t_norm) > 2 * len(q_title_norm) + 3:
                continue
            rank = (score, title_sim, author_sim or 0.0)
            if best is None or rank > best[0]:
                best = (rank, suggestion, title_sim, author_sim)
        if best is not None:
            _, suggestion, title_sim, author_sim = best
            subject_id = str(suggestion.subject_id)
            title = str(getattr(suggestion, "title", "") or "")
            author = str(getattr(suggestion, "author", "") or "")
            year = str(getattr(suggestion, "year", "") or "")
            url = str(getattr(suggestion, "url", "") or "") or (DOUBAN_SUBJECT_URL % subject_id)
            if author_sim is not None and author_sim >= 0.7:
                strength = MATCH_STRENGTH_TITLE_AUTHOR
            elif title_sim >= 0.95:
                strength = MATCH_STRENGTH_TITLE_AUTHOR
            else:
                strength = MATCH_STRENGTH_TITLE_FUZZY

    if not subject_id:
        return result

    result.found = True
    result.match_strength = strength
    result.source_url = url
    metadata: Dict[str, Any] = {
        "subject_id": subject_id,
        "title": title,
        "author": author,
        "year": year,
        "url": url,
        "match_strength": strength,
    }

    # 条目详情页（原作名/出版社/ISBN/丛书）
    details: Dict[str, str] = {}
    if fetch_details:
        try:
            page = http_get(DOUBAN_SUBJECT_URL % subject_id, timeout=timeout)
            if page:
                details = parse_douban_details(page)
            if details and not title:
                title = details.get("书名", "") or title
        except Exception:
            details = {}
    metadata["details"] = details
    metadata["original_title"] = details.get("原作名", "")
    metadata["publisher"] = details.get("出版社", "")
    if details.get("ISBN"):
        metadata["isbn"] = details["ISBN"]

    # 豆瓣常用标签
    tags: List[str] = []
    try:
        tags = [str(t) for t in (client.get_tags(subject_id) or []) if str(t).strip()]
    except Exception as exc:
        result.notes.append("豆瓣标签获取失败: %s" % exc)
    metadata["tags"] = tags

    # 原始标签项（清洗在管线里做，用书名/作者剔除噪声）
    for idx, tag in enumerate(tags):
        result.raw_items.append({
            "raw": tag,
            "field": "tags",
            "rank": idx,
            "detail": "豆瓣标签 #%d" % (idx + 1),
        })

    # 豆瓣书评/短评（弱证据）
    reviews: List[str] = []
    if fetch_reviews:
        try:
            reviews = douban_reviews(subject_id, timeout=timeout)
        except Exception:
            reviews = []
    metadata["reviews"] = reviews
    result.metadata = metadata
    return result


# ---------------------------------------------------------------------- 百度百科
_BAIKE_ACCEPT_FIELDS = {
    "类别": "baike",
    "题材": "baike",
    "分类": "baike",
    "作品类别": "baike",
    "文学体裁": "baike",
    "中图分类号": "clc",
    "中图法分类号": "clc",
}
_BAIKE_DT_DD_RE = re.compile(
    r"<dt[^>]*>\s*([^<]{1,20}?)\s*</dt>\s*<dd[^>]*>([\s\S]*?)</dd>", re.I
)
_BAIKE_TEXT_RE = re.compile(
    r"(类别|题材|分类|作品类别|文学体裁|中图分类号|中图法分类号)\s*[：:]\s*([^\s<>，,。;；|]{1,30})"
)


def parse_baike_fields(html: str) -> List[Tuple[str, str]]:
    """从百度百科页面提取信息框字段（只认 类别/题材/分类/中图分类号 等）。"""
    fields: List[Tuple[str, str]] = []
    seen = set()

    def _add(name: str, value: str) -> None:
        key = re.sub(r"\s+", "", name or "")
        val = _strip_tags(value or "")
        if key in _BAIKE_ACCEPT_FIELDS and val and (key, val) not in seen:
            seen.add((key, val))
            fields.append((key, val))

    for raw_name, raw_value in _BAIKE_DT_DD_RE.findall(html or ""):
        _add(raw_name, raw_value)
    if not fields:
        text = _strip_tags(html or "")
        for name, value in _BAIKE_TEXT_RE.findall(text):
            _add(name, value)
    return fields


def baike_evidence(title: str, *, timeout: float = 5.0) -> List[RawSourceResult]:
    """百度百科信息框证据：返回 [baike 结果, 可选 clc 结果]。"""
    title = str(title or "").strip()
    if not title:
        return []
    html = http_get(BAIKE_URL % quote(title), timeout=timeout)
    if not html:
        return []
    fields = parse_baike_fields(html)
    if not fields:
        return []

    baike_result = RawSourceResult(
        source="baike", found=True, source_url=BAIKE_URL % quote(title),
        match_strength=MATCH_STRENGTH_TITLE_FUZZY,
    )
    clc_result = RawSourceResult(
        source="clc", found=True, source_url=BAIKE_URL % quote(title),
        match_strength=MATCH_STRENGTH_TITLE_FUZZY,
    )
    for name, value in fields:
        target = _BAIKE_ACCEPT_FIELDS.get(name)
        if target == "clc":
            clc_result.raw_items.append({
                "raw": value, "field": name, "detail": "百度百科信息框·%s" % name,
            })
        else:
            baike_result.raw_items.append({
                "raw": value, "field": name, "detail": "百度百科信息框·%s" % name,
            })
    results: List[RawSourceResult] = []
    if baike_result.raw_items:
        results.append(baike_result)
    if clc_result.raw_items:
        results.append(clc_result)
    return results


# ---------------------------------------------------------------------- BISAC（英文原版）
def bisac_evidence(
    *,
    original_title: str = "",
    original_author: str = "",
    isbn: str = "",
    timeout: float = 5.0,
) -> RawSourceResult:
    """通过 Google Books / OpenLibrary 获取原版 BISAC / 主题分类（尽力而为）。"""
    result = RawSourceResult(source="bisac")
    raw_categories: List[str] = []
    source_url = ""

    # Google Books
    if isbn:
        url = GOOGLE_BOOKS_URL % ("isbn:%s" % quote(str(isbn)))
    elif original_title:
        query = "intitle:%s" % quote(str(original_title))
        if original_author:
            query += "+inauthor:%s" % quote(str(original_author))
        url = GOOGLE_BOOKS_URL % query
    else:
        url = ""
    if url:
        text = http_get(url, timeout=timeout)
        if text:
            try:
                data = json.loads(text)
                items = data.get("items") or []
                if items:
                    info = (items[0] or {}).get("volumeInfo") or {}
                    for cat in info.get("categories") or []:
                        cat = str(cat or "").strip()
                        if cat and cat not in raw_categories:
                            raw_categories.append(cat)
                    if raw_categories:
                        source_url = url
            except ValueError:
                pass

    # OpenLibrary 兜底（仅 ISBN）
    if not raw_categories and isbn:
        url2 = OPENLIBRARY_URL % quote(str(isbn))
        text = http_get(url2, timeout=timeout)
        if text:
            try:
                data = json.loads(text)
                for key in ("subjects",):
                    for entry in (data.get("ISBN:%s" % isbn, {}) or {}).get(key, []) or []:
                        name = str((entry or {}).get("name") if isinstance(entry, dict) else entry or "").strip()
                        if name and name not in raw_categories:
                            raw_categories.append(name)
                if raw_categories:
                    source_url = url2
            except ValueError:
                pass

    if raw_categories:
        result.found = True
        result.source_url = source_url
        if isbn:
            result.match_strength = MATCH_STRENGTH_ISBN
        elif original_title and original_author:
            result.match_strength = MATCH_STRENGTH_TITLE_AUTHOR
        else:
            result.match_strength = MATCH_STRENGTH_TITLE_FUZZY
        for cat in raw_categories:
            result.raw_items.append({"raw": cat, "field": "BISAC/genre", "detail": "原版分类"})
    return result


# ---------------------------------------------------------------------- 书城分类（预留）
def bookstore_evidence(title: str, *, timeout: float = 5.0) -> RawSourceResult:
    """书城分类来源预留：当前没有稳定的公开来源，按缺失处理。"""
    return RawSourceResult(source="bookstore", found=False)


__all__ = [
    "http_get",
    "douban_evidence",
    "douban_reviews",
    "baike_evidence",
    "bisac_evidence",
    "bookstore_evidence",
    "parse_douban_details",
    "parse_douban_reviews",
    "parse_baike_fields",
]
