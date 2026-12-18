# -*- coding: utf-8 -*-
"""统一类别分类机制测试：类别表映射、规则层、来源解析、LLM 裁决/复核、融合与校验书籍。"""
from __future__ import annotations

import json
import unittest
from contextlib import contextmanager
from typing import Any, Dict, List
from unittest.mock import patch
from urllib.parse import unquote

from backend.classification import (
    CATEGORIES,
    CATEGORY_SET,
    EvidenceItem,
    LlmVerdict,
    classify_book,
    fuse_categories,
    map_bisac,
    map_clc,
    map_douban_tag,
    reset_classification_cache,
    reset_label_cache,
)
from backend.classification import llm_judge, providers, rules as rules_mod
from backend.classification.models import (
    MATCH_STRENGTH_ISBN,
    MATCH_STRENGTH_TITLE_AUTHOR,
    MATCH_STRENGTH_TITLE_FUZZY,
    RuleResult,
)
from backend.classification.pipeline import batch_initial_judgments
from tests.helpers import AsyncTempTestCase, FakeDoubanClient


@contextmanager
def patch_llm(complete, *, enabled: bool = True):
    with patch("backend.core.llm_factory.llm_enabled", return_value=enabled), \
            patch("backend.core.llm_factory.llm_complete", new=complete):
        yield


def _ev(source: str, category: str, *, strength: float = MATCH_STRENGTH_TITLE_AUTHOR,
        degree: float = 1.0, raw: str = "", detail: str = "") -> EvidenceItem:
    return EvidenceItem(
        source=source, category=category, raw_category=raw or category,
        match_strength=strength, match_degree=degree, detail=detail or source,
    )


class TaxonomyTests(unittest.TestCase):
    def test_closed_set_is_unique(self):
        self.assertEqual(len(CATEGORIES), len(set(CATEGORIES)))
        for name in ("管理", "语录", "传记", "哲学", "中国文学", "当代文学", "小说"):
            self.assertIn(name, CATEGORY_SET)

    def test_clc_mapping(self):
        bio = dict(map_clc("K815.1"))
        self.assertAlmostEqual(bio["传记"], 0.6)
        self.assertAlmostEqual(bio["历史"], 0.3)
        self.assertEqual(map_clc("F272.92")[0][0], "管理")
        self.assertEqual(dict(map_clc("B9"))["宗教"], 0.95)
        self.assertEqual(map_clc("b946.5")[0][0], "宗教")
        self.assertEqual(map_clc("")[:], [])

    def test_bisac_mapping(self):
        biz = dict(map_bisac("BUSINESS & ECONOMICS / Leadership"))
        self.assertEqual(biz.get("管理"), 0.8)
        self.assertEqual(dict(map_bisac("BIOGRAPHY & AUTOBIOGRAPHY / Business"))["传记"], 1.0)
        self.assertEqual(dict(map_bisac("PHILOSOPHY / History & Surveys"))["哲学"], 1.0)

    def test_tag_mapping(self):
        self.assertEqual(map_douban_tag("人物传记"), [("传记", 1.0)])
        self.assertEqual(map_douban_tag("名言")[0][0], "语录")
        self.assertEqual(map_douban_tag("管理类图书"), [("管理", 1.0)])
        self.assertEqual(map_douban_tag("中国文学"), [("中国文学", 1.0)])
        self.assertEqual(map_douban_tag("完全未知的标签"), [])
        self.assertEqual(map_douban_tag("商业逻辑")[0][0], "商业")


class RuleTests(unittest.TestCase):
    def test_title_patterns(self):
        self.assertIn("传记", rules_mod.detect_title_categories("苏东坡传"))
        self.assertIn("传记", rules_mod.detect_title_categories("史蒂夫·乔布斯传"))
        self.assertIn("传记", rules_mod.detect_title_categories("邓小平时代 评传"))
        self.assertNotIn("传记", rules_mod.detect_title_categories("阿Q正传"))
        self.assertNotIn("传记", rules_mod.detect_title_categories("射雕英雄传"))
        self.assertIn("语录", rules_mod.detect_title_categories("某某语录"))
        self.assertIn("语录", rules_mod.detect_title_categories("马云的话"))
        self.assertIn("语录", rules_mod.detect_title_categories("贝佐斯箴言"))

    def test_compilation_detection(self):
        self.assertTrue(rules_mod.detect_compilation("论语 编著"))
        self.assertTrue(rules_mod.detect_compilation("某书 主编"))
        self.assertFalse(rules_mod.detect_compilation("活着 - 余华"))

    def test_apply_rules_coefficients(self):
        ev = [_ev("douban_tags", "传记"), _ev("douban_tags", "语录")]
        res = rules_mod.apply_rules("某某 编著", ev)
        self.assertTrue(res.is_compilation)
        self.assertLess(res.coefficients["传记"], 1.0)
        self.assertGreater(res.coefficients["语录"], 1.0)
        self.assertLess(res.coefficients["传记"], 0.8)

    def test_consistency_bonus_high_weight_sources(self):
        ev = [
            _ev("clc", "管理", raw="F272", degree=0.9),
            _ev("bisac", "管理", raw="Business & Economics", degree=0.8),
        ]
        res = rules_mod.apply_rules("某书", ev)
        self.assertAlmostEqual(res.coefficients["管理"], 1.2)

    def test_hard_constraint_f_t_b(self):
        ev_one = [_ev("douban_tags", "传记", degree=0.9)]
        res = rules_mod.apply_rules("某书", ev_one, clc_letter="F")
        self.assertEqual(res.hard_constraint_clc, "F")
        self.assertEqual(res.biography_evidence_count, 1)
        self.assertTrue(any("不得排第一" in n for n in res.notes))

        ev_two = [
            _ev("douban_tags", "传记", degree=0.9),
            _ev("bisac", "传记", raw="BIOGRAPHY & AUTOBIOGRAPHY", degree=1.0, strength=0.9),
        ]
        res2 = rules_mod.apply_rules("某书", ev_two, clc_letter="F")
        self.assertEqual(res2.biography_evidence_count, 2)
        self.assertTrue(any("不触发硬约束" in n for n in res2.notes))

        ev_t = [_ev("douban_tags", "传记", degree=0.9)]
        res3 = rules_mod.apply_rules("某书", ev_t, clc_letter="T")
        self.assertEqual(res3.hard_constraint_clc, "T")
        res4 = rules_mod.apply_rules("某书", ev_t, clc_letter="K")
        self.assertEqual(res4.hard_constraint_clc, "")

    def test_review_signals(self):
        signals = rules_mod.extract_review_signals(["这本书讲的哲学很美", "哲学与人生"])
        cats = {s["category"]: s for s in signals}
        self.assertIn("哲学", cats)
        self.assertGreaterEqual(cats["哲学"]["hits"], 2)


class ProviderParsingTests(unittest.TestCase):
    def test_parse_douban_details(self):
        html = (
            '<div id="info"><span class="pl">原作名:</span> The Everything Store<br>'
            '<span class="pl">出版社:</span> <a href="/">中信出版社</a><br>'
            '<span class="pl">ISBN:</span> 9787508642355<br>'
            '<span class="pl">丛书:</span> 奇点系列<br></div>'
        )
        details = providers.parse_douban_details(html)
        self.assertEqual(details["原作名"], "The Everything Store")
        self.assertEqual(details["出版社"], "中信出版社")
        self.assertEqual(details["ISBN"], "9787508642355")
        self.assertEqual(details["丛书"], "奇点系列")

    def test_parse_douban_reviews(self):
        html = '<span class="short">好书 &amp; 推荐</span><span class="short">管理必读</span>'
        self.assertEqual(providers.parse_douban_reviews(html), ["好书 & 推荐", "管理必读"])

    def test_parse_baike_fields_only_trusted(self):
        html = (
            "<dt>类别</dt><dd>哲学</dd>"
            "<dt>题材</dt><dd>思想评传</dd>"
            "<dt>中图分类号</dt><dd>K815.1</dd>"
            "<dt>出版社</dt><dd>四大圣哲</dd>"
            "<dt>出版时间</dt><dd>2020</dd>"
        )
        fields = dict(providers.parse_baike_fields(html))
        self.assertEqual(fields.get("类别"), "哲学")
        self.assertEqual(fields.get("题材"), "思想评传")
        self.assertEqual(fields.get("中图分类号"), "K815.1")
        self.assertNotIn("出版社", fields)
        self.assertNotIn("出版时间", fields)

    def test_baike_evidence_splits_clc(self):
        html = "<dt>类别</dt><dd>哲学</dd><dt>中图分类号</dt><dd>K815.1</dd>"
        with patch.object(providers, "http_get", return_value=html):
            results = providers.baike_evidence("四大圣哲")
        by_source = {r.source: r for r in results}
        self.assertIn("baike", by_source)
        self.assertIn("clc", by_source)
        self.assertEqual(by_source["baike"].raw_items[0]["raw"], "哲学")
        self.assertEqual(by_source["clc"].raw_items[0]["raw"], "K815.1")
        self.assertEqual(by_source["clc"].match_strength, MATCH_STRENGTH_TITLE_FUZZY)

    def test_bisac_evidence_google_books(self):
        payload = json.dumps({"items": [{"volumeInfo": {
            "categories": ["Business & Economics / Leadership"]}}]})
        with patch.object(providers, "http_get", return_value=payload) as mock_get:
            res = providers.bisac_evidence(
                original_title="The Everything Store", original_author="Brad Stone",
                isbn="9780316217629",
            )
        self.assertTrue(res.found)
        self.assertEqual(res.match_strength, MATCH_STRENGTH_ISBN)
        self.assertEqual(res.raw_items[0]["raw"], "Business & Economics / Leadership")
        self.assertIn("googleapis.com", mock_get.call_args[0][0])

    def test_bisac_evidence_missing_source(self):
        with patch.object(providers, "http_get", return_value=None):
            res = providers.bisac_evidence(original_title="X", isbn="123")
        self.assertFalse(res.found)


class LlmParsingTests(unittest.TestCase):
    def test_parse_verdict_validation(self):
        text = "```json\n" + json.dumps({
            "scores": [
                {"category": "管理", "score": 0.9, "evidence": ["中图分类号 F272→管理"]},
                {"category": "自造类别", "score": 0.8, "evidence": ["x"]},
                {"category": "语录", "score": 0.7, "evidence": ["豆瓣标签 语录"]},
                {"category": "商业", "score": 0.6, "evidence": []},
            ],
            "book_type": "专著",
            "uncertainty": "low",
            "reason": "ok",
        }, ensure_ascii=False) + "\n```"
        verdict = llm_judge.parse_verdict(text)
        self.assertIsNotNone(verdict)
        self.assertEqual(set(verdict.scores), {"管理", "语录"})
        self.assertEqual(verdict.scores["管理"], 0.9)
        self.assertEqual(verdict.book_type, "专著")
        self.assertEqual(verdict.uncertainty, "low")
        self.assertEqual(verdict.evidence["语录"], ["豆瓣标签 语录"])

    def test_parse_verdict_invalid(self):
        self.assertIsNone(llm_judge.parse_verdict("not json"))
        self.assertIsNone(llm_judge.parse_verdict('{"scores": []}'))
        self.assertIsNone(llm_judge.parse_verdict('{"scores":[{"category":"管理","score":0.9,"evidence":[]}]}'))

    def test_fallback_verdict_from_initial(self):
        initial = {"candidates": [
            {"category": "哲学", "reason": "黑格尔"},
            {"category": "自造", "reason": "x"},
        ]}
        verdict = llm_judge.fallback_verdict_from_initial(initial)
        self.assertIsNotNone(verdict)
        self.assertEqual(list(verdict.scores), ["哲学"])
        self.assertEqual(verdict.uncertainty, "high")
        self.assertEqual(verdict.book_type, "其他")

    def test_merge_verdicts_average(self):
        a = LlmVerdict(scores={"管理": 0.9, "语录": 0.5}, evidence={"管理": ["e1"]},
                       book_type="专著", uncertainty="medium")
        b = LlmVerdict(scores={"管理": 0.7, "语录": 0.7}, evidence={"管理": ["e2"]},
                       book_type="专著", uncertainty="high")
        merged = llm_judge.merge_verdicts(a, b)
        self.assertAlmostEqual(merged.scores["管理"], 0.8)
        self.assertAlmostEqual(merged.scores["语录"], 0.6)
        self.assertEqual(merged.uncertainty, "high")
        self.assertIn("e1", merged.evidence["管理"])
        self.assertIn("e2", merged.evidence["管理"])


class LlmJudgeAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset_label_cache()

    def tearDown(self):
        reset_label_cache()

    async def test_initial_judgment_filters_closed_set(self):
        async def fake(system, user, **kw):
            return json.dumps({
                "candidates": [
                    {"category": "哲学", "reason": "黑格尔"},
                    {"category": "自造类别", "reason": "x"},
                    {"category": "心理学", "reason": "y"},
                ],
                "is_translation": True,
                "reason": "r",
            }, ensure_ascii=False)

        with patch_llm(fake):
            result = await llm_judge.initial_judgment({"title": "黑格尔作品集"})
        self.assertEqual([c["category"] for c in result["candidates"]], ["哲学", "心理学"])
        self.assertTrue(result["is_translation"])

    async def test_normalize_terms_cached(self):
        calls: List[str] = []

        async def fake(system, user, **kw):
            calls.append(user)
            return json.dumps({"mappings": [{
                "raw": "神奇分类",
                "categories": [
                    {"category": "管理", "match": 0.8},
                    {"category": "不存在", "match": 0.9},
                ],
            }]}, ensure_ascii=False)

        with patch_llm(fake):
            first = await llm_judge.normalize_terms(["神奇分类"])
            second = await llm_judge.normalize_terms(["神奇分类"])
        self.assertEqual(first["神奇分类"], [("管理", 0.8)])
        self.assertEqual(second["神奇分类"], [("管理", 0.8)])
        self.assertEqual(len(calls), 1)

    async def test_adjudicate_and_review_prompts(self):
        systems: List[str] = []

        async def fake(system, user, **kw):
            systems.append(system)
            return json.dumps({"scores": [
                {"category": "管理", "score": 0.9, "evidence": ["中图分类号 F272→管理"]},
            ], "book_type": "专著", "uncertainty": "medium"}, ensure_ascii=False)

        pack = [_ev("clc", "管理", raw="F272", degree=0.9).to_dict()]
        with patch_llm(fake):
            verdict = await llm_judge.adjudicate(
                {"title": "本质"}, pack, rule_notes=["r"], initial=None
            )
            review = await llm_judge.review_verdict(
                {"title": "本质"}, pack, rule_notes=["r"], initial=None, first=verdict
            )
        self.assertIsNotNone(verdict)
        self.assertIsNotNone(review)
        self.assertEqual(len(systems), 2)
        self.assertIn("复核投票", systems[1])
        self.assertNotIn("复核投票", systems[0])

    async def test_fallback_when_adjudicate_invalid(self):
        async def fake(system, user, **kw):
            if "初判" in system:
                return json.dumps({"candidates": [{"category": "哲学", "reason": "黑格尔"}]})
            return "{}"

        with patch_llm(fake):
            initial = await llm_judge.initial_judgment({"title": "黑格尔作品集"})
            verdict = await llm_judge.adjudicate({"title": "黑格尔作品集"}, [], initial=initial)
            fallback = llm_judge.fallback_verdict_from_initial(initial)
        self.assertIsNone(verdict)
        self.assertEqual(fallback.scores, {"哲学": 0.8})


class FusionTests(unittest.TestCase):
    def test_validation_book_benzos(self):
        """《本质：贝佐斯的商业逻辑与领导力法则》→ 管理、语录（传记低于阈值不输出）。"""
        evidence = [
            _ev("clc", "管理", raw="F272.92", strength=MATCH_STRENGTH_ISBN, degree=0.9,
                detail="中图分类号 F272.92"),
            _ev("baike", "管理", raw="管理", strength=MATCH_STRENGTH_TITLE_FUZZY,
                degree=1.0, detail="百度百科信息框·类别"),
            _ev("douban_tags", "管理", raw="管理", strength=MATCH_STRENGTH_TITLE_AUTHOR,
                degree=1.0, detail="豆瓣标签 #1「管理」"),
            _ev("douban_tags", "语录", raw="语录", strength=MATCH_STRENGTH_TITLE_AUTHOR,
                degree=0.97, detail="豆瓣标签 #2「语录」"),
        ]
        verdict = LlmVerdict(
            scores={"管理": 0.9, "语录": 0.7, "传记": 0.3},
            evidence={
                "管理": ["中图分类号 F272.92→管理"],
                "语录": ["豆瓣标签 语录"],
                "传记": ["LLM 推断"],
            },
            book_type="专著",
            uncertainty="low",
        )
        rules = RuleResult()
        selected, all_candidates, low_conf, hard_demoted, _ = fuse_categories(
            evidence, verdict, rules, max_categories=3
        )
        self.assertEqual([fc.category for fc in selected], ["管理", "语录"])
        self.assertNotIn("传记", [fc.category for fc in selected])
        self.assertFalse(low_conf)
        self.assertFalse(hard_demoted)
        chain = selected[0].to_dict()["evidence_chain"]
        self.assertTrue(any(c["source"] == "clc" for c in chain))
        self.assertTrue(any(c["source"] == "llm" for c in chain))
        self.assertTrue(any(c["source"] == "douban_tags" for c in chain))
        self.assertAlmostEqual(selected[0].fused, 1.0)

    def test_validation_book_four_sages(self):
        """《四大圣哲》：CLC K815.1→传记，百科+读者标签→哲学，两者均输出，哲学在前。"""
        evidence = [
            _ev("clc", "传记", raw="K815.1", strength=MATCH_STRENGTH_TITLE_FUZZY,
                degree=0.6, detail="中图分类号 K815.1"),
            _ev("clc", "历史", raw="K815.1", strength=MATCH_STRENGTH_TITLE_FUZZY,
                degree=0.3, detail="中图分类号 K815.1"),
            _ev("baike", "哲学", raw="哲学", strength=MATCH_STRENGTH_TITLE_FUZZY,
                degree=1.0, detail="百度百科信息框·类别"),
            _ev("douban_tags", "哲学", raw="哲学", strength=MATCH_STRENGTH_TITLE_AUTHOR,
                degree=1.0, detail="豆瓣标签 #1「哲学」"),
            _ev("douban_tags", "传记", raw="传记", strength=MATCH_STRENGTH_TITLE_AUTHOR,
                degree=0.9 * 0.97, detail="豆瓣标签 #2「传记」"),
        ]
        verdict = LlmVerdict(
            scores={"哲学": 0.85, "传记": 0.6, "宗教": 0.35},
            evidence={
                "哲学": ["百度百科 类别 哲学", "豆瓣标签 哲学"],
                "传记": ["中图分类号 K815.1"],
                "宗教": ["LLM 推断"],
            },
            book_type="传记",
            uncertainty="low",
        )
        rules = RuleResult()
        selected, _, low_conf, hard_demoted, _ = fuse_categories(
            evidence, verdict, rules, max_categories=3
        )
        self.assertEqual([fc.category for fc in selected], ["哲学", "传记"])
        self.assertFalse(low_conf)
        self.assertFalse(hard_demoted)

    def test_hard_constraint_demotes_biography(self):
        evidence = [
            _ev("clc", "经济", raw="F", strength=MATCH_STRENGTH_ISBN, degree=0.9),
            _ev("douban_tags", "传记", raw="传记", degree=0.9),
        ]
        verdict = LlmVerdict(
            scores={"传记": 0.9, "管理": 0.1, "经济": 0.1},
            evidence={"传记": ["标签"], "管理": ["x"], "经济": ["clc"]},
        )
        rules = rules_mod.apply_rules("某传记书", evidence, clc_letter="F")
        self.assertEqual(rules.hard_constraint_clc, "F")
        selected, _, _, hard_demoted, _ = fuse_categories(evidence, verdict, rules)
        self.assertTrue(hard_demoted)
        self.assertEqual(selected[0].category, "经济")
        self.assertEqual([fc.category for fc in selected][-1], "传记")

    def test_hard_constraint_released_with_two_biography_sources(self):
        evidence = [
            _ev("clc", "经济", raw="F", strength=MATCH_STRENGTH_ISBN, degree=0.9),
            _ev("douban_tags", "传记", raw="传记", degree=0.9),
            _ev("bisac", "传记", raw="BIOGRAPHY & AUTOBIOGRAPHY", degree=1.0,
                strength=MATCH_STRENGTH_TITLE_AUTHOR),
        ]
        verdict = LlmVerdict(
            scores={"传记": 0.9}, evidence={"传记": ["多个来源"]},
        )
        rules = rules_mod.apply_rules("某传记书", evidence, clc_letter="F")
        self.assertEqual(rules.biography_evidence_count, 2)
        selected, _, _, hard_demoted, _ = fuse_categories(evidence, verdict, rules)
        self.assertFalse(hard_demoted)
        self.assertEqual(selected[0].category, "传记")

    def test_consistency_bonus_increases_fused_score(self):
        ev_clc = [_ev("clc", "管理", raw="F272", degree=0.9)]
        ev_both = ev_clc + [_ev("bisac", "管理", raw="Business & Economics", degree=0.8)]
        verdict = None
        rules_one = rules_mod.apply_rules("某书", ev_clc)
        rules_both = rules_mod.apply_rules("某书", ev_both)
        one, _, _, _, _ = fuse_categories(ev_clc, verdict, rules_one)
        both, _, _, _, _ = fuse_categories(ev_both, verdict, rules_both)
        self.assertGreater(both[0].fused, one[0].fused)
        self.assertAlmostEqual(both[0].rule_coefficient, 1.2)

    def test_low_confidence_on_conflict(self):
        evidence = [
            _ev("clc", "管理", raw="F272", strength=MATCH_STRENGTH_ISBN, degree=0.9),
            _ev("bisac", "传记", raw="BIOGRAPHY & AUTOBIOGRAPHY",
                degree=1.0, strength=MATCH_STRENGTH_TITLE_AUTHOR),
        ]
        verdict = LlmVerdict(
            scores={"管理": 0.5, "传记": 0.49},
            evidence={"管理": ["clc"], "传记": ["bisac"]},
        )
        rules = RuleResult()
        selected, _, low_conf, _, reasons = fuse_categories(evidence, verdict, rules)
        self.assertEqual(len(selected), 2)
        self.assertTrue(low_conf)
        self.assertTrue(any("冲突" in r for r in reasons))

    def test_low_confidence_when_top_below_half(self):
        evidence = [_ev("baike", "哲学", degree=0.9, strength=MATCH_STRENGTH_TITLE_FUZZY)]
        verdict = LlmVerdict(scores={"哲学": 0.6}, evidence={"哲学": ["x"]})
        selected, _, low_conf, _, reasons = fuse_categories(evidence, verdict, RuleResult())
        self.assertEqual([fc.category for fc in selected], ["哲学"])
        self.assertGreaterEqual(selected[0].fused, 0.35)
        self.assertLess(selected[0].fused, 0.5)
        self.assertTrue(low_conf)
        self.assertTrue(any("低于" in r for r in reasons))

    def test_threshold_and_ratio_filter(self):
        evidence = [
            _ev("clc", "管理", raw="F272", strength=MATCH_STRENGTH_ISBN, degree=0.9),
            _ev("douban_tags", "商业", raw="商业", degree=0.85),  # 0.42*0.9*0.85=0.32 <0.35
            _ev("douban_tags", "生活", raw="生活", degree=0.5),   # 很低
        ]
        selected, _, _, _, _ = fuse_categories(evidence, None, RuleResult())
        self.assertEqual([fc.category for fc in selected], ["管理"])

    def test_max_three_categories(self):
        evidence = [
            _ev("clc", "管理", raw="F272", strength=MATCH_STRENGTH_ISBN, degree=0.9),
            _ev("douban_tags", "商业", raw="商业", degree=1.0),
            _ev("douban_tags", "语录", raw="语录", degree=1.0),
            _ev("douban_tags", "励志", raw="励志", degree=1.0),
        ]
        selected, _, _, _, _ = fuse_categories(evidence, None, RuleResult(), max_categories=3)
        self.assertEqual(len(selected), 3)


BAIKE_BENZOS = (
    "<dt>类别</dt><dd>管理</dd><dt>中图分类号</dt><dd>F272.92</dd>"
    "<dt>出版社</dt><dd>四大圣哲</dd>"
)
BAIKE_SAGES = "<dt>类别</dt><dd>哲学</dd><dt>中图分类号</dt><dd>K815.1</dd>"
DOUBAN_DETAIL_BENZOS = (
    '<span class="pl">原作名:</span> The Everything Store<br>'
    '<span class="pl">出版社:</span> 中信出版社<br>'
)
DOUBAN_DETAIL_SAGES = '<span class="pl">原作名:</span> Die großen Philosophen<br>'


def make_fake_http_get():
    def fake_get(url: str, timeout: float = 5.0):
        u = unquote(url)
        if "baike.baidu.com" in u:
            if "本质" in u:
                return BAIKE_BENZOS
            if "四大圣哲" in u:
                return BAIKE_SAGES
            return None
        if "book.douban.com/subject/2001" in u:
            if "comments" in u:
                return '<span class="short">讲管理与领导力</span>'
            return DOUBAN_DETAIL_BENZOS
        if "book.douban.com/subject/2002" in u:
            if "comments" in u:
                return '<span class="short">哲学思想评传</span>'
            return DOUBAN_DETAIL_SAGES
        if "googleapis.com" in u or "openlibrary.org" in u:
            return None
        return None
    return fake_get


def make_fake_llm(calls: List[str]):
    async def fake_complete(system: str, user: str, **kwargs):
        calls.append(system)
        if "初判" in system:
            if "本质" in user:
                return json.dumps({
                    "candidates": [
                        {"category": "管理", "reason": "贝佐斯商业领导力"},
                        {"category": "语录", "reason": "法则汇编"},
                        {"category": "传记", "reason": "贝佐斯个人"},
                        {"category": "商业", "reason": "商业逻辑"},
                        {"category": "励志", "reason": "成功"},
                    ],
                    "is_translation": False, "reason": "经管",
                }, ensure_ascii=False)
            if "四大圣哲" in user:
                return json.dumps({
                    "candidates": [
                        {"category": "哲学", "reason": "雅斯贝尔斯哲学家"},
                        {"category": "传记", "reason": "思想家群像"},
                        {"category": "宗教", "reason": "宗教哲学"},
                        {"category": "历史", "reason": "思想史"},
                        {"category": "社科", "reason": "人文"},
                    ],
                    "is_translation": False, "reason": "思想评传",
                }, ensure_ascii=False)
            return json.dumps({"candidates": [{"category": "哲学", "reason": "黑格尔"}],
                               "is_translation": False, "reason": ""})
        if "图书类别归一器" in system:
            return json.dumps({"mappings": []})
        if "图书分类裁决专家" in system:
            if "四大圣哲" in user:
                return json.dumps({
                    "scores": [
                        {"category": "哲学", "score": 0.85,
                         "evidence": ["百度百科 类别=哲学", "豆瓣标签 哲学"]},
                        {"category": "传记", "score": 0.6,
                         "evidence": ["中图分类号 K815.1→传记"]},
                        {"category": "宗教", "score": 0.35,
                         "evidence": ["豆瓣标签/初判 宗教"]},
                    ],
                    "book_type": "传记", "uncertainty": "low", "reason": "思想评传",
                }, ensure_ascii=False)
            if "本质" in user:
                return json.dumps({
                    "scores": [
                        {"category": "管理", "score": 0.9,
                         "evidence": ["中图分类号 F272.92→管理", "豆瓣标签 管理"]},
                        {"category": "语录", "score": 0.7,
                         "evidence": ["豆瓣标签 语录", "副标题 领导力法则"]},
                        {"category": "传记", "score": 0.3,
                         "evidence": ["初判 贝佐斯个人"]},
                    ],
                    "book_type": "专著", "uncertainty": "low", "reason": "经管",
                }, ensure_ascii=False)
            return json.dumps({"scores": [], "book_type": "其他",
                               "uncertainty": "high"}, ensure_ascii=False)
        return None
    return fake_complete


class PipelineIntegrationTests(AsyncTempTestCase):
    def _setup_llm(self):
        settings = __import__("backend.config", fromlist=["get_settings"]).get_settings()
        settings.llm_enabled = True
        settings.classification_web_enabled = True
        settings.classification_source_timeout = 1.0

    async def test_validation_benzos_pipeline(self):
        self._setup_llm()
        catalog = {
            "本质": {
                "suggestions": [{
                    "subject_id": "2001",
                    "title": "本质：贝佐斯的商业逻辑与领导力法则",
                    "author": "安德森", "year": "2020",
                    "url": "https://book.douban.com/subject/2001/",
                }],
                "tags": {"2001": ["管理", "语录", "商业", "领导力", "贝佐斯"]},
            },
        }
        client = FakeDoubanClient(catalog=catalog)
        from book_organizer.filename_parser import parse_filename
        parsed = parse_filename("本质：贝佐斯的商业逻辑与领导力法则 - 安德森.epub")
        calls: List[str] = []
        with patch.object(providers, "http_get", new=make_fake_http_get()), \
                patch_llm(make_fake_llm(calls)):
            initials = await batch_initial_judgments([parsed])
            outcome = await classify_book(
                parsed, client, initial=initials[0], use_llm=True, web_enabled=True,
                timeout=1.0,
            )
        self.assertEqual(outcome.categories, ["管理", "语录"])
        self.assertEqual(outcome.status, "classified")
        self.assertFalse(outcome.low_confidence)
        self.assertEqual(outcome.book_type, "专著")
        self.assertEqual(outcome.match.suggestion.subject_id, "2001")
        self.assertTrue(outcome.debug["sources"]["clc"])
        self.assertTrue(outcome.debug["sources"]["baike"])
        self.assertFalse(outcome.debug["reviewed"])
        self.assertIn("中图分类号", json.dumps(outcome.evidence_chain, ensure_ascii=False))

    async def test_validation_four_sages_pipeline_with_review(self):
        self._setup_llm()
        catalog = {
            "四大圣哲": {
                "suggestions": [{
                    "subject_id": "2002", "title": "四大圣哲",
                    "author": "卡尔·雅斯贝尔斯", "year": "2020",
                    "url": "https://book.douban.com/subject/2002/",
                }],
                "tags": {"2002": ["哲学", "传记", "思想", "雅斯贝尔斯"]},
            },
        }
        client = FakeDoubanClient(catalog=catalog)
        from book_organizer.filename_parser import parse_filename
        parsed = parse_filename("四大圣哲 - 卡尔·雅斯贝尔斯.epub")
        calls: List[str] = []
        with patch.object(providers, "http_get", new=make_fake_http_get()), \
                patch_llm(make_fake_llm(calls)):
            initials = await batch_initial_judgments([parsed])
            outcome = await classify_book(
                parsed, client, initial=initials[0], use_llm=True, web_enabled=True,
                timeout=1.0,
            )
        self.assertEqual(outcome.categories, ["哲学", "传记"])
        self.assertFalse(outcome.low_confidence)
        self.assertTrue(outcome.debug["reviewed"])
        # 初判 + 裁决 + 复核
        adjudication_calls = [s for s in calls if "图书分类裁决专家" in s]
        self.assertEqual(len(adjudication_calls), 2)
        self.assertTrue(any("复核投票" in s for s in adjudication_calls))
        chain_text = json.dumps(outcome.evidence_chain, ensure_ascii=False)
        self.assertIn("K815.1", chain_text)
        self.assertIn("百度百科", chain_text)

    async def test_web_sources_missing_graceful_with_llm_fallback(self):
        self._setup_llm()

        class BadClient(FakeDoubanClient):
            def search(self, query):
                from book_organizer.douban import DoubanError
                raise DoubanError("模拟网络错误")

            def lookup_isbn(self, isbn):
                return None

        client = BadClient()
        from book_organizer.filename_parser import parse_filename
        parsed = parse_filename("黑格尔作品集套装共14册.epub")

        async def fake_llm(system, user, **kwargs):
            if "初判" in system:
                return json.dumps({"candidates": [
                    {"category": "哲学", "reason": "黑格尔"},
                    {"category": "心理学", "reason": "精神现象学"},
                    {"category": "历史", "reason": "哲学史"},
                ], "is_translation": False, "reason": "黑格尔"}, ensure_ascii=False)
            return None  # 裁决/复核调用失败

        with patch.object(providers, "http_get", return_value=None), \
                patch_llm(fake_llm):
            outcome = await classify_book(
                parsed, client, use_llm=True, web_enabled=True, timeout=0.5
            )
        self.assertEqual(outcome.status, "classified")
        self.assertEqual(outcome.categories, ["哲学"])
        self.assertTrue(outcome.low_confidence)
        self.assertEqual(outcome.debug["verdict_source"], "initial_fallback")
        self.assertIn("低置信", outcome.message)

    async def test_offline_mode_skips_web_and_llm(self):
        from book_organizer.filename_parser import parse_filename
        parsed = parse_filename("小王子 - 圣埃克苏佩里.epub")
        calls: List[str] = []
        async def fake_llm(system, user, **kwargs):
            calls.append(system)
            return None
        with patch.object(providers, "http_get") as mock_get, patch_llm(fake_llm, enabled=False):
            outcome = await classify_book(parsed, self.fake, use_llm=False, web_enabled=False)
        self.assertEqual(outcome.status, "classified")
        self.assertEqual(outcome.categories, ["童话"])
        self.assertFalse(outcome.low_confidence)
        mock_get.assert_not_called()
        self.assertEqual(calls, [])
        self.assertTrue(outcome.evidence_chain)
        self.assertIsNone(outcome.book_type or None)

    async def test_result_cache_hit_and_bypass(self):
        from book_organizer.filename_parser import parse_filename
        parsed = parse_filename("小王子 - 圣埃克苏佩里.epub")
        first = await classify_book(parsed, self.fake, use_llm=False, web_enabled=False)
        n_calls = len(self.fake.calls)
        second = await classify_book(parsed, self.fake, use_llm=False, web_enabled=False)
        self.assertEqual(second.categories, first.categories)
        self.assertTrue(second.debug.get("cached"))
        self.assertEqual(len(self.fake.calls), n_calls)
        third = await classify_book(
            parsed, self.fake, use_llm=False, web_enabled=False, no_cache=True
        )
        self.assertFalse(third.debug.get("cached"))
        self.assertGreater(len(self.fake.calls), n_calls)

    async def test_cache_key_prefers_isbn(self):
        from book_organizer.filename_parser import parse_filename
        from backend.classification.pipeline import cache_key
        a = parse_filename("9787536692930.epub")
        b = parse_filename("随便什么书名 - 某人.epub")
        key_a = cache_key(a)
        self.assertIn("isbn:9787536692930", key_a)
        self.assertIn("book:", cache_key(b))


if __name__ == "__main__":
    unittest.main()
