# ruff: noqa: E501
"""生成可直接被 knowledge_base `table` 导入的特征口径 CSV。

数据来源：
- `00_uci_online_retail_fields.csv`：UCI Online Retail 官方变量表的中文转写，
  CC BY 4.0（https://doi.org/10.24432/C5BW33），只转录字段定义，未下载交易明细。
- 其余文件：完全合成的电商/直播特征口径，表名、负责人、feature_id 均为虚构，
  不包含任何公司内部资料。

约束（来自 knowledge_base converters）：
- 每个 CSV 内主特征名不能重复，否则重复行导入失败；同名跨域/跨资源/状态冲突
  必须拆到不同文件。
- `资料版本` 列只进入正文；Milvus 的 source_version 由 CLI `--source-version`
  或整个文件哈希决定。
- 未映射列会并入“其他原始资料”进入正文，不能作为标量过滤字段。

用法（在本仓库根目录）：
    .\\.venv\\Scripts\\python.exe datasets\\scripts\\build_dataset.py
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_DIR = ROOT / "feature_csv"
ADV_DIR = ROOT / "adversarial_csv"
RAW_DIR = ROOT / "raw"

UCI_URL = "https://archive.ics.uci.edu/dataset/352/online+retail"
UCI_LICENSE = "CC BY 4.0"
SYNTHETIC = "SYNTHETIC-仅用于检索联调-非真实业务口径"
PUBLIC_SOURCE = "UCI-Online-Retail-变量表中文转写-CC-BY-4.0"

COLUMNS = [
    "特征名",
    "特征ID",
    "中文名",
    "别名",
    "特征含义",
    "单位",
    "数据类型",
    "统计粒度",
    "统计窗口",
    "来源表",
    "来源字段",
    "加工逻辑",
    "负责人",
    "业务域",
    "资源ID",
    "状态",
    "可信等级",
    "可见范围",
    "更新时间",
    "资料版本",
    "文档链接",
    "数据来源标记",
]

# D3：origin 是导入器/记录字段，不是 CSV 必填列。KB 尚未贯通前由 AI-Service
# 对旧集合默认 EXPORT_SNAPSHOT；这里只在 manifest 声明整批来源。
ORIGIN = "EXPORT_SNAPSHOT"

BASE_UPDATED = "2026-12-01T00:00:00Z"
OLD_UPDATED = "2026-10-15T00:00:00Z"
DEPRECATED_UPDATED = "2026-09-30T00:00:00Z"


def row(
    name: str,
    definition: str,
    *,
    feature_id: str = "",
    display_name: str = "",
    aliases: str = "",
    unit: str = "",
    data_type: str = "",
    grain: str = "",
    window: str = "",
    source_table: str = "",
    source_field: str = "",
    logic: str = "",
    owner: str = "owner_synthetic",
    domain: str = "trade",
    resource: str = "",
    status: str = "ACTIVE",
    trust: str = "trusted",
    visibility: str = "INTERNAL",
    updated_at: str = BASE_UPDATED,
    version: str = "v1",
    doc_url: str = "",
    source: str = SYNTHETIC,
) -> dict[str, str]:
    """按固定列顺序构造一行；默认值均为合成数据常用值。"""
    return {
        "特征名": name,
        "特征ID": feature_id,
        "中文名": display_name,
        "别名": aliases,
        "特征含义": definition,
        "单位": unit,
        "数据类型": data_type,
        "统计粒度": grain,
        "统计窗口": window,
        "来源表": source_table,
        "来源字段": source_field,
        "加工逻辑": logic,
        "负责人": owner,
        "业务域": domain,
        "资源ID": resource or source_table,
        "状态": status,
        "可信等级": trust,
        "可见范围": visibility,
        "更新时间": updated_at,
        "资料版本": version,
        "文档链接": doc_url,
        "数据来源标记": source,
    }


FILES: dict[str, dict] = {}
ADV_FILES: dict[str, dict] = {}


def add_file(filename: str, scenario: str, rows: list[dict[str, str]]) -> None:
    FILES[filename] = {"scenario": scenario, "rows": rows}


def add_adv_file(filename: str, scenario: str, rows: list[dict[str, str]]) -> None:
    """对抗评测构造：违反 D6 的真实数据形态，只能进独立集合。"""
    ADV_FILES[filename] = {"scenario": scenario, "rows": rows}


# 00：真实公开数据字典（8 个原始字段；不是聚合指标）。
add_file(
    "00_uci_online_retail_fields.csv",
    "真实公开字段字典锚点（UCI Online Retail，CC BY 4.0）",
    [
        row(
            "InvoiceNo",
            "交易单号：6 位整数，唯一标识一笔交易；若以字母 c 开头，表示该笔为取消交易。原始字段，非聚合指标。",
            display_name="交易单号",
            aliases="发票号,订单号",
            data_type="Categorical",
            grain="交易",
            source_table="Online Retail.xlsx",
            source_field="InvoiceNo",
            logic="直接读取原始交易表，不做聚合。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "StockCode",
            "商品编码：5 位整数，唯一标识一个不同商品。原始字段，非聚合指标。",
            display_name="商品编码",
            aliases="库存编码,SKU编码",
            data_type="Categorical",
            grain="商品",
            source_table="Online Retail.xlsx",
            source_field="StockCode",
            logic="直接读取原始交易表，不做聚合。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "Description",
            "商品名称：交易行对应的商品文本描述。原始字段，非聚合指标。",
            display_name="商品描述",
            aliases="商品名称,品名",
            data_type="Categorical",
            grain="商品",
            source_table="Online Retail.xlsx",
            source_field="Description",
            logic="直接读取原始交易表，不做聚合。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "Quantity",
            "购买数量：每笔交易中该商品的件数；取消交易可能出现负值。原始字段，非聚合指标。",
            display_name="购买数量",
            aliases="数量,件数",
            unit="件",
            data_type="Integer",
            grain="交易行",
            source_table="Online Retail.xlsx",
            source_field="Quantity",
            logic="直接读取原始交易表，不做聚合；负值通常对应取消。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "InvoiceDate",
            "开票时间：交易生成的日期和时间。原始字段，非聚合指标。",
            display_name="开票时间",
            aliases="交易时间,订单时间",
            data_type="Date",
            grain="交易",
            source_table="Online Retail.xlsx",
            source_field="InvoiceDate",
            logic="直接读取原始交易表，不做聚合。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "UnitPrice",
            "商品单价：每件商品的价格，单位为英镑。原始字段，非聚合指标。",
            display_name="商品单价",
            aliases="单价,售价",
            unit="英镑/件",
            data_type="Continuous",
            grain="交易行",
            source_table="Online Retail.xlsx",
            source_field="UnitPrice",
            logic="直接读取原始交易表，不做聚合。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "CustomerID",
            "客户编号：5 位整数，唯一标识一个客户。原始字段，非聚合指标。",
            display_name="客户编号",
            aliases="顾客ID,用户编号",
            data_type="Categorical",
            grain="客户",
            source_table="Online Retail.xlsx",
            source_field="CustomerID",
            logic="直接读取原始交易表，不做聚合；部分交易该字段可能缺失。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
        row(
            "Country",
            "国家名称：客户所居住国家的名称。原始字段，非聚合指标。",
            display_name="国家",
            aliases="客户国家,地区",
            data_type="Categorical",
            grain="客户",
            source_table="Online Retail.xlsx",
            source_field="Country",
            logic="直接读取原始交易表，不做聚合。",
            owner="UCI 数据集（转写）",
            domain="public_uci_online_retail",
            resource="uci_online_retail",
            visibility="PUBLIC",
            updated_at="2015-11-05T00:00:00Z",
            version="UCI-2015-11-05",
            doc_url=UCI_URL,
            source=PUBLIC_SOURCE,
        ),
    ],
)

# 01：交易域常规唯一特征。
add_file(
    "01_trade_order.csv",
    "唯一精确命中 / 别名命中 / feature_key 硬过滤",
    [
        row(
            "order_pay_amount_1d",
            "订单支付金额：统计日成功支付订单的实付金额合计，剔除取消与全额退款订单；含运费，不含优惠前金额。",
            feature_id="F_TRADE_PAY_AMT_1D",
            display_name="近1天订单支付金额",
            aliases="订单支付额,近一天支付金额",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="统计日",
            window="1d",
            source_table="dwd_trade_order_di",
            source_field="pay_amount",
            logic="按 pay_time 过滤近 1 天，order_status=PAID，sum(pay_amount)；取消单和全额退款单不计入。",
            owner="owner_trade",
            domain="trade",
            resource="dwd_trade_order_di",
        ),
        row(
            "order_cnt_1d",
            "支付订单数：统计日成功支付的订单数量，按订单去重，不包含取消单。",
            feature_id="F_TRADE_ORDER_CNT_1D",
            display_name="近1天支付订单数",
            aliases="支付单量,成交订单数",
            unit="单",
            data_type="BIGINT",
            grain="统计日",
            window="1d",
            source_table="dwd_trade_order_di",
            source_field="order_id",
            logic="count(distinct order_id)，过滤 order_status=PAID 且 pay_time 在近 1 天。",
            owner="owner_trade",
            domain="trade",
            resource="dwd_trade_order_di",
        ),
        row(
            "refund_amount_7d",
            "退款金额：统计日前 7 天内实际退款成功的金额合计，按退款完成时间统计。",
            feature_id="F_TRADE_REFUND_AMT_7D",
            display_name="近7天退款金额",
            aliases="退款额,售后退款金额",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="统计日",
            window="7d",
            source_table="dwd_trade_refund_di",
            source_field="refund_amount",
            logic="按 refund_finish_time 过滤近 7 天且 refund_status=SUCCESS，sum(refund_amount)。",
            owner="owner_after_sale",
            domain="trade",
            resource="dwd_trade_refund_di",
        ),
        row(
            "order_pay_amount_30d",
            "订单支付金额（30 天）：统计日前 30 天成功支付订单的实付金额合计，口径与 order_pay_amount_1d 一致。",
            feature_id="F_TRADE_PAY_AMT_30D",
            display_name="近30天订单支付金额",
            aliases="月支付金额,近30天GMV",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="统计日",
            window="30d",
            source_table="dwd_trade_order_di",
            source_field="pay_amount",
            logic="按 pay_time 过滤近 30 天，order_status=PAID，sum(pay_amount)。",
            owner="owner_trade",
            domain="trade",
            resource="dwd_trade_order_di",
        ),
    ],
)

# 02：用户域常规特征。
add_file(
    "02_user_profile.csv",
    "用户域唯一命中 / 枚举与属性口径",
    [
        row(
            "user_gender",
            "用户性别：基于用户资料与授权信息得到的性别枚举，取值为 male/female/unknown；unknown 表示未填写或无法推断，不得视为缺失后默认 male。",
            feature_id="F_USER_GENDER",
            display_name="用户性别",
            aliases="性别,gender",
            data_type="STRING",
            grain="user_id",
            source_table="dim_user_profile",
            source_field="gender",
            logic="优先取用户自填性别；未授权或缺失时输出 unknown，不使用行为数据推断。",
            owner="owner_user_profile",
            domain="user_profile",
            resource="dim_user_profile",
        ),
        row(
            "user_age_level",
            "用户年龄段：将年龄映射为 18 岁以下、18-24、25-34、35-44、45 岁及以上、未知六档；只输出年龄段，不输出具体年龄。",
            feature_id="F_USER_AGE_LEVEL",
            display_name="用户年龄段",
            aliases="年龄分层,年龄段",
            data_type="STRING",
            grain="user_id",
            source_table="dim_user_profile",
            source_field="age",
            logic="按年龄区间 CASE WHEN 分档；年龄为空或非法时输出 unknown。",
            owner="owner_user_profile",
            domain="user_profile",
            resource="dim_user_profile",
        ),
        row(
            "user_pay_amount_30d",
            "用户近 30 天支付金额：按 user_id 汇总近 30 天成功支付订单实付金额，取消和全额退款订单不计入。",
            feature_id="F_USER_PAY_AMT_30D",
            display_name="用户近30天支付金额",
            aliases="用户月消费金额,用户支付额",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="user_id",
            window="30d",
            source_table="dwd_trade_order_di",
            source_field="pay_amount",
            logic="按 user_id 分组，sum(pay_amount)，过滤 PAID 且 pay_time 在近 30 天。",
            owner="owner_user_profile",
            domain="user_profile",
            resource="dwd_trade_order_di",
        ),
        row(
            "user_active_days_7d",
            "用户近 7 天活跃天数：统计近 7 天内有至少一次有效启动或浏览行为的自然日数量，同一自然日多次访问只计 1 天。",
            feature_id="F_USER_ACTIVE_DAYS_7D",
            display_name="用户近7天活跃天数",
            aliases="活跃天数,周活跃天数",
            unit="天",
            data_type="INT",
            grain="user_id",
            window="7d",
            source_table="dwd_app_event_di",
            source_field="event_date",
            logic="按 user_id 对近 7 天有有效事件的 event_date 去重计数。",
            owner="owner_growth",
            domain="user_profile",
            resource="dwd_app_event_di",
        ),
    ],
)

# 03：商品域常规特征。
add_file(
    "03_item_profile.csv",
    "商品域唯一命中 / 比率口径",
    [
        row(
            "item_like_cnt_7d",
            "商品近 7 天点赞次数：统计期内用户对该商品或其内容的有效点赞次数，取消点赞会冲减。",
            feature_id="F_ITEM_LIKE_CNT_7D",
            display_name="商品近7天点赞次数",
            aliases="点赞数,内容点赞量",
            unit="次",
            data_type="BIGINT",
            grain="item_id",
            window="7d",
            source_table="dwd_item_action_di",
            source_field="action_type",
            logic="按 item_id 汇总近 7 天 like 事件，扣除取消点赞事件。",
            owner="owner_item",
            domain="item_profile",
            resource="dwd_item_action_di",
        ),
        row(
            "item_sales_cnt_30d",
            "商品近 30 天销量：统计期内成功支付订单中的商品件数，按商品维度汇总，取消与全额退款订单不计入。",
            feature_id="F_ITEM_SALES_CNT_30D",
            display_name="商品近30天销量",
            aliases="月销量,商品成交件数",
            unit="件",
            data_type="BIGINT",
            grain="item_id",
            window="30d",
            source_table="dwd_trade_order_item_di",
            source_field="quantity",
            logic="按 item_id 汇总 PAID 订单行 quantity，排除取消与全额退款订单。",
            owner="owner_item",
            domain="item_profile",
            resource="dwd_trade_order_item_di",
        ),
        row(
            "item_ctr_7d",
            "商品近 7 天点击率：商品曝光后被点击的次数除以曝光次数，按事件次数计算；曝光次数为 0 时输出 null，不得输出 0。",
            feature_id="F_ITEM_CTR_7D",
            display_name="商品近7天点击率",
            aliases="商品点击率,CTR",
            unit="比例",
            data_type="DOUBLE",
            grain="item_id",
            window="7d",
            source_table="dwd_item_action_di",
            source_field="action_type",
            logic="sum(click) / sum(impression)，近 7 天；分母为 0 时置 null。",
            owner="owner_item",
            domain="item_profile",
            resource="dwd_item_action_di",
        ),
    ],
)

# 04/05：同名、同域、同派生 key，但 resource_id 不同 -> 跨资源歧义。
for filename, resource, table, logic, definition in [
    (
        "04_click_cnt_resource_event.csv",
        "dwd_app_event_di",
        "dwd_app_event_di",
        "直接基于客户端埋点明细，按 user_id 聚合近 1 天 action=click 的事件次数；含未登录设备，登录后按 user_id 归并。",
        "用户点击次数（明细事件表口径）：基于客户端埋点明细统计用户近 1 天有效点击次数，包含未登录设备归并后的点击。",
    ),
    (
        "05_click_cnt_resource_summary.csv",
        "dws_user_click_1d",
        "dws_user_click_1d",
        "直接读取用户日汇总表的 click_cnt_1d；该表只统计登录用户，且已过滤机器流量。",
        "用户点击次数（日汇总表口径）：取自用户日汇总表的近 1 天点击次数，仅覆盖登录用户并已过滤机器流量。",
    ),
]:
    add_file(
        filename,
        "同名跨资源歧义（同 key、不同 resource_id）",
        [
            row(
                "user_click_cnt_1d",
                definition,
                display_name="用户近1天点击次数",
                aliases="点击次数,用户点击量",
                unit="次",
                data_type="BIGINT",
                grain="user_id",
                window="1d",
                source_table=table,
                source_field="user_id",
                logic=logic,
                owner="owner_behavior",
                domain="user_behavior",
                resource=resource,
            )
        ],
    )

# 06/07：同名、不同域、都没有 feature_id -> 两个 derived key，跨域歧义。
add_file(
    "06_pay_amount_trade.csv",
    "同名跨域歧义：交易域 pay_amount",
    [
        row(
            "pay_amount",
            "支付金额（交易域）：订单实付金额，包含运费、扣除订单级优惠，不扣除售后退款；用于交易 GMV 与支付分析。",
            display_name="实付金额（交易）",
            aliases="支付金额,订单实付金额",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="订单",
            source_table="dwd_trade_order_di",
            source_field="pay_amount",
            logic="取订单 pay_amount；支付成功后计入，售后退款不冲减本字段。",
            owner="owner_trade",
            domain="trade",
            resource="dwd_trade_order_di",
        )
    ],
)
add_file(
    "07_pay_amount_marketing.csv",
    "同名跨域歧义：营销归因域 pay_amount",
    [
        row(
            "pay_amount",
            "支付金额（营销归因域）：经营销活动归因模型认定由该活动带来的支付金额，采用末次点击归因，可能与交易域订单实付金额不一致。",
            display_name="归因支付金额（营销）",
            aliases="活动支付金额,归因GMV",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="活动",
            source_table="dwd_marketing_attribution_di",
            source_field="attributed_pay_amount",
            logic="按 campaign_id 汇总末次点击归因的订单实付金额；跨活动不重复归因。",
            owner="owner_marketing",
            domain="marketing",
            resource="dwd_marketing_attribution_di",
        )
    ],
)

# 08/09：同 feature_id、同域、同资源，仅状态与口径不同 -> ACTIVE+DEPRECATED 冲突。
# D6 明确真实数据不应出现同一 feature_id 两行，因此这两个文件只作对抗评测构造。
add_adv_file(
    "08_refund_rate_active.csv",
    "同身份状态冲突：退款率当前 ACTIVE 口径",
    [
        row(
            "refund_rate_30d",
            "退款率（当前口径）：近 30 天退款成功金额除以同期支付金额；金额口径，分母为支付成功订单实付金额，取消单不计入。",
            feature_id="F_REFUND_RATE_30D",
            display_name="近30天退款率（金额）",
            aliases="退款金额率,售后退款率",
            unit="比例",
            data_type="DOUBLE",
            grain="统计日",
            window="30d",
            source_table="dws_trade_after_sale_30d",
            source_field="refund_amount / pay_amount",
            logic="sum(refund_success_amount_30d) / sum(pay_amount_30d)；分母为 0 时置 null。",
            owner="owner_after_sale",
            domain="trade",
            resource="dws_trade_after_sale_30d",
            status="ACTIVE",
            updated_at=BASE_UPDATED,
            version="v2-金额口径",
        )
    ],
)
add_adv_file(
    "09_refund_rate_deprecated.csv",
    "同身份状态冲突：退款率旧 DEPRECATED 口径",
    [
        row(
            "refund_rate_30d",
            "退款率（旧口径，已废弃）：近 30 天发生退款的订单数除以同期支付订单数；订单数口径，与当前金额口径不可直接比较。",
            feature_id="F_REFUND_RATE_30D",
            display_name="近30天退款率（订单数旧口径）",
            aliases="退款订单率,旧退款率",
            unit="比例",
            data_type="DOUBLE",
            grain="统计日",
            window="30d",
            source_table="dws_trade_after_sale_30d",
            source_field="refund_order_cnt / pay_order_cnt",
            logic="count(distinct refund_order_id) / count(distinct pay_order_id)；2026-11 起被金额口径替代。",
            owner="owner_after_sale",
            domain="trade",
            resource="dws_trade_after_sale_30d",
            status="DEPRECATED",
            updated_at=OLD_UPDATED,
            version="v1-订单数口径",
        )
    ],
)

# 10：唯一 DEPRECATED，用于“非历史问法应澄清、历史问法可用旧证据”。
add_file(
    "10_user_retention_deprecated.csv",
    "唯一 DEPRECATED：状态澄清与历史问法",
    [
        row(
            "user_retention_7d",
            "7 日留存率（旧口径，已废弃）：新增用户在第 7 天仍有登录行为的比例；旧口径把启动视为登录，2026-10 后已被基于有效行为的新留存定义替代，本资料仅用于历史对账。",
            feature_id="F_USER_RETENTION_7D",
            display_name="7日留存率（旧登录口径）",
            aliases="七日留存,旧留存率",
            unit="比例",
            data_type="DOUBLE",
            grain="新增用户批次",
            window="7d",
            source_table="dws_user_retention_7d",
            source_field="retained_user_cnt / new_user_cnt",
            logic="第 7 天有启动的新增用户数 / 当日新增用户数；2026-09-30 停止更新。",
            owner="owner_growth",
            domain="user_profile",
            resource="dws_user_retention_7d",
            status="DEPRECATED",
            updated_at=DEPRECATED_UPDATED,
            version="v1-历史对账版",
        )
    ],
)

# 11：UNKNOWN 状态与未确认资料。
add_file(
    "11_live_metrics.csv",
    "UNKNOWN 状态 / 直播域",
    [
        row(
            "live_watch_duration_1d",
            "直播观看时长：用户在直播间的有效观看总时长，单位秒；是否包含后台播放仍待确认，当前状态未知，不应用于结算。",
            feature_id="F_LIVE_WATCH_DURATION_1D",
            display_name="近1天直播观看时长",
            aliases="观看时长,直播停留时长",
            unit="秒",
            data_type="BIGINT",
            grain="user_id,room_id",
            window="1d",
            source_table="dwd_live_watch_di",
            source_field="watch_duration",
            logic="汇总播放会话时长；后台播放与静音时长是否剔除待确认。",
            owner="owner_live",
            domain="live",
            resource="dwd_live_watch_di",
            status="UNKNOWN",
            trust="unverified",
        ),
        row(
            "anchor_response_time_1d",
            "主播平均响应时长：直播期间主播回复用户评论的平均秒数；仅统计有回复的评论，无回复时不参与平均。",
            feature_id="F_ANCHOR_RESPONSE_TIME_1D",
            display_name="主播平均响应时长",
            aliases="响应时长,回复耗时",
            unit="秒",
            data_type="DOUBLE",
            grain="anchor_id",
            window="1d",
            source_table="dwd_live_comment_di",
            source_field="response_latency",
            logic="avg(comment_response_latency)，仅统计主播已回复评论。",
            owner="owner_live",
            domain="live",
            resource="dwd_live_comment_di",
            status="ACTIVE",
        ),
    ],
)

# 12：限定名规范化边界。
add_file(
    "12_prefix_and_noise.csv",
    "三段限定名自动去前缀 / 未登记两段前缀保留 / 噪声名称",
    [
        row(
            "db.order.dwd_trade_order_di.order_discount_amount_1d",
            "订单优惠金额：统计日成功支付订单中由平台或商家承担的优惠金额合计；三段限定名在规范化时取最后一段作为特征名。",
            display_name="近1天订单优惠金额",
            aliases="优惠金额,折扣金额",
            unit="元",
            data_type="DECIMAL(18,2)",
            grain="统计日",
            window="1d",
            source_table="dwd_trade_order_di",
            source_field="discount_amount",
            logic="按 pay_time 过滤近 1 天且 PAID，sum(discount_amount)。",
            owner="owner_trade",
            domain="trade",
            resource="dwd_trade_order_di",
        ),
        row(
            "User.Feature",
            "业务前缀示例特征：名称本身包含 User 业务前缀；在未登记 FEATURE_QUALIFIER_PREFIXES 时，两段名称必须整体保留为 user_feature，不能盲目删除 User 前缀。",
            display_name="User 前缀示例",
            aliases="业务前缀示例特征",
            data_type="STRING",
            grain="user_id",
            source_table="dim_user_profile",
            source_field="feature_flag",
            logic="仅用于验证名称规范化，不对应真实业务指标。",
            owner="owner_platform",
            domain="platform",
            resource="dim_user_profile",
        ),
    ],
)

# 13：未确认口径，用于验证 unverified 不能被写成确定事实。
add_file(
    "13_unverified_metric.csv",
    "unverified 资料：只能转述为未确认讨论",
    [
        row(
            "risk_label_v2",
            "风险标签 v2（待确认）：拟根据用户近 30 天退款、拒收与投诉行为生成风险等级；阈值和标签枚举尚未由风控负责人确认，不能作为正式风险结论。",
            feature_id="F_RISK_LABEL_V2",
            display_name="风险标签v2（待确认）",
            aliases="风险等级v2,风控标签",
            data_type="STRING",
            grain="user_id",
            window="30d",
            source_table="dws_user_risk_label_v2",
            source_field="risk_level",
            logic="草案：按退款率、拒收率和投诉次数加权分档；权重未确认。",
            owner="owner_risk_pending",
            domain="risk",
            resource="dws_user_risk_label_v2",
            status="ACTIVE",
            trust="unverified",
            version="draft-待确认",
        )
    ],
)


# 14：序列特征。与聚合次数特征分开定义，重点写清元素含义、顺序、去重与截断。
add_file(
    "14_user_sequence_features.csv",
    "用户行为序列：点击/点赞/曝光/搜索/支付商品 ID 序列（数组类型，非聚合指标）",
    [
        row(
            "user_content_click_list",
            "用户内容点击序列：按点击时间升序保存最近 100 个有效点击的内容 item_id，最新点击位于序列末尾；同一内容重复点击会保留重复元素，不做去重；已判定为机器流量或撤回的点击剔除。窗口为近 30 天，不足 100 条时按实际数量返回，无点击时为空数组。",
            feature_id="F_USER_CONTENT_CLICK_LIST",
            display_name="用户内容点击序列",
            aliases="content_click_list,内容点击列表,点击序列",
            unit="item_id 序列",
            data_type="ARRAY<BIGINT>",
            grain="user_id",
            window="最近100条且近30天",
            source_table="dwd_user_content_click_di",
            source_field="item_id,event_time",
            logic="从有效点击明细按 user_id 过滤近 30 天，按 event_time 升序排列，取最近 100 条的 item_id；重复点击保留。",
            owner="owner_user_behavior",
            domain="user_behavior",
            resource="dwd_user_content_click_di",
        ),
        row(
            "user_like_list",
            "用户点赞序列：保存用户当前仍有效的点赞内容 item_id，按首次点赞时间升序排列，最近点赞位于末尾，最多 50 个；取消点赞后对应 item_id 从序列移除，再次点赞视为新的首次点赞。无有效点赞时为空数组。",
            feature_id="F_USER_LIKE_LIST",
            display_name="用户点赞序列",
            aliases="like_list,内容点赞列表,点赞序列",
            unit="item_id 序列",
            data_type="ARRAY<BIGINT>",
            grain="user_id",
            window="当前有效点赞且最多50条",
            source_table="dwd_user_content_like_di",
            source_field="item_id,like_time",
            logic="聚合点赞与取消点赞事件，保留 like_status=VALID 的内容，按首次有效 like_time 升序取最近 50 个 item_id。",
            owner="owner_user_behavior",
            domain="user_behavior",
            resource="dwd_user_content_like_di",
        ),
        row(
            "user_item_exposure_list",
            "用户商品曝光序列：按曝光时间升序保存最近 200 个有效曝光商品 item_id，最新曝光在末尾；同一商品多次曝光保留重复元素；曝光停留时长为 0 或被反作弊判定为无效的记录剔除。窗口为近 7 天。",
            feature_id="F_USER_ITEM_EXPOSURE_LIST",
            display_name="用户商品曝光序列",
            aliases="exposure_list,item_show_list,曝光序列",
            unit="item_id 序列",
            data_type="ARRAY<BIGINT>",
            grain="user_id",
            window="最近200条且近7天",
            source_table="dwd_item_exposure_di",
            source_field="item_id,event_time",
            logic="过滤有效曝光事件，按 user_id + event_time 升序取最近 200 条 item_id；重复曝光不去重。",
            owner="owner_recommend",
            domain="user_behavior",
            resource="dwd_item_exposure_di",
        ),
        row(
            "user_search_query_list",
            "用户搜索词序列：按搜索时间升序保存最近 50 次有效搜索的原始 query 文本，最新搜索在末尾；连续重复搜索不去重，但空 query、敏感词拦截请求和机器流量不进入序列。窗口为近 30 天。",
            feature_id="F_USER_SEARCH_QUERY_LIST",
            display_name="用户搜索词序列",
            aliases="search_query_list,query_list,搜索序列",
            unit="query 文本序列",
            data_type="ARRAY<STRING>",
            grain="user_id",
            window="最近50条且近30天",
            source_table="dwd_search_query_di",
            source_field="query,search_time",
            logic="过滤 search_status=SUCCESS 的有效搜索，按 search_time 升序取最近 50 条 query 原文；连续重复保留。",
            owner="owner_search",
            domain="user_behavior",
            resource="dwd_search_query_di",
        ),
        row(
            "user_pay_item_list",
            "用户支付商品序列：按支付时间升序保存最近 50 个成功支付订单行中的商品 item_id，同一订单购买多件不同商品时按订单行排列，同一商品多件只记录一次 item_id；取消和全额退款订单剔除。窗口为近 90 天。",
            feature_id="F_USER_PAY_ITEM_LIST",
            display_name="用户支付商品序列",
            aliases="pay_item_list,purchase_list,购买商品序列",
            unit="item_id 序列",
            data_type="ARRAY<BIGINT>",
            grain="user_id",
            window="最近50个订单行且近90天",
            source_table="dwd_trade_order_item_di",
            source_field="item_id,pay_time,order_id",
            logic="筛选 PAID 且非全额退款的订单行，按 pay_time、order_id 升序取最近 50 个 item_id；同一订单行同商品去重。",
            owner="owner_trade",
            domain="user_behavior",
            resource="dwd_trade_order_item_di",
        ),
        row(
            "user_content_click_cnt_1d",
            "用户内容点击次数（近 1 天）：聚合统计值，不是序列；按 user_id 统计近 1 天有效内容点击次数，同一内容重复点击按事件次数累加。用于与 user_content_click_list 区分「次数」和「ID 序列」。",
            feature_id="F_USER_CONTENT_CLICK_CNT_1D",
            display_name="用户内容点击次数（近1天）",
            aliases="内容点击次数,content_click_cnt",
            unit="次",
            data_type="BIGINT",
            grain="user_id",
            window="1d",
            source_table="dwd_user_content_click_di",
            source_field="item_id,event_time",
            logic="按 user_id 统计近 1 天有效点击事件数，不做 item_id 去重。",
            owner="owner_user_behavior",
            domain="user_behavior",
            resource="dwd_user_content_click_di",
        ),
    ],
)


def _validate_contract() -> dict[str, object]:
    """生成前校验 D6 与 origin 约定，防止后续手工加行破坏分层。"""
    feature_ids: dict[str, str] = {}
    for filename, info in FILES.items():
        names = [row["特征名"] for row in info["rows"]]
        if len(names) != len(set(names)):
            raise SystemExit(f"{filename} 内存在重复主特征名，导入会失败")
        for item in info["rows"]:
            if not item["特征含义"]:
                raise SystemExit(f"{filename} 存在空特征含义")
            feature_id = item["特征ID"]
            if feature_id:
                if feature_id in feature_ids:
                    raise SystemExit(
                        "D6：正常证据集合中同一 feature_id 必须只有一行："
                        f"{feature_id}（{feature_ids[feature_id]} / {filename}）"
                    )
                feature_ids[feature_id] = filename
    return {
        "normal_unique_feature_id": True,
        "normal_feature_id_count": len(feature_ids),
        "same_file_duplicate_names": 0,
        "origin": ORIGIN,
        "origin_in_csv": False,
    }


def write_outputs() -> None:
    checks = _validate_contract()
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    ADV_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "created_at": "2026-12-05",
        "import_contract": {
            "required_columns": ["特征名", "特征含义"],
            "same_file_duplicate_primary_name": "导入失败；同名跨域/跨资源必须分文件",
            "source_version": "由 --source-version 或整个文件 SHA-256 决定；资料版本列只进正文",
            "collection": "/retrieve 要求集合已存在；首次正式导入会由导入器自动创建",
            "suggested_collection": "kb_feature_chunks_evidence_20261205",
            "adversarial_collection": "kb_feature_chunks_adversarial_20261205",
            "source_version_arg": "dataset-20261205",
            "dry_run": "python -m com.shizhuang.kb.feature_knowledge.import_data table <csv> --dry-run --source-version dataset-20261205",
            "import_one": "python -m com.shizhuang.kb.feature_knowledge.import_data table <csv> --source-version dataset-20261205",
            "retrieve_service": "com.shizhuang.kb.web.service.query_service，默认端口 8009",
            "check": "python datasets/scripts/check_retrieval.py --base-url http://127.0.0.1:8009",
            "known_observation": "R03 三段限定名的名称直查可能不命中；向量路与 AI-Service 二次规范化仍可能召回",
            "no_relevance_threshold": "无关 query 也可能返回最近邻；空结果断言应使用不可能的 resource_ids",
        },
        "contract_checks": checks,
        "layered_design": {
            "doc": "discuss/20261205-feature-knowledge-layered-design.md",
            "normal_csv_role": "口径证据层；状态/负责人/特征ID/来源表只作召回线索，不是权威事实",
            "origin": "整批来源语义为 EXPORT_SNAPSHOT，但不写成 CSV 列；KB 尚未贯通 origin，AI-Service 对旧集合默认 EXPORT_SNAPSHOT，KB 实现后应由导入器写入",
            "trust": "trust 表达内容可信度，与 origin 解耦；trusted 不代表权威目录",
            "d6_no_versions": "正常数据同一 feature_id 只有一行；08/09 的 ACTIVE+DEPRECATED 已移到 adversarial_csv",
            "storage_lineage": "存储类型/在线索引/上下游不进 CSV，归权威层；来源表/来源字段保留作线索",
            "sop": "datasets/sop/feature_platform_sop.jsonl 是 SOP 独立集合种子；KB 尚无 source_type=SOP，不能导入当前 table 路径",
            "catalog": "datasets/expected/catalog_resolve_responses.json 是伪接口响应样例；真实权威接口未实现",
        },
        "source_policy": {
            "public": "UCI Online Retail 变量表中文转写，CC BY 4.0，仅字段定义",
            "synthetic": "其余全部为合成数据，表名/负责人/ID 均虚构，不含内部资料",
        },
        "files": [],
        "adversarial_files": [],
    }
    total = 0
    for filename, info in sorted(FILES.items()):
        path = CSV_DIR / filename
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(info["rows"])
        total += len(info["rows"])
        manifest["files"].append(
            {"file": filename, "rows": len(info["rows"]), "scenario": info["scenario"]}
        )

    adversarial_total = 0
    for filename, info in sorted(ADV_FILES.items()):
        path = ADV_DIR / filename
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(info["rows"])
        adversarial_total += len(info["rows"])
        manifest["adversarial_files"].append(
            {"file": filename, "rows": len(info["rows"]), "scenario": info["scenario"]}
        )

    # 从旧位置移除已归类为对抗构造的文件，避免误导入正常证据集合。
    for filename in ADV_FILES:
        stale = CSV_DIR / filename
        if stale.exists():
            stale.unlink()

    raw_dictionary = RAW_DIR / "uci_online_retail_data_dictionary.csv"
    raw_rows = [
        ("InvoiceNo", "ID", "a 6-digit integral number uniquely assigned to each transaction. If this code starts with letter 'c', it indicates a cancellation", "交易单号；以 c 开头表示取消", "", "no"),
        ("StockCode", "ID", "a 5-digit integral number uniquely assigned to each distinct product", "商品编码", "", "no"),
        ("Description", "Feature", "product name", "商品名称", "", "no"),
        ("Quantity", "Feature", "the quantities of each product (item) per transaction", "每笔交易中该商品的数量", "", "no"),
        ("InvoiceDate", "Feature", "the day and time when each transaction was generated", "交易生成日期与时间", "", "no"),
        ("UnitPrice", "Feature", "product price per unit", "商品单价", "sterling", "no"),
        ("CustomerID", "Feature", "a 5-digit integral number uniquely assigned to each customer", "客户编号", "", "no"),
        ("Country", "Feature", "the name of the country where each customer resides", "客户居住国家", "", "no"),
    ]
    with raw_dictionary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["variable_name", "role", "description_en", "description_zh", "units", "missing_values", "source_url", "license", "accessed_at"]
        )
        for item in raw_rows:
            writer.writerow([*item, UCI_URL, UCI_LICENSE, "2026-12-05"])

    manifest["total_rows"] = total
    manifest["adversarial_total_rows"] = adversarial_total
    manifest["raw_dictionary"] = raw_dictionary.name
    (ROOT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"正常证据：{len(FILES)} 个 CSV，共 {total} 行 -> {CSV_DIR}")
    print(f"对抗构造：{len(ADV_FILES)} 个 CSV，共 {adversarial_total} 行 -> {ADV_DIR}")
    print(f"原始数据字典 -> {raw_dictionary}")


if __name__ == "__main__":
    write_outputs()
