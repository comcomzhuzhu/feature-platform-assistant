# 数据向量化
import math
import threading

from pymilvus.model.hybrid import BGEM3EmbeddingFunction

from com.shizhuang.kb.config.config import BGEM3Config
from com.shizhuang.kb.tool.logger import logger

# 后期数据要存入milvus 所以采用pymilvus中的类去向量化

bgem3_model = None
_bgem3_lock = threading.Lock()

# 预热文本：只为触发首次推理时的初始化，内容本身没有语义意义
_WARMUP_TEXT = "模型预热"

# 编码结果非法时的重试次数。模型热了以后一次就对，留一次覆盖偶发抖动
_EMBED_RETRY = 1


def get_bgem3_model():
    """懒加载 BGE-M3 单例。

    上传接口是同步 def，FastAPI 会并发跑在多个线程里，而 BackgroundTasks
    又让多个导入任务同时进到这个函数。没有锁时它们会同时通过空判断，
    各自加载一份 2GB+ 的模型。

    判断用 `is not None` 而不是真值：模型对象可能实现 __len__ / __bool__，
    真值判断在空文档等边界情况下会误判成“未加载”而重复加载。
    """
    global bgem3_model
    # 快路径：已加载就不再进锁，避免每次向量化都拿一次锁
    if bgem3_model is not None:
        return bgem3_model

    with _bgem3_lock:
        # 双检：等锁期间可能已经被别的线程加载完成
        if bgem3_model is None:
            model = BGEM3EmbeddingFunction(
                model_name=BGEM3Config.BGE_M3_PATH,
                device=BGEM3Config.BGE_DEVICE,
                use_fp16=True if BGEM3Config.BGE_FP16 in ("True", "1", 1, True) else False
            )
            # 必须在赋值给全局变量之前跑热：上面的快路径是无锁的，先赋值的话，
            # 等锁的线程立刻就能拿到还没完成初始化的模型。
            #
            # 2026-10-27 真实事故：服务冷启动后 6 个文件并发导入，模型刚加载完
            # 六个线程同时做第一次 encode_documents，dense 1024 维全是 NaN、
            # sparse 是空 dict，Milvus 报 `value 'NaN' is not a number or infinity`。
            # 根因是 fp16 dtype 转换、colbert/sparse linear 的就绪状态都在首次
            # 推理时才完成，并发首调会抢到半就绪的模型。
            model.encode_documents([_WARMUP_TEXT])
            bgem3_model = model
            logger.info("[bge] 模型加载并预热完成")

    return bgem3_model


def get_bge_embedding(texts: list[str]):
    """编码文本，返回 dense（1024 维）与 sparse（{token_id: 权重}）。

    结果做一层合法性校验：dense 出现 NaN/Inf 就是坏向量，直接写 Milvus 只会得到
    `value 'NaN' is not a number or infinity`，看不出是哪条文本出的问题。

    校验不过就重试一次（此时模型已热，通常就正常了），仍不过才报错。
    不做「NaN 清零」：零向量在 COSINE 下会命中全库垃圾，静默写入比报错危险。
    """
    if not texts:
        return {"dense": [], "sparse": []}

    model = get_bgem3_model()

    for attempt in range(_EMBED_RETRY + 1):
        result = model.encode_documents(texts)

        # dense 为每条文本的稠密向量列表；sparse 为 scipy 稀疏矩阵，逐行转成 {token_id: 权重}
        # csr 是稀疏向量常用压缩算法，row.indices 和 row.data 分别表示非零元素的索引和权重
        dense_vectors = [vec.tolist() for vec in result.get("dense")]
        sparse_vectors = [
            dict(zip(row.indices.tolist(), row.data.tolist()))
            for row in result.get("sparse")
        ]

        problem = _find_nan(dense_vectors, sparse_vectors)
        if not problem:
            empty = [index for index, weights in enumerate(sparse_vectors) if not weights]
            if empty:
                # 纯符号文本的 lexical 权重可能被 relu 全部截断，不算错但要留痕迹
                logger.warning(f"[bge] 第 {empty} 条文本稀疏权重为空，可能是纯符号内容")
            return {"dense": dense_vectors, "sparse": sparse_vectors}

        if attempt < _EMBED_RETRY:
            logger.warning(f"[bge] 编码结果异常（{problem}），重试 {attempt + 1}/{_EMBED_RETRY}")
        else:
            raise ValueError(
                f"BGE-M3 编码结果非法：{problem}，文本示例={texts[0][:50]!r}"
            )

    # 循环里要么 return 要么 raise，这句只为让出口完整（正常不可达）
    raise ValueError("BGE-M3 编码失败")


def _find_nan(dense_vectors: list[list[float]], sparse_vectors: list[dict[int, float]]) -> str:
    """返回第一处 NaN/Inf 的描述，全部合法时返回空串。"""
    for index, vector in enumerate(dense_vectors):
        if any(math.isnan(value) or math.isinf(value) for value in vector):
            return f"dense[{index}] 含 NaN/Inf"

    for index, weights in enumerate(sparse_vectors):
        if any(math.isnan(value) or math.isinf(value) for value in weights.values()):
            return f"sparse[{index}] 含 NaN/Inf"

    return ""


if __name__ == '__main__':
    result = get_bge_embedding(['我爱你', '我爱大家'])
    print(result)
