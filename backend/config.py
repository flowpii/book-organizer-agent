# -*- coding: utf-8 -*-
"""BookAgent 配置：路径、鉴权、可选 LLM、默认整理参数。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_EXTENSIONS = (
    "epub,mobi,azw3,azw,pdf,txt,djvu,chm,fb2,cbz,cbr,doc,docx,rtf,html,htm"
)


def _load_dotenv() -> None:
    """读取项目根目录的 .env.local / .env（仅补充未设置的环境变量）。"""
    for name in (".env.local", ".env"):
        path = PROJECT_ROOT / name
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def ensure_engine_on_path() -> None:
    """让 backend 能导入同级项目 book-organizer 中的 book_organizer 引擎库。"""
    try:
        import book_organizer  # noqa: F401
        return
    except ImportError:
        pass

    candidates = []
    env_path = os.environ.get("BOOK_ORGANIZER_PATH")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.extend([
        PROJECT_ROOT.parent / "book-organizer",
        PROJECT_ROOT / "vendor" / "book-organizer",
    ])
    for cand in candidates:
        try:
            if (cand / "book_organizer" / "__init__.py").is_file():
                sys.path.insert(0, str(cand))
                return
        except OSError:
            continue


_load_dotenv()
ensure_engine_on_path()


class Settings:
    """运行配置（从环境变量读取；测试可直接修改属性）。"""

    def __init__(self) -> None:
        self.app_name = "BookAgent"
        self.app_version = "1.0.0"
        self.app_env = os.environ.get("BOOK_AGENT_ENV", "local")
        self.host = os.environ.get("BOOK_AGENT_HOST", "127.0.0.1")
        self.port = int(os.environ.get("BOOK_AGENT_PORT", "8731"))
        self.data_dir = Path(
            os.environ.get("BOOK_AGENT_DATA_DIR", str(PROJECT_ROOT / "data"))
        ).expanduser()

        # 鉴权
        self.auth_enabled = _env_bool("BOOK_AGENT_AUTH_ENABLED", True)
        self.jwt_secret = os.environ.get(
            "BOOK_AGENT_JWT_SECRET", "book-agent-dev-secret-change-me"
        )
        self.token_ttl_hours = int(os.environ.get("BOOK_AGENT_TOKEN_TTL_HOURS", "168"))

        # 豆瓣请求与缓存
        self.cache_file = os.environ.get("BOOK_AGENT_CACHE_FILE") or None
        self.default_delay = float(os.environ.get("BOOK_AGENT_DELAY", "1.5"))
        self.default_timeout = float(os.environ.get("BOOK_AGENT_TIMEOUT", "15"))
        self.default_retries = int(os.environ.get("BOOK_AGENT_RETRIES", "3"))
        self.default_max_tags = int(os.environ.get("BOOK_AGENT_MAX_TAGS", "3"))
        self.default_min_score = float(os.environ.get("BOOK_AGENT_MIN_SCORE", "0.72"))

        # 可选 LLM（未配置 DEEPSEEK_API_KEY 时全部走规则模式）
        self.llm_api_key = os.environ.get("DEEPSEEK_API_KEY", "")
        self.llm_base_url = os.environ.get(
            "DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"
        )
        self.llm_model = os.environ.get("BOOK_AGENT_LLM_MODEL", "deepseek-chat")
        self.llm_enabled = bool(self.llm_api_key) and _env_bool(
            "BOOK_AGENT_LLM_ENABLED", True
        )

        # LLM 联网精判分类：候选数上限与最低置信度（不足则不分类）
        self.llm_classify_max_candidates = int(
            os.environ.get("BOOK_AGENT_LLM_MAX_CANDIDATES", "6")
        )
        self.llm_classify_min_confidence = float(
            os.environ.get("BOOK_AGENT_LLM_MIN_CONFIDENCE", "0.60")
        )

        # 统一类别分类机制（backend/classification）
        # LLM 增强开启时是否并发抓取百科/详情/短评/原版 BISAC 等联网证据
        self.classification_web_enabled = _env_bool(
            "BOOK_AGENT_CLASSIFICATION_WEB", True
        )
        # 单个联网证据源超时（秒）；超时按缺失处理，不阻塞主流程
        self.classification_source_timeout = float(
            os.environ.get("BOOK_AGENT_CLASSIFICATION_TIMEOUT", "4")
        )
        # 复核投票使用的更强模型（留空则与主模型相同）
        self.llm_review_model = (
            os.environ.get("BOOK_AGENT_LLM_REVIEW_MODEL", "").strip() or None
        )

    @property
    def db_path(self) -> Path:
        return self.data_dir / "book_agent.db"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def frontend_dist(self) -> Path:
        return PROJECT_ROOT / "frontend" / "dist"

    def default_options(self) -> dict:
        return {
            "max_tags": self.default_max_tags,
            "strategy": "smart",
            "extensions": DEFAULT_EXTENSIONS,
            "unmatched_dir": None,
            "keep_source": False,
            "on_conflict": "rename",
            "min_score": self.default_min_score,
            "delay": self.default_delay,
            "timeout": self.default_timeout,
            "retries": self.default_retries,
            "refresh": False,
            "no_cache": False,
            "auto_confirm": False,
        }


settings = Settings()


def get_settings() -> Settings:
    return settings
