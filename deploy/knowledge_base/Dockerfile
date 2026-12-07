# 特征口径 RAG：只运行 /retrieve，不打包通用问答的 LangGraph/Mongo/Neo4j。
# BGE-M3 模型通过 volume 挂载到 /models/bge-m3，不打进镜像。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    BGE_DEVICE=cpu \
    BGE_FP16=False \
    BGE_M3_PATH=/models/bge-m3 \
    KNOWLEDGE_ENV=production

WORKDIR /app/kb

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

COPY requirements.txt /app/requirements.txt

# 先单独装 CPU torch，避免 requirements 从 PyPI 拉入 CUDA 版（数 GB）。
RUN python -m pip install --index-url "${TORCH_INDEX_URL}" \
        torch==2.14.1 torchvision==0.29.1 \
    && python -m pip install --index-url "${PIP_INDEX_URL}" \
        -r /app/requirements.txt

# 只复制特征检索链路实际依赖的包；日志目录可写。
COPY kb_src/com/__init__.py ./com/__init__.py
COPY kb_src/com/shizhuang/__init__.py ./com/shizhuang/__init__.py
COPY kb_src/com/shizhuang/kb/__init__.py ./com/shizhuang/kb/__init__.py
COPY kb_src/com/shizhuang/kb/config ./com/shizhuang/kb/config
COPY kb_src/com/shizhuang/kb/feature_knowledge ./com/shizhuang/kb/feature_knowledge
COPY kb_src/com/shizhuang/kb/tool/__init__.py ./com/shizhuang/kb/tool/__init__.py
COPY kb_src/com/shizhuang/kb/tool/logger.py ./com/shizhuang/kb/tool/logger.py
COPY kb_src/com/shizhuang/kb/tool/milvus_client.py ./com/shizhuang/kb/tool/milvus_client.py
COPY kb_src/com/shizhuang/kb/tool/get_bge_embeddings.py ./com/shizhuang/kb/tool/get_bge_embeddings.py
COPY kb_src/com/shizhuang/kb/tool/json_format.py ./com/shizhuang/kb/tool/json_format.py
COPY feature_rag_main.py ./feature_rag_main.py

RUN mkdir -p /app/kb/logs /models/bge-m3 \
    && useradd --create-home --uid 10002 raguser \
    && chown -R raguser:raguser /app \
    && chown raguser:raguser /models/bge-m3

USER raguser
EXPOSE 8009

# 健康检查不加载模型；首次 /retrieve 才会加载 BGE-M3。
CMD ["python", "-m", "uvicorn", "feature_rag_main:app", "--host", "0.0.0.0", "--port", "8009"]
