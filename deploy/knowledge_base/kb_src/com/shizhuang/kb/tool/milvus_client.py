import threading

from pymilvus import MilvusClient, AnnSearchRequest, WeightedRanker

from com.shizhuang.kb.config.config import MilvusConfig
from com.shizhuang.kb.tool.logger import logger

milvus_client = None

# 导入接口跑在线程池里，6 个并发文件会同时走到「建集合」这一步；
# 不串行的话，先到的线程刚建出集合、索引还没建完，后到的线程就会把这张半成品表 load 起来
collection_lock = threading.Lock()


def get_milvus_client():
    global milvus_client
    if not milvus_client:
        milvus_client = MilvusClient(
            uri=MilvusConfig.milvus_url,
        )
    return milvus_client


def ensure_collection(collection_name, build_schema, build_index_params):
    """确保集合存在、索引齐全且已加载，整个过程串行。

    为什么要加锁：pymilvus 的 create_collection(schema, index_params) 内部是三步——
    conn.create_collection() → create_index(每个字段一条 RPC) → load_collection()。
    集合在第一步之后就已经「存在」了，其它线程的 has_collection() 立刻变 True，
    紧接着 load_collection 就会报 `there is no vector index on field: [sparse_vector]`
    ——恰好卡在两条建索引 RPC 之间。
    2026-10-27 首次导入 kb_chunks_parenting 时 26 篇挂了 3 篇，就是这个窗口。

    build_schema / build_index_params 传函数而不是现成对象：集合已存在时同样需要索引定义，
    用来补齐「上次只建到一半」的集合。否则那张表会永久停在「有集合、没索引」，每次 load 都失败。

    :param collection_name: 集合名
    :param build_schema: (client) -> CollectionSchema
    :param build_index_params: (client) -> IndexParams
    :return: 已加载的 MilvusClient
    """
    client = get_milvus_client()

    with collection_lock:
        if not client.has_collection(collection_name):
            client.create_collection(
                collection_name=collection_name,
                schema=build_schema(client),
                index_params=build_index_params(client),
            )
        else:
            _create_missing_indexes(client, collection_name, build_index_params(client))

        client.load_collection(collection_name)

    return client


def _create_missing_indexes(client, collection_name, index_params):
    """补齐集合上缺失的索引。索引齐全时直接返回，正常路径零开销。"""
    existing = set(client.list_indexes(collection_name))
    missing = [param for param in index_params if param.index_name not in existing]
    if not missing:
        return

    logger.warning(f"[milvus] 集合 {collection_name} 缺少索引 {[p.index_name for p in missing]}，正在补建")
    # 复用传进来的 IndexParams 类型：create_index 内部会校验 isinstance(index_params, IndexParams)
    client.create_index(collection_name=collection_name, index_params=type(index_params)(missing))


# 打包稀疏向量和稠密向量请求
def get_search_reqs(dense_data, sparse_data,
                    dense_anns_field, sparse_anns_field,
                    dense_param=None, sparse_param=None,
                    limit=10,
                    expr=None):
    if not dense_param:
        dense_param = {
            "metric_type": "COSINE"}

    if not sparse_param:
        sparse_param = {
            "metric_type": "IP"}

    dense_req = AnnSearchRequest(
        data=dense_data,
        anns_field=dense_anns_field,
        param=dense_param,
        limit=limit,
        expr=expr
    )

    sparse_req = AnnSearchRequest(
        data=sparse_data,
        anns_field=sparse_anns_field,
        param=sparse_param,
        limit=limit,
        expr=expr
    )

    return [dense_req, sparse_req]


def hybrid_search(collection_name, reqs, ranker=(0.5, 0.5), limit=10, output_fields=None):
    '''
    milvus混合检索
    :return:
    '''

    weighted_ranker = WeightedRanker(*ranker)  # 加权排名  0 稠密 1 稀疏

    milvus_client = get_milvus_client()

    res = milvus_client.hybrid_search(
        collection_name=collection_name,
        reqs=reqs,
        ranker=weighted_ranker,
        limit=limit,
        output_fields=output_fields
    )

    return res
