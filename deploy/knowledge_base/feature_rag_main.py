"""特征口径 RAG 轻量服务入口（只挂载 /retrieve 与 /health）。

不导入 knowledge_base 的通用问答 LangGraph、Mongo、MinIO、Neo4j 路由，
避免为特征检索引入无关运行时依赖。容器内由 uvicorn 启动：

    uvicorn feature_rag_main:app --host 0.0.0.0 --port 8009

环境变量由 knowledge_base 的 config.py 读取；compose 已直接注入
MILVUS_URL / FEATURE_CHUNKS_COLLECTION / BGE_M3_PATH 等必需变量。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI

# 先导入 knowledge_base 配置模块，再应用本入口的共享配置桥接。
from com.shizhuang.kb.config import config as kb_config
from com.shizhuang.kb.feature_knowledge.api import router as feature_router

# Linux 部署 env 中只有这几项适合直接共享。MILVUS_URL / BGE_* 在部署模板里是
# Linux builtin RAG 的值（可能是 host.docker.internal 或 CPU），不能自动覆盖
# Windows GPU 配置；Windows 专用值使用 RAG_MILVUS_URL / RAG_BGE_*。
_SHARED_ENV_KEYS = (
    "LOG_LEVEL",
    "RAG_RETRIEVAL_TOKEN",
    "FEATURE_CHUNKS_COLLECTION",
    "KNOWLEDGE_ENV",
    "FEATURE_QUALIFIER_PREFIXES",
    "RAG_RETRIEVE_TIMEOUT_SECONDS",
    "RAG_MILVUS_URL",
    "RAG_BGE_M3_PATH",
    "RAG_BGE_DEVICE",
    "RAG_BGE_FP16",
)


def _redact_url(value: str | None) -> str | None:
    """隐藏 URL 中的用户信息与查询参数，避免启动日志泄露凭据。"""
    if not value:
        return value
    try:
        parts = urlsplit(value)
        if parts.username is None and parts.password is None:
            return value
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        if parts.port:
            host += f":{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return "<invalid-url>"


def _parse_env_file(path: Path) -> dict[str, str]:
    """解析简单 KEY=VALUE 文件；忽略注释并去掉可选的外层引号。"""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _apply_shared_deploy_env() -> str | None:
    """读取部署 env 的共享 RAG 项，并覆盖 knowledge_base/.env 中的同名值。

    knowledge_base/config.py 使用 override=True 加载自己的 .env，因此必须在
    导入配置类后再次应用。Windows 专用 Milvus/BGE 可用 RAG_MILVUS_URL、
    RAG_BGE_M3_PATH、RAG_BGE_DEVICE、RAG_BGE_FP16 显式覆盖。

    Returns:
        实际读取的部署 env 路径；未找到时返回 None。

    Raises:
        RuntimeError: RAG_ENV_FILE 显式指定但文件不存在。
    """
    entry_dir = Path(__file__).resolve().parent
    explicit = os.getenv("RAG_ENV_FILE", "").strip()
    if explicit:
        env_path = Path(explicit).expanduser()
        if not env_path.is_file():
            raise RuntimeError(f"RAG_ENV_FILE 不存在：{env_path}")
    else:
        candidates: list[Path] = []
        for base in (entry_dir, entry_dir.parent, entry_dir.parent.parent):
            candidates.extend(
                base / name
                for name in (".env.production", ".env.product", ".env.product.txt")
            )
        env_path = next((path for path in candidates if path.is_file()), None)

    if env_path is not None:
        values = _parse_env_file(env_path)
        for key in _SHARED_ENV_KEYS:
            if key in values:
                os.environ[key] = values[key]

    logging.basicConfig(
        level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    # 以下类属性在 knowledge_base/config.py 导入时已经生成，需同步覆盖。
    feature_config = kb_config.FeatureKnowledgeConfig
    feature_config.chunks_collection = os.getenv(
        "FEATURE_CHUNKS_COLLECTION", ""
    ).strip()
    feature_config.retrieval_token = os.getenv("RAG_RETRIEVAL_TOKEN", "").strip()
    feature_config.env = os.getenv("KNOWLEDGE_ENV", "dev").strip().lower()
    retrieve_timeout = os.getenv("RAG_RETRIEVE_TIMEOUT_SECONDS", "").strip()
    if retrieve_timeout:
        feature_config.retrieve_timeout_seconds = float(retrieve_timeout)
    feature_config.feature_qualifier_prefixes = frozenset(
        item.strip().lower()
        for item in os.getenv("FEATURE_QUALIFIER_PREFIXES", "").split(",")
        if item.strip()
    )

    milvus_url = os.getenv("RAG_MILVUS_URL", "").strip()
    if milvus_url:
        kb_config.MilvusConfig.milvus_url = milvus_url
    bge_path = os.getenv("RAG_BGE_M3_PATH", "").strip()
    if bge_path:
        kb_config.BGEM3Config.BGE_M3_PATH = bge_path
    bge_device = os.getenv("RAG_BGE_DEVICE", "").strip()
    if bge_device:
        kb_config.BGEM3Config.BGE_DEVICE = bge_device
    bge_fp16 = os.getenv("RAG_BGE_FP16", "").strip()
    if bge_fp16:
        kb_config.BGEM3Config.BGE_FP16 = bge_fp16 in ("True", "true", "1")

    return str(env_path) if env_path is not None else None


_shared_env_path = _apply_shared_deploy_env()
logger = logging.getLogger(__name__)
logger.info(
    "[RAG启动] shared_env_file=%s env=%s collection=%s milvus_url=%s "
    "bge_path=%s bge_device=%s bge_fp16=%s retrieval_token_configured=%s "
    "retrieve_timeout_s=%s",
    _shared_env_path or "<未找到，沿用 knowledge_base/.env>",
    kb_config.FeatureKnowledgeConfig.env,
    kb_config.FeatureKnowledgeConfig.chunks_collection,
    _redact_url(kb_config.MilvusConfig.milvus_url),
    kb_config.BGEM3Config.BGE_M3_PATH,
    kb_config.BGEM3Config.BGE_DEVICE,
    kb_config.BGEM3Config.BGE_FP16,
    bool(kb_config.FeatureKnowledgeConfig.retrieval_token),
    kb_config.FeatureKnowledgeConfig.retrieve_timeout_seconds,
)
if not kb_config.FeatureKnowledgeConfig.chunks_collection:
    logger.warning("FEATURE_CHUNKS_COLLECTION 为空，/retrieve 将返回 503")

app = FastAPI(
    title="Feature Knowledge RAG",
    version="1.0.0",
    description="特征口径只读检索：名称直查 + dense/sparse 混合召回",
)
app.include_router(feature_router)


@app.get("/health")
def health() -> dict[str, str]:
    """进程存活检查；不探测 Milvus/模型，避免健康检查触发模型加载。"""
    return {"status": "healthy"}
