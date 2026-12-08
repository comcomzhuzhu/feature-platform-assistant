# 特征总表（37 条，其中可评测 23 条）

> 由 `generate_gold_questions.py` 生成，用于金标标注；请勿手工编辑本文件。
> 「可评测=否」表示该行没有特征 ID（UCI 公开字段字典或同名参考行），只作参考。

| 特征名 | 特征ID | 中文名 | 别名 | 业务域 | 状态 | 数据类型 | 单位 | 来源表 | 负责人 | 资料版本 | 所属文件 | 可评测 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| order_cnt_1d | F_TRADE_ORDER_CNT_1D | 近1天支付订单数 | 支付单量、成交订单数 | trade | ACTIVE | BIGINT | 单 | dwd_trade_order_di | owner_trade | v1 | 01_trade_order.csv | 是 |
| order_pay_amount_1d | F_TRADE_PAY_AMT_1D | 近1天订单支付金额 | 订单支付额、近一天支付金额 | trade | ACTIVE | DECIMAL(18,2) | 元 | dwd_trade_order_di | owner_trade | v1 | 01_trade_order.csv | 是 |
| order_pay_amount_30d | F_TRADE_PAY_AMT_30D | 近30天订单支付金额 | 月支付金额、近30天GMV | trade | ACTIVE | DECIMAL(18,2) | 元 | dwd_trade_order_di | owner_trade | v1 | 01_trade_order.csv | 是 |
| refund_amount_7d | F_TRADE_REFUND_AMT_7D | 近7天退款金额 | 退款额、售后退款金额 | trade | ACTIVE | DECIMAL(18,2) | 元 | dwd_trade_refund_di | owner_after_sale | v1 | 01_trade_order.csv | 是 |
| user_active_days_7d | F_USER_ACTIVE_DAYS_7D | 用户近7天活跃天数 | 活跃天数、周活跃天数 | user_profile | ACTIVE | INT | 天 | dwd_app_event_di | owner_growth | v1 | 02_user_profile.csv | 是 |
| user_age_level | F_USER_AGE_LEVEL | 用户年龄段 | 年龄分层、年龄段 | user_profile | ACTIVE | STRING |  | dim_user_profile | owner_user_profile | v1 | 02_user_profile.csv | 是 |
| user_gender | F_USER_GENDER | 用户性别 | 性别、gender | user_profile | ACTIVE | STRING |  | dim_user_profile | owner_user_profile | v1 | 02_user_profile.csv | 是 |
| user_pay_amount_30d | F_USER_PAY_AMT_30D | 用户近30天支付金额 | 用户月消费金额、用户支付额 | user_profile | ACTIVE | DECIMAL(18,2) | 元 | dwd_trade_order_di | owner_user_profile | v1 | 02_user_profile.csv | 是 |
| item_ctr_7d | F_ITEM_CTR_7D | 商品近7天点击率 | 商品点击率、CTR | item_profile | ACTIVE | DOUBLE | 比例 | dwd_item_action_di | owner_item | v1 | 03_item_profile.csv | 是 |
| item_like_cnt_7d | F_ITEM_LIKE_CNT_7D | 商品近7天点赞次数 | 点赞数、内容点赞量 | item_profile | ACTIVE | BIGINT | 次 | dwd_item_action_di | owner_item | v1 | 03_item_profile.csv | 是 |
| item_sales_cnt_30d | F_ITEM_SALES_CNT_30D | 商品近30天销量 | 月销量、商品成交件数 | item_profile | ACTIVE | BIGINT | 件 | dwd_trade_order_item_di | owner_item | v1 | 03_item_profile.csv | 是 |
| user_retention_7d | F_USER_RETENTION_7D | 7日留存率（旧登录口径） | 七日留存、旧留存率 | user_profile | DEPRECATED | DOUBLE | 比例 | dws_user_retention_7d | owner_growth | v1-历史对账版 | 10_user_retention_deprecated.csv | 是 |
| anchor_response_time_1d | F_ANCHOR_RESPONSE_TIME_1D | 主播平均响应时长 | 响应时长、回复耗时 | live | ACTIVE | DOUBLE | 秒 | dwd_live_comment_di | owner_live | v1 | 11_live_metrics.csv | 是 |
| live_watch_duration_1d | F_LIVE_WATCH_DURATION_1D | 近1天直播观看时长 | 观看时长、直播停留时长 | live | UNKNOWN | BIGINT | 秒 | dwd_live_watch_di | owner_live | v1 | 11_live_metrics.csv | 是 |
| risk_label_v2 | F_RISK_LABEL_V2 | 风险标签v2（待确认） | 风险等级v2、风控标签 | risk | ACTIVE | STRING |  | dws_user_risk_label_v2 | owner_risk_pending | draft-待确认 | 13_unverified_metric.csv | 是 |
| user_content_click_cnt_1d | F_USER_CONTENT_CLICK_CNT_1D | 用户内容点击次数（近1天） | 内容点击次数、content_click_cnt | user_behavior | ACTIVE | BIGINT | 次 | dwd_user_content_click_di | owner_user_behavior | v1 | 14_user_sequence_features.csv | 是 |
| user_content_click_list | F_USER_CONTENT_CLICK_LIST | 用户内容点击序列 | content_click_list、内容点击列表、点击序列 | user_behavior | ACTIVE | ARRAY<BIGINT> | item_id 序列 | dwd_user_content_click_di | owner_user_behavior | v1 | 14_user_sequence_features.csv | 是 |
| user_item_exposure_list | F_USER_ITEM_EXPOSURE_LIST | 用户商品曝光序列 | exposure_list、item_show_list、曝光序列 | user_behavior | ACTIVE | ARRAY<BIGINT> | item_id 序列 | dwd_item_exposure_di | owner_recommend | v1 | 14_user_sequence_features.csv | 是 |
| user_like_list | F_USER_LIKE_LIST | 用户点赞序列 | like_list、内容点赞列表、点赞序列 | user_behavior | ACTIVE | ARRAY<BIGINT> | item_id 序列 | dwd_user_content_like_di | owner_user_behavior | v1 | 14_user_sequence_features.csv | 是 |
| user_pay_item_list | F_USER_PAY_ITEM_LIST | 用户支付商品序列 | pay_item_list、purchase_list、购买商品序列 | user_behavior | ACTIVE | ARRAY<BIGINT> | item_id 序列 | dwd_trade_order_item_di | owner_trade | v1 | 14_user_sequence_features.csv | 是 |
| user_search_query_list | F_USER_SEARCH_QUERY_LIST | 用户搜索词序列 | search_query_list、query_list、搜索序列 | user_behavior | ACTIVE | ARRAY<STRING> | query 文本序列 | dwd_search_query_di | owner_search | v1 | 14_user_sequence_features.csv | 是 |
| refund_rate_30d | F_REFUND_RATE_30D | 近30天退款率（金额） | 退款金额率、售后退款率 | trade | ACTIVE | DOUBLE | 比例 | dws_trade_after_sale_30d | owner_after_sale | v2-金额口径 | 08_refund_rate_active.csv | 是 |
| refund_rate_30d | F_REFUND_RATE_30D | 近30天退款率（订单数旧口径） | 退款订单率、旧退款率 | trade | DEPRECATED | DOUBLE | 比例 | dws_trade_after_sale_30d | owner_after_sale | v1-订单数口径 | 09_refund_rate_deprecated.csv | 是 |
| Country | - | 国家 | 客户国家、地区 | public_uci_online_retail | ACTIVE | Categorical |  | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| CustomerID | - | 客户编号 | 顾客ID、用户编号 | public_uci_online_retail | ACTIVE | Categorical |  | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| Description | - | 商品描述 | 商品名称、品名 | public_uci_online_retail | ACTIVE | Categorical |  | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| InvoiceDate | - | 开票时间 | 交易时间、订单时间 | public_uci_online_retail | ACTIVE | Date |  | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| InvoiceNo | - | 交易单号 | 发票号、订单号 | public_uci_online_retail | ACTIVE | Categorical |  | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| Quantity | - | 购买数量 | 数量、件数 | public_uci_online_retail | ACTIVE | Integer | 件 | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| StockCode | - | 商品编码 | 库存编码、SKU编码 | public_uci_online_retail | ACTIVE | Categorical |  | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| UnitPrice | - | 商品单价 | 单价、售价 | public_uci_online_retail | ACTIVE | Continuous | 英镑/件 | Online Retail.xlsx | UCI 数据集（转写） | UCI-2015-11-05 | 00_uci_online_retail_fields.csv | 否（无特征ID/参考字典） |
| user_click_cnt_1d | - | 用户近1天点击次数 | 点击次数、用户点击量 | user_behavior | ACTIVE | BIGINT | 次 | dwd_app_event_di | owner_behavior | v1 | 04_click_cnt_resource_event.csv | 否（无特征ID/参考字典） |
| user_click_cnt_1d | - | 用户近1天点击次数 | 点击次数、用户点击量 | user_behavior | ACTIVE | BIGINT | 次 | dws_user_click_1d | owner_behavior | v1 | 05_click_cnt_resource_summary.csv | 否（无特征ID/参考字典） |
| pay_amount | - | 实付金额（交易） | 支付金额、订单实付金额 | trade | ACTIVE | DECIMAL(18,2) | 元 | dwd_trade_order_di | owner_trade | v1 | 06_pay_amount_trade.csv | 否（无特征ID/参考字典） |
| pay_amount | - | 归因支付金额（营销） | 活动支付金额、归因GMV | marketing | ACTIVE | DECIMAL(18,2) | 元 | dwd_marketing_attribution_di | owner_marketing | v1 | 07_pay_amount_marketing.csv | 否（无特征ID/参考字典） |
| User.Feature | - | User 前缀示例 | 业务前缀示例特征 | platform | ACTIVE | STRING |  | dim_user_profile | owner_platform | v1 | 12_prefix_and_noise.csv | 否（无特征ID/参考字典） |
| db.order.dwd_trade_order_di.order_discount_amount_1d | - | 近1天订单优惠金额 | 优惠金额、折扣金额 | trade | ACTIVE | DECIMAL(18,2) | 元 | dwd_trade_order_di | owner_trade | v1 | 12_prefix_and_noise.csv | 否（无特征ID/参考字典） |
