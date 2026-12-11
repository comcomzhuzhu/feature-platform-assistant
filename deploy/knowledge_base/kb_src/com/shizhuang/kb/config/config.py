import os
from pathlib import Path

from dotenv import load_dotenv

# 使用绝对路径加载 .env：config.py 在 com/shizhuang/kb/config/ 下，parents[4] 才是项目根
env_path = Path(__file__).resolve().parents[4] / ".env"
load_dotenv(dotenv_path=env_path, override=True)


# mineru的配置信息
class MineruConfig:
    mineru_token = os.getenv('MINERU_TOKEN')

class MinioConfig:
    minio_endpoint = os.getenv("MINIO_ENDPOINT")
    minio_access_key = os.getenv("MINIO_ACCESS_KEY")
    minio_secret_key = os.getenv("MINIO_SECRET_KEY")
    minio_bucket_name = os.getenv("MINIO_BUCKET_NAME")
    minio_img_dir = os.getenv("MINIO_IMG_DIR")

class LLMConfig:
    openai_api_key = os.getenv('OPENAI_API_KEY')
    openai_api_base = os.getenv('OPENAI_API_BASE')
    llm_default_model = os.getenv('LLM_DEFAULT_MODEL')
    # 配置文件当中拿到的所有值，类型都是字符串，拿到代码当中需要强转
    llm_default_temperature = float(os.getenv('LLM_DEFAULT_TEMPERATURE', '0'))
    vl_model = os.getenv('VL_MODEL')
    item_model = os.getenv('ITEM_MODEL')


class MilvusConfig:
    milvus_url = os.getenv("MILVUS_URL")

    chunks_collection = os.getenv("CHUNKS_COLLECTION")

    item_name_collection = os.getenv("ITEM_NAME_COLLECTION")


class MongoConfig:
    MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")

    MONGO_DB = os.getenv("MONGO_DB", "knowledge_base")

    AI_MESSAGE_COLLECTION = os.getenv("AI_MESSAGE_COLLECTION", "ai_message")


class Neo4jConfig:
    """图数据库连接：与 Milvus / Mongo 同机部署（VM 192.168.91.100）"""
    NEO4J_URI = os.getenv("NEO4J_URI", "bolt://192.168.91.100:7687")

    NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")

    NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

    NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")


class KGConfig:
    """知识图谱召回参数。

    图是「增强路」而不是主链路：Neo4j 不可用或没抽到实体时，查询必须照常跑完，
    所以所有失败路径都只记日志、返回空列表，由 RRF 的 or [] 兜底。
    """

    enabled = os.getenv("KG_ENABLED", "true").strip().lower() in ("true", "1", "yes")

    # 子图扩展跳数：1 跳精度高，2 跳能带出「相关概念」但噪声明显上升
    max_hops = int(os.getenv("KG_MAX_HOPS", "2"))

    # 交给 RRF 的图谱召回条数上限
    recall_limit = int(os.getenv("KG_RECALL_LIMIT", "15"))

    # RRF 第三路权重：低于向量路的 1.0，因为字符串实体链接存在噪声
    rrf_weight = float(os.getenv("KG_RRF_WEIGHT", "0.8"))

    @classmethod
    def is_enabled(cls) -> bool:
        return bool(cls.enabled)


class BGEM3Config:
    BGE_M3_PATH = os.getenv("BGE_M3_PATH")
    BGE_DEVICE = os.getenv("BGE_DEVICE")
    BGE_FP16 = os.getenv("BGE_FP16", "True") in ("True", "true", "1")


class MCPConfig:
    mcp_base_url = os.getenv("MCP_DASHSCOPE_BASE_URL")
    mcp_api_key = os.getenv("MCP_API_KEY")


class ReRankConfig:
    workspace_id = os.getenv("WORKSPACE_ID")


class FeatureKnowledgeConfig:
    """特征口径知识库配置；与育儿/产品知识集合严格隔离。"""

    chunks_collection = os.getenv("FEATURE_CHUNKS_COLLECTION", "").strip()
    retrieval_token = os.getenv("RAG_RETRIEVAL_TOKEN", "").strip()
    env = os.getenv("KNOWLEDGE_ENV", "dev").strip().lower()
    retrieve_max_body_bytes = int(os.getenv("RAG_RETRIEVE_MAX_BODY_BYTES", "32768"))
    retrieve_timeout_seconds = float(os.getenv("RAG_RETRIEVE_TIMEOUT_SECONDS", "10"))
    # 仅当两段限定名的左段是已登记库/表名时才去前缀；默认空，避免误删业务前缀。
    feature_qualifier_prefixes = frozenset(
        item.strip().lower()
        for item in os.getenv("FEATURE_QUALIFIER_PREFIXES", "").split(",")
        if item.strip()
    )


class KnowledgeConfig:
    """知识库形态：决定查询入口要不要先把「主体」（商品/型号）对齐上。

    - strict：商品/设备库。先提取主体并在 kb_item_names 里对齐，对不上就把问题拦在检索之前；
      检索时用 item_name 做硬过滤（hak180 那套手册的场景）。
    - open：知识库/行业知识（如育儿）。没有可稳定描述的主体，只做指代消解改写，
      检索不过滤、全库召回，靠重排与引用元数据保证准确与可追溯。

    默认 open：新语料（data/parent_data）没有主体，硬对齐会直接把问题拦掉。
    """

    subject_mode = os.getenv("SUBJECT_MODE", "open").strip().lower()

    @classmethod
    def is_open_subject(cls) -> bool:
        # 再归一化一次：环境变量可能写成 Strict 或带尾部空格，不能只靠 import 时那一次 strip/lower
        return str(cls.subject_mode).strip().lower() != "strict"