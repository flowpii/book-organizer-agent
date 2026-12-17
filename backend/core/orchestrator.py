# -*- coding: utf-8 -*-
"""编排层：意图识别 → 路由（Organizer / Librarian / Pipeline）→ 流式执行 → 兜底。

参考 EduAgent 的 Orchestrator：
- 规则优先的意图识别（目录路径、选项关键词、整理/问答/整理并解读）；
- 多 Agent 流水线：organize_and_explain（先整理，再由 Librarian 解读报告）；
- 执行前的人工确认（HitL）通过 LangGraph interrupt / Command(resume) 实现；
- 统一输出事件流，由 API 层编码为 SSE。
"""
from __future__ import annotations

import os
import re
from enum import Enum
from typing import Any, AsyncIterator, Dict, List, Optional

from pydantic import BaseModel, Field

from ..agents.librarian import build_librarian_state, get_librarian_graph
from ..agents.organizer import build_initial_state, get_organizer_graph
from ..agents.organizer.options import normalize_options
from ..db import store
from .logger import get_logger
from .memory import thread_config

logger = get_logger(__name__)


class AgentType(str, Enum):
    ORGANIZER = "organizer"
    LIBRARIAN = "librarian"
    ASSISTANT = "assistant"


class ExecutionMode(str, Enum):
    SINGLE = "single"
    PIPELINE = "pipeline"
    CLARIFY = "clarify"


AGENT_DISPLAY = {
    AgentType.ORGANIZER: "图书整理 Agent",
    AgentType.LIBRARIAN: "图书问答 Agent",
    AgentType.ASSISTANT: "智能助手",
}

PIPELINE_ORGANIZE_AND_EXPLAIN = "organize_and_explain"


class AgentRequest(BaseModel):
    message: str = ""
    session_id: str = ""
    user_id: str = "local"
    options: Dict[str, Any] = Field(default_factory=dict)
    directory: Optional[str] = None
    auto_confirm: Optional[bool] = None
    preferred_report_id: Optional[str] = None


class AgentResponse(BaseModel):
    agent_type: str = AgentType.ASSISTANT.value
    agent_display: str = AGENT_DISPLAY[AgentType.ASSISTANT]
    execution_mode: str = ExecutionMode.SINGLE.value
    content: str = ""
    session_id: str = ""
    report_id: Optional[str] = None
    pending_confirmation: Optional[Dict[str, Any]] = None
    route: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


# ---------------------------------------------------------------------- 预过滤
_GREETINGS = {"你好", "您好", "hi", "hello", "hey", "嗨", "在吗", "嗨喽", "早上好", "晚上好", "下午好"}
_THANKS = {"谢谢", "感谢", "thanks", "thank you", "谢了", "多谢"}
_BYES = {"再见", "拜拜", "bye", "goodbye", "下次见"}
_WHO = {"你是谁", "你是什么", "介绍下你自己", "介绍你自己", "你的功能"}
_CAPABILITY = {"你能做什么", "你会什么", "有什么功能", "功能", "怎么用", "如何使用", "使用说明"}


def prefilter_message(message: str) -> Optional[str]:
    """问候/感谢/能力咨询等简单消息直接模板回复，不做路由与 Agent 调用。"""
    text = str(message or "").strip().lower()
    text = text.strip("!！。.?？~～ ")
    if not text or len(text) > 20:
        return None
    if text in _GREETINGS:
        return (
            "你好！我是图书整理助手。\n\n"
            "发送 `整理 <目录路径>` 我就可以帮你按豆瓣分类整理本地电子书；"
            "也可以问我整理报告相关的问题。"
        )
    if text in _THANKS:
        return "不客气！如果还想整理其他目录，或对报告有疑问，随时告诉我。"
    if text in _BYES:
        return "再见！祝你阅读愉快，需要整理图书时随时来找我。"
    if text in _WHO:
        return (
            "我是图书整理助手（Book Organizer Agent），由「图书整理 Agent」和「图书问答 Agent」协作组成：\n\n"
            "- 整理 Agent：扫描目录 → 豆瓣匹配 → 生成计划 → 等待你确认 → 移动/复制到分类目录 → 生成报告；\n"
            "- 问答 Agent：基于整理报告回答分类、未匹配、报告历史等问题。"
        )
    if text in _CAPABILITY:
        from ..agents.librarian.nodes import HELP_TEXT

        return HELP_TEXT
    return None


# ---------------------------------------------------------------------- 消息解析
_QUOTES = ("\"", "'", "“", "”", "‘", "’", "「", "」", "『", "』")
_TRAILING_JUNK = "，。；;,：:!?！？\"'“”‘’「」『』 "
_PATHLIKE_HINTS = ("\\", "/", ":", "~", ".")


def _strip_path_token(raw: str) -> str:
    token = str(raw or "").strip()
    for ch in ("\"", "'", "“", "”", "‘", "’", "「", "」", "『", "』"):
        token = token.strip(ch)
    token = token.rstrip(_TRAILING_JUNK)
    return token.strip()


def _looks_like_path(value: str) -> bool:
    v = value.strip()
    if not v:
        return False
    if re.match(r"^[A-Za-z]:[\\/]", v):
        return True
    if v.startswith(("/", "~/", "~\\", "./", ".\\", "../", "..\\", "\\\\")):
        return True
    if "\\" in v and len(v) >= 2:
        return True
    if "/" in v and not re.match(r"^[a-zA-Z]+://", v) and len(v) >= 2:
        return True
    try:
        return os.path.exists(os.path.expanduser(v))
    except OSError:
        return False


def extract_directory(message: str) -> Optional[str]:
    """从自然语言消息中提取本地目录路径（支持引号包裹、Windows/UNC/Unix/相对路径）。"""
    text = str(message or "")
    if not text.strip():
        return None

    # 1) 引号 / 书名号 / 「」包裹
    for pattern in (r'"([^"]+)"', r"'([^']+)'", r"“([^”]+)”", r"「([^」]+)」", r"『([^』]+)』"):
        for match in re.finditer(pattern, text):
            candidate = _strip_path_token(match.group(1))
            if _looks_like_path(candidate):
                return candidate

    # 2) Windows 盘符路径
    match = re.search(r"(?<![A-Za-z0-9])([A-Za-z]:[\\/][^\s\"'“”‘’「」『』，。；;,!?！？]*)", text)
    if match:
        return _strip_path_token(match.group(1))

    # 3) UNC 路径
    match = re.search(r"(\\\\[^\s\"'“”‘’「」『』，。；;,!?！？]+)", text)
    if match:
        return _strip_path_token(match.group(1))

    # 4) ~/ 与相对路径
    match = re.search(r"(?<![\w:/.])~[\\/][^\s\"'“”‘’「」『』，。；;,!?！？]*", text)
    if match:
        return _strip_path_token(match.group(0))
    match = re.search(r"(?<![\w:/.])\.{1,2}[\\/][^\s\"'“”‘’「」『』，。；;,!?！？]*", text)
    if match:
        return _strip_path_token(match.group(0))

    # 5) Unix 绝对路径（排除 URL 与分数）
    match = re.search(r"(?<![\w:/.])(/[^\s\"'“”‘’「」『』，。；;,!?！？]+)", text)
    if match and not match.group(1).startswith("//"):
        return _strip_path_token(match.group(1))
    return None


_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_to_int(text: str) -> Optional[int]:
    text = text.strip()
    if text.isdigit():
        return int(text)
    if text in _CN_NUM:
        return _CN_NUM[text]
    if text.startswith("十") and len(text) == 2 and text[1] in _CN_NUM:
        return 10 + _CN_NUM[text[1]]
    if len(text) == 2 and text[0] in _CN_NUM and text[1] == "十":
        return _CN_NUM[text[0]] * 10
    return None


def extract_options(message: str) -> Dict[str, Any]:
    """从自然语言中提取整理选项（与 CLI 参数对应）。"""
    text = str(message or "")
    opts: Dict[str, Any] = {}
    if not text.strip():
        return opts

    # 标签数量
    match = re.search(r"(?:最多|不超过|至多|限制为?)\s*([0-9]+|[一二两三四五六七八九十]+)\s*个?\s*(?:分类|标签|类别)?", text)
    if match:
        value = _cn_to_int(match.group(1))
        if value is not None:
            opts["max_tags"] = max(0, value)
    elif re.search(r"(?:取|用|选)\s*前\s*([0-9]+|[一二两三四五六七八九十]+)\s*个", text):
        match = re.search(r"(?:取|用|选)\s*前\s*([0-9]+|[一二两三四五六七八九十]+)\s*个", text)
        value = _cn_to_int(match.group(1)) if match else None
        if value is not None:
            opts["max_tags"] = max(1, value)
            opts["strategy"] = "top"
    if re.search(r"不限(?:标签|分类)?(?:数量|个数)?|所有标签|全部标签|不限制|标签全要", text):
        opts["max_tags"] = 0

    # 保留源文件
    if re.search(r"保留源文件|不删除源文件|不要删除源文件|别删除源文件|只复制|仅复制|源文件保留", text):
        opts["keep_source"] = True

    # 未匹配回退目录
    match = re.search(
        r"(?:未匹配|没匹配|未分类|无标签|匹配不到|找不到)[^。；;，,\n]{0,16}?"
        r"(?:放到|放入|移到|移动到|归入|归到|放在|移至|到)\s*[「“\"']?([^\s「」“”\"'，。；;,]+)",
        text,
    )
    if match:
        from book_organizer.organizer import sanitize_dirname

        candidate = _strip_path_token(match.group(1))
        candidate = re.sub(r"(?:目录|文件夹|里面|中|里)$", "", candidate).strip()
        clean = sanitize_dirname(candidate)
        if clean:
            opts["unmatched_dir"] = clean

    # 冲突策略
    if re.search(r"跳过冲突|冲突(?:时)?跳过|同名跳过|跳过同名|冲突就跳过", text):
        opts["on_conflict"] = "skip"
    elif re.search(r"覆盖(?:同名|冲突|旧文件)?|直接覆盖", text):
        opts["on_conflict"] = "overwrite"

    # 策略
    if re.search(r"按标签顺序|标签原顺序|按原顺序|豆瓣顺序", text):
        opts["strategy"] = "top"
    elif re.search(r"智能选择|smart", text, re.IGNORECASE):
        opts["strategy"] = "smart"

    # 自动确认
    if re.search(r"直接执行|立即执行|马上执行|自动执行|不用确认|无需确认|不需要确认|跳过确认|不要确认|直接开始|直接整理", text):
        opts["auto_confirm"] = True

    # 缓存
    if re.search(r"刷新缓存|忽略缓存|重新请求豆瓣|不用缓存|清空缓存", text):
        opts["refresh"] = True
    if re.search(r"不使用缓存|禁用缓存|不要缓存", text):
        opts["no_cache"] = True

    # 扩展名
    match = re.search(r"(?:只处理|仅处理|只扫描|仅扫描)\s*([A-Za-z0-9,，、\s]+)", text)
    if match:
        tokens = re.findall(r"[A-Za-z0-9]+", match.group(1))
        if tokens:
            opts["extensions"] = ",".join(token.lower() for token in tokens)
    return opts


# ---------------------------------------------------------------------- 意图识别
_ORGANIZE_VERBS = r"(?:整理|归档|扫描|分类)"
_LIBRARY_SUFFIXES = r"(?:报告|结果|记录|历史|汇总|总结|明细|情况|目录|列表|统计)"
_LIBRARY_HINTS = (
    "报告", "结果", "汇总", "总结", "统计", "明细", "历史", "多少", "哪些",
    "为什么", "为啥", "分类目录", "未匹配", "没匹配", "失败", "标签", "怎么用",
    "帮助", "解读", "分析", "解释", "评价", "清单", "记录",
)
_EXPLAIN_HINTS = ("解读", "解释", "分析", "评价", "告诉我", "说明", "汇报", "并告诉", "然后告诉", "顺便", "总结一下", "梳理")
_QUESTION_HINTS = ("?", "？", "多少", "哪些", "哪个", "哪几", "几本", "几个", "为什么", "为啥", "如何", "怎么", "是否")


def _has_organize_intent(message: str, path: Optional[str]) -> bool:
    msg = str(message or "").strip()
    if path:
        if re.search(r"(?:上次|之前|以前|历史|往期|查看|看看|查一下).{0,12}(?:报告|记录|结果)", msg) and not re.search(
            r"(?:整理|归档|扫描|分类).{0,8}(?:目录|文件夹|并|然后|一下)", msg
        ):
            return False
        return True
    if not msg:
        return False
    neg = r"(?!(?:%s|一下?\s*%s))" % (_LIBRARY_SUFFIXES, _LIBRARY_SUFFIXES)
    if re.search(r"^(?:请|帮我|麻烦)?\s*%s%s" % (_ORGANIZE_VERBS, neg), msg):
        return True
    library_question = any(hint in msg for hint in _LIBRARY_HINTS)
    # 「刚才整理了多少本？有哪些分类目录？」这类带疑问词的报告追问交给问答 Agent
    if library_question and any(h in msg for h in _QUESTION_HINTS):
        return False
    target_words = ("目录", "文件夹", "路径", "图书", "书籍", "电子书")
    if library_question and not any(w in msg for w in target_words):
        return False
    if re.search(
        r"(?:帮我|请|麻烦|把|将|开始|需要|想要)\s*[^，。；;,]{0,16}?%s%s"
        % (_ORGANIZE_VERBS, neg),
        msg,
    ):
        return True
    if any(w in msg for w in target_words) and re.search(r"整理|归档", msg):
        if not any(hint in msg for hint in ("报告", "结果", "历史", "记录")):
            return True
    return False


def _has_explain_intent(message: str) -> bool:
    return any(hint in str(message or "") for hint in _EXPLAIN_HINTS)


def _librarian_sub_intent(message: str) -> str:
    msg = str(message or "").lower()
    checks = (
        ("help", ("帮助", "怎么用", "如何使用", "能做什么", "功能", "使用说明", "你是谁", "help")),
        ("why", ("为什么", "为啥", "为何", "原因", "怎么分类", "如何分类", "依据")),
        ("unmatched", ("未匹配", "没匹配", "未分类", "没分类", "失败", "没找到", "未找到", "无标签")),
        ("categories", ("分类目录", "哪些分类", "分类分布", "分类有哪些", "标签", "类别")),
        ("list_books", ("书单", "明细", "每本书", "有哪些书", "文件列表", "列出", "列表")),
        ("interpret", ("解读", "分析", "评价", "总结", "梳理", "汇报")),
        ("history", ("历史", "之前", "以前", "记录", "所有报告", "报告列表", "往期")),
        ("last_summary", ("上次", "最近", "刚才", "整理结果", "汇总", "统计", "多少本", "执行结果", "报告")),
    )
    for name, keywords in checks:
        if any(k in msg for k in keywords):
            return name
    return "overview"


def route_request(request: AgentRequest) -> Dict[str, Any]:
    """规则路由：返回路由决策（含目录、选项、流水线、澄清提示）。"""
    message = str(request.message or "").strip()
    parsed_dir = extract_directory(message) if not request.directory else None
    directory = request.directory or parsed_dir
    parsed_opts = extract_options(message)
    opts = normalize_options(parsed_opts, request.options or {})
    if request.auto_confirm is not None:
        opts["auto_confirm"] = bool(request.auto_confirm)

    organize_intent = _has_organize_intent(message, directory)
    pipeline_intent = organize_intent and _has_explain_intent(message)

    if organize_intent:
        if not directory:
            return {
                "agent_type": AgentType.ORGANIZER,
                "agent_display": AGENT_DISPLAY[AgentType.ORGANIZER],
                "execution_mode": ExecutionMode.CLARIFY.value,
                "confidence": 0.9,
                "reason": "识别到图书整理意图，但缺少本地目录路径",
                "directory": None,
                "options": opts,
                "pipeline": None,
                "clarify": (
                    "请告诉我需要整理的本地目录路径，例如：\n\n"
                    "- `整理 D:\\Books`\n"
                    "- `整理 \"D:\\My Books\" 最多2个分类 未匹配的放到未分类`"
                ),
            }
        if pipeline_intent:
            opts["auto_confirm"] = True
            return {
                "agent_type": AgentType.ORGANIZER,
                "agent_display": AGENT_DISPLAY[AgentType.ORGANIZER],
                "execution_mode": ExecutionMode.PIPELINE.value,
                "confidence": 0.92,
                "reason": "识别到「整理并解读」意图：先由整理 Agent 执行，再由问答 Agent 解读报告",
                "directory": directory,
                "options": opts,
                "pipeline": PIPELINE_ORGANIZE_AND_EXPLAIN,
                "clarify": None,
            }
        return {
            "agent_type": AgentType.ORGANIZER,
            "agent_display": AGENT_DISPLAY[AgentType.ORGANIZER],
            "execution_mode": ExecutionMode.SINGLE.value,
            "confidence": 0.95,
            "reason": "识别到图书整理指令，已提取目录与整理选项",
            "directory": directory,
            "options": opts,
            "pipeline": None,
            "clarify": None,
        }

    sub = _librarian_sub_intent(message)
    labels = {
        "help": "使用帮助", "why": "分类原因", "unmatched": "未匹配查询",
        "categories": "分类目录查询", "list_books": "图书明细", "interpret": "结果解读",
        "history": "历史报告", "last_summary": "最近整理汇总", "overview": "综合问答",
    }
    return {
        "agent_type": AgentType.LIBRARIAN,
        "agent_display": AGENT_DISPLAY[AgentType.LIBRARIAN],
        "execution_mode": ExecutionMode.SINGLE.value,
        "confidence": 0.85 if sub != "overview" else 0.65,
        "reason": "识别为图书问答/报告咨询（%s）" % labels.get(sub, "综合问答"),
        "directory": None,
        "options": opts,
        "pipeline": None,
        "clarify": None,
    }


def _routing_event(decision: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "routing_decision",
        "agent_type": decision["agent_type"].value if isinstance(decision["agent_type"], AgentType) else str(decision["agent_type"]),
        "agent_display": decision["agent_display"],
        "confidence": decision["confidence"],
        "reason": decision["reason"],
        "execution_mode": decision["execution_mode"],
        "directory": decision.get("directory"),
        "options": decision.get("options") or {},
        "pipeline": decision.get("pipeline"),
    }


def _is_confirm_action(action: Any) -> bool:
    if isinstance(action, bool):
        return action
    if isinstance(action, dict):
        for key in ("action", "decision", "confirmed", "confirm", "answer"):
            if key in action:
                return _is_confirm_action(action[key])
        return False
    return str(action or "").strip().lower() in {
        "confirm", "approve", "approved", "yes", "y", "ok", "true", "accept",
        "执行", "确认", "同意", "是",
    }


# ---------------------------------------------------------------------- 图消费
class _GraphRun:
    """消费 LangGraph 的 custom / updates 流，转发自定义事件并记录最终状态。"""

    def __init__(self, graph: Any, graph_input: Any, config: Dict[str, Any]) -> None:
        self.graph = graph
        self.graph_input = graph_input
        self.config = config
        self.values: Dict[str, Any] = {}
        self.pending: bool = False
        self.interrupt: Optional[Dict[str, Any]] = None
        self.last_plan: Optional[Dict[str, Any]] = None
        self.error: Optional[BaseException] = None

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        try:
            async for mode, chunk in self.graph.astream(
                self.graph_input, config=self.config, stream_mode=["custom", "updates"]
            ):
                if mode == "custom":
                    if isinstance(chunk, dict):
                        if chunk.get("type") == "plan":
                            plan = chunk.get("plan")
                            if isinstance(plan, dict):
                                self.last_plan = plan
                        yield chunk
                elif mode == "updates":
                    if not isinstance(chunk, dict):
                        continue
                    for node, update in chunk.items():
                        if node != "__interrupt__":
                            continue
                        items = update if isinstance(update, (list, tuple)) else [update]
                        for intr in items:
                            value = getattr(intr, "value", intr)
                            if not isinstance(value, dict):
                                value = {"type": "plan_confirmation", "prompt": str(value)}
                            self.interrupt = value
                            event = {
                                "type": "interrupt",
                                "kind": value.get("type") or "plan_confirmation",
                                "prompt": value.get("prompt") or "请确认是否继续执行",
                                "directory": value.get("directory") or "",
                                "summary": value.get("summary") or "",
                                "counts": value.get("counts") or {},
                                "plan": self.last_plan,
                            }
                            yield event
        except Exception as exc:  # 兜底：图执行异常不让 SSE 连接崩溃
            self.error = exc
            logger.exception("orchestrator.graph_failed | graph=%s", getattr(self.graph, "name", "graph"))
        try:
            snap = await self.graph.aget_state(self.config)
            self.values = dict(snap.values or {})
            self.pending = bool(snap.next)
        except Exception as exc:
            if self.error is None:
                self.error = exc


class Orchestrator:
    """多 Agent 编排器（模块单例）。"""

    # ---------------------------------------------------------------- 路由
    def route(self, request: AgentRequest) -> Dict[str, Any]:
        return route_request(request)

    # ---------------------------------------------------------------- 元信息
    @staticmethod
    def _meta(
        *,
        session_id: str,
        agent_type: str,
        execution_mode: str = ExecutionMode.SINGLE.value,
        pipeline: Optional[str] = None,
        report_id: Optional[str] = None,
        pending_interrupt: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        pending = None
        if pending_interrupt is not None:
            pending = {
                "kind": pending_interrupt.get("type") or "plan_confirmation",
                "prompt": pending_interrupt.get("prompt") or "",
                "directory": pending_interrupt.get("directory") or "",
                "summary": pending_interrupt.get("summary") or "",
                "counts": pending_interrupt.get("counts") or {},
            }
        display = AGENT_DISPLAY.get(
            AgentType(agent_type) if agent_type in AgentType._value2member_map_ else AgentType.ASSISTANT
        )
        return {
            "type": "meta",
            "session_id": session_id,
            "agent_type": agent_type,
            "agent_display": display,
            "execution_mode": execution_mode,
            "pipeline": pipeline,
            "report_id": report_id,
            "pending_confirmation": pending is not None,
            "confirmation": pending,
        }

    def _done(self, session_id: str, *, report_id: Optional[str] = None,
              interrupted: bool = False, error: Optional[str] = None) -> Dict[str, Any]:
        event: Dict[str, Any] = {
            "type": "done",
            "session_id": session_id,
            "report_id": report_id,
            "interrupted": bool(interrupted),
        }
        if error:
            event["error"] = error
        return event

    # ---------------------------------------------------------------- 统一入口
    async def stream(self, request: AgentRequest) -> AsyncIterator[Dict[str, Any]]:
        """统一对话事件流：路由 → 对应 Agent / 流水线。"""
        decision = self.route(request)
        yield _routing_event(decision)

        mode = decision["execution_mode"]
        if mode == ExecutionMode.CLARIFY.value:
            content = decision.get("clarify") or "请提供目录路径。"
            self._persist_clarify(request, str(content))
            yield {"type": "token", "content": content}
            yield self._meta(
                session_id=request.session_id, agent_type=AgentType.ORGANIZER.value,
                execution_mode=ExecutionMode.CLARIFY.value,
            )
            yield self._done(request.session_id)
            return

        if mode == ExecutionMode.PIPELINE.value:
            async for event in self._run_pipeline(request, decision):
                yield event
            return

        if decision["agent_type"] == AgentType.ORGANIZER:
            state_input = self._organizer_state(request, decision, auto_confirm=None,
                                                record_user_message=True)
            async for event in self._run_organizer_stream(
                state_input, session_id=request.session_id,
                execution_mode=ExecutionMode.SINGLE.value,
            ):
                yield event
            return

        async for event in self._run_librarian_stream(request, message=None,
                                                      record_user_message=True):
            yield event

    # ---------------------------------------------------------------- 状态构造
    @staticmethod
    def _organizer_state(
        request: AgentRequest,
        decision: Dict[str, Any],
        *,
        auto_confirm: Optional[bool],
        record_user_message: bool,
        message: Optional[str] = None,
    ) -> Dict[str, Any]:
        directory = str(decision.get("directory") or request.directory or "")
        text = message or request.message or ("请整理目录 %s" % directory)
        effective_auto = auto_confirm
        if effective_auto is None:
            effective_auto = request.auto_confirm
        return build_initial_state(
            user_id=request.user_id,
            session_id=request.session_id,
            directory=directory,
            message=text,
            options=decision.get("options") or {},
            auto_confirm=effective_auto,
            record_user_message=record_user_message,
        )

    # ---------------------------------------------------------------- Organizer
    async def _run_organizer_stream(
        self,
        state_input: Dict[str, Any],
        *,
        session_id: str,
        execution_mode: str = ExecutionMode.SINGLE.value,
        pipeline: Optional[str] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        config = thread_config(state_input["user_id"], state_input["session_id"])
        run = _GraphRun(get_organizer_graph(), state_input, config)
        async for event in run.events():
            yield event
        if run.error is not None:
            message = "整理过程出错：%s" % run.error
            yield {"type": "error", "message": message}
            yield self._meta(session_id=session_id, agent_type=AgentType.ORGANIZER.value,
                             execution_mode=execution_mode, pipeline=pipeline)
            yield self._done(session_id, error=message)
            return

        values = run.values
        report = values.get("report")
        report_id = values.get("report_id") or (report or {}).get("id")
        if not run.pending:
            response = str(values.get("response") or "").strip()
            if response:
                yield {"type": "token", "content": response}
        yield self._meta(
            session_id=session_id,
            agent_type=AgentType.ORGANIZER.value,
            execution_mode=execution_mode,
            pipeline=pipeline,
            report_id=report_id,
            pending_interrupt=run.interrupt if run.pending else None,
        )
        yield self._done(session_id, report_id=report_id, interrupted=run.pending)

    # ---------------------------------------------------------------- Librarian
    async def _run_librarian_stream(
        self,
        request: AgentRequest,
        *,
        message: Optional[str] = None,
        preferred_report_id: Optional[str] = None,
        record_user_message: bool = True,
    ) -> AsyncIterator[Dict[str, Any]]:
        state = build_librarian_state(
            user_id=request.user_id,
            session_id=request.session_id,
            message=message or request.message,
            preferred_report_id=preferred_report_id or request.preferred_report_id,
            record_user_message=record_user_message,
        )
        config = thread_config(request.user_id, request.session_id)
        run = _GraphRun(get_librarian_graph(), state, config)
        token_count = 0
        async for event in run.events():
            if event.get("type") == "token":
                token_count += 1
            yield event
        if run.error is not None:
            msg = "问答生成失败：%s" % run.error
            yield {"type": "error", "message": msg}
            yield self._meta(session_id=request.session_id, agent_type=AgentType.LIBRARIAN.value)
            yield self._done(request.session_id, error=msg)
            return
        values = run.values
        if token_count == 0:
            answer = str(values.get("answer") or values.get("response") or "").strip()
            if answer:
                yield {"type": "token", "content": answer}
        yield self._meta(session_id=request.session_id, agent_type=AgentType.LIBRARIAN.value)
        yield self._done(request.session_id)

    # ---------------------------------------------------------------- Pipeline
    async def _run_pipeline(
        self, request: AgentRequest, decision: Dict[str, Any]
    ) -> AsyncIterator[Dict[str, Any]]:
        opts = dict(decision.get("options") or {})
        opts["auto_confirm"] = True
        decision = dict(decision)
        decision["options"] = opts
        state_input = self._organizer_state(
            request, decision, auto_confirm=True, record_user_message=True
        )
        config = thread_config(request.user_id, request.session_id)
        run = _GraphRun(get_organizer_graph(), state_input, config)
        async for event in run.events():
            yield event
        if run.error is not None:
            message = "整理过程出错：%s" % run.error
            yield {"type": "error", "message": message}
            yield self._meta(session_id=request.session_id, agent_type=AgentType.ORGANIZER.value,
                             execution_mode=ExecutionMode.PIPELINE.value,
                             pipeline=PIPELINE_ORGANIZE_AND_EXPLAIN)
            yield self._done(request.session_id, error=message)
            return

        values = run.values
        report = values.get("report")
        report_id = values.get("report_id") or (report or {}).get("id")
        response = str(values.get("response") or "").strip()
        if response:
            yield {"type": "token", "content": response}

        if not report:
            yield {"type": "progress", "stage": "pipeline",
                   "message": "本次没有生成整理报告，跳过结果解读。"}
            yield self._meta(
                session_id=request.session_id, agent_type=AgentType.ORGANIZER.value,
                execution_mode=ExecutionMode.PIPELINE.value,
                pipeline=PIPELINE_ORGANIZE_AND_EXPLAIN, report_id=report_id,
                pending_interrupt=run.interrupt if run.pending else None,
            )
            yield self._done(request.session_id, report_id=report_id, interrupted=run.pending)
            return

        yield {"type": "progress", "stage": "pipeline",
               "message": "整理完成，正在解读本次整理结果..."}
        yield {"type": "token", "content": "\n\n---\n\n"}

        lib_state = build_librarian_state(
            user_id=request.user_id,
            session_id=request.session_id,
            message="请解读本次整理结果",
            preferred_report_id=report_id,
            record_user_message=False,
        )
        lrun = _GraphRun(get_librarian_graph(), lib_state, config)
        token_count = 0
        async for event in lrun.events():
            if event.get("type") == "token":
                token_count += 1
            yield event
        if lrun.error is not None:
            yield {"type": "error", "message": "解读生成失败：%s" % lrun.error}
        elif token_count == 0:
            answer = str(lrun.values.get("answer") or "").strip()
            if answer:
                yield {"type": "token", "content": answer}

        yield self._meta(
            session_id=request.session_id, agent_type=AgentType.ORGANIZER.value,
            execution_mode=ExecutionMode.PIPELINE.value,
            pipeline=PIPELINE_ORGANIZE_AND_EXPLAIN,
            report_id=report_id,
        )
        yield self._done(request.session_id, report_id=report_id)

    # ---------------------------------------------------------------- 直接整理
    async def stream_organize(
        self,
        *,
        user_id: str,
        session_id: str,
        directory: str,
        message: str = "",
        options: Optional[Dict[str, Any]] = None,
        auto_confirm: Optional[bool] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """结构化参数直接调用 Organizer Agent（不做意图识别/流水线）。"""
        opts = normalize_options(options or {})
        if auto_confirm is not None:
            opts["auto_confirm"] = bool(auto_confirm)
        decision = {
            "agent_type": AgentType.ORGANIZER,
            "agent_display": AGENT_DISPLAY[AgentType.ORGANIZER],
            "execution_mode": ExecutionMode.SINGLE.value,
            "confidence": 1.0,
            "reason": "直接调用图书整理 Agent（结构化参数）",
            "directory": directory,
            "options": opts,
            "pipeline": None,
            "clarify": None,
        }
        yield _routing_event(decision)
        state_input = build_initial_state(
            user_id=user_id,
            session_id=session_id,
            directory=directory,
            message=message or ("请整理目录 %s" % directory),
            options=opts,
            auto_confirm=auto_confirm,
            record_user_message=True,
        )
        async for event in self._run_organizer_stream(
            state_input, session_id=session_id, execution_mode=ExecutionMode.SINGLE.value
        ):
            yield event

    # ---------------------------------------------------------------- 确认 / 取消
    async def stream_confirm(
        self, *, user_id: str, session_id: str, action: Any
    ) -> AsyncIterator[Dict[str, Any]]:
        """恢复被 interrupt 挂起的 Organizer 图（执行或取消）。"""
        config = thread_config(user_id, session_id)
        graph = get_organizer_graph()
        try:
            snap = await graph.aget_state(config)
        except Exception as exc:
            logger.exception("orchestrator.confirm_state_failed")
            message = "读取待确认计划失败：%s" % exc
            yield {"type": "error", "message": message}
            yield self._done(session_id, error=message)
            return

        if not snap.next:
            message = "当前会话没有待确认的整理计划，可能已经执行或取消。"
            yield {"type": "error", "message": message}
            yield self._meta(session_id=session_id, agent_type=AgentType.ORGANIZER.value)
            yield self._done(session_id, error=message)
            return

        confirmed = _is_confirm_action(action)
        if confirmed:
            yield {"type": "progress", "stage": "confirmed", "message": "已确认，开始执行整理计划..."}
        else:
            yield {"type": "progress", "stage": "cancelled", "message": "已取消执行。"}

        run = _GraphRun(graph, Command(resume={"action": "confirm" if confirmed else "cancel"}), config)
        async for event in run.events():
            yield event
        if run.error is not None:
            message = "执行确认结果时出错：%s" % run.error
            yield {"type": "error", "message": message}
            yield self._meta(session_id=session_id, agent_type=AgentType.ORGANIZER.value)
            yield self._done(session_id, error=message)
            return

        values = run.values
        report = values.get("report")
        report_id = values.get("report_id") or (report or {}).get("id")
        response = str(values.get("response") or "").strip()
        if response:
            yield {"type": "token", "content": response}
        yield self._meta(
            session_id=session_id, agent_type=AgentType.ORGANIZER.value,
            report_id=report_id,
            pending_interrupt=run.interrupt if run.pending else None,
        )
        yield self._done(session_id, report_id=report_id, interrupted=run.pending)

    # ---------------------------------------------------------------- 待确认查询
    async def get_pending_confirmation(self, user_id: str, session_id: str) -> Optional[Dict[str, Any]]:
        config = thread_config(user_id, session_id)
        graph = get_organizer_graph()
        try:
            snap = await graph.aget_state(config)
        except Exception:
            return None
        if not snap.next:
            return None
        values = dict(snap.values or {})
        plan = values.get("plan") or {}
        for task in snap.tasks or []:
            for intr in getattr(task, "interrupts", ()) or ():
                value = getattr(intr, "value", None) or {}
                if isinstance(value, dict):
                    return {
                        "kind": value.get("type") or "plan_confirmation",
                        "prompt": value.get("prompt") or "请确认是否执行整理计划",
                        "directory": value.get("directory") or plan.get("directory") or "",
                        "summary": value.get("summary") or plan.get("summary_text") or "",
                        "counts": value.get("counts") or plan.get("actions_preview") or {},
                        "plan": plan,
                    }
        return None

    # ---------------------------------------------------------------- 同步调用
    async def handle(self, request: AgentRequest) -> AgentResponse:
        """非流式调用：聚合事件流为一次响应（便于测试与脚本调用）。"""
        route: Optional[Dict[str, Any]] = None
        parts: List[str] = []
        pending: Optional[Dict[str, Any]] = None
        report_id: Optional[str] = None
        error: Optional[str] = None
        agent_type = AgentType.ASSISTANT.value
        execution_mode = ExecutionMode.SINGLE.value
        async for event in self.stream(request):
            kind = event.get("type")
            if kind == "routing_decision":
                route = event
                agent_type = event.get("agent_type") or agent_type
                execution_mode = event.get("execution_mode") or execution_mode
            elif kind == "token":
                parts.append(str(event.get("content") or ""))
            elif kind == "interrupt":
                pending = {k: v for k, v in event.items() if k != "type"}
            elif kind == "report":
                report_id = (event.get("report") or {}).get("id") or report_id
            elif kind == "meta":
                report_id = event.get("report_id") or report_id
            elif kind == "error":
                error = event.get("message") or error
        content = "".join(parts).strip()
        if not content and pending is not None:
            content = pending.get("prompt") or ""
        display = AGENT_DISPLAY.get(
            AgentType(agent_type) if agent_type in AgentType._value2member_map_ else AgentType.ASSISTANT
        )
        return AgentResponse(
            agent_type=agent_type,
            agent_display=display,
            execution_mode=execution_mode,
            content=content,
            session_id=request.session_id,
            report_id=report_id,
            pending_confirmation=pending,
            route=route,
            error=error,
        )

    # ---------------------------------------------------------------- 持久化澄清
    @staticmethod
    def _persist_clarify(request: AgentRequest, content: str) -> None:
        try:
            user_id = str(request.user_id or "local")
            session_id = str(request.session_id or "default")
            message = str(request.message or "").strip()
            store.ensure_session(session_id, user_id, title=message[:40] or None)
            if message:
                store.append_message(session_id, user_id, "user", message, agent_type="organizer")
            if content:
                store.append_message(session_id, user_id, "assistant", content, agent_type="organizer")
            store.update_session_memory(session_id, "最近一次请求缺少目录路径，已向用户询问需要整理的本地目录。")
        except Exception:
            logger.exception("orchestrator.persist_clarify_failed")


# 延迟导入 Command（避免与模块加载顺序耦合）
from langgraph.types import Command  # noqa: E402

_orchestrator: Optional[Orchestrator] = None


def get_orchestrator() -> Orchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = Orchestrator()
    return _orchestrator
