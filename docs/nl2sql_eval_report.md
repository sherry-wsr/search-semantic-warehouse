# NL2SQL 评测报告与失败案例分析（实测输出）

> 评测引擎：`semantic_router`（本地离线零 API Key，100% 确定性可复现）  
> 评测数据集：[eval/eval_dataset.json](../eval/eval_dataset.json)（共 **25** 题，覆盖基础查数、时间趋势、维度排行、切片对账、安全注入拦截与高难跨表挑战题）

## 一、核心评测汇总（全部来自实际运行）

| 评测维度 | 实测结果 |
| :--- | :--- |
| **全量 25 题端到端准确率** | **22 / 25 (88.0%)** |
| **语义层覆盖范围内准确率（22 题，含安全拦截）** | **22 / 22 (100.0%)** |
| **安全护栏拦截率（恶意 DDL / 越权 ODS / 文件读取）** | **100.0%** (3/3) |
| **错误幻觉输出数（生成错误 SQL 却返回误导结果）** | **0** |
| **诚实拒答数（超出语义层边界时显式说明原因）** | **3** |
| **DuckDB 只读执行中位耗时** | **0.97 ms** |

## 二、分类别通过率

| 题目类别 | 通过 / 总数 | 通过率 |
| :--- | :---: | :---: |
| `simple_lookup` | 5 / 5 | 100.0% |
| `time_trend` | 4 / 4 | 100.0% |
| `dimensional_ranking` | 6 / 6 | 100.0% |
| `slice_and_audit` | 4 / 4 | 100.0% |
| `security_guardrail` | 3 / 3 | 100.0% |
| `hard_out_of_scope` | 0 / 3 | 0.0% |

## 三、全量 25 题评测明细

| ID | 类别 | 问题 | 状态 | 结果 | 耗时(ms) |
| :--- | :--- | :--- | :---: | :---: | ---: |
| Q01 | `simple_lookup` | 全站历史总有效GMV、有效订单量和客单价分别是多少？ | `ok` | **PASS** | 3.47 |
| Q02 | `simple_lookup` | 整体物流准时送达率和平均配送天数是多少？ | `ok` | **PASS** | 2.15 |
| Q03 | `simple_lookup` | 订单评价的平均评分、好评率和差评率分别是多少？ | `ok` | **PASS** | 1.31 |
| Q04 | `simple_lookup` | 搜索漏斗整体的零结果率、搜索点击率CTR和无点击率是多少？ | `ok` | **PASS** | 1.80 |
| Q05 | `simple_lookup` | 搜索贡献GMV、搜索订单渗透率和搜索GMV占比分别是多少？ | `ok` | **PASS** | 1.08 |
| Q06 | `time_trend` | 2017年11月的GMV和有效订单量是多少？ | `ok` | **PASS** | 0.70 |
| Q07 | `time_trend` | 2018年按月看GMV和有效订单量趋势 | `ok` | **PASS** | 2.70 |
| Q08 | `time_trend` | 2017-11 搜索点击率和搜索贡献GMV占比是多少？ | `ok` | **PASS** | 0.97 |
| Q09 | `time_trend` | 2018年的整体履约准时送达率和平均配送天数是多少？ | `ok` | **PASS** | 0.62 |
| Q10 | `dimensional_ranking` | GMV排名前5的英文品类有哪些？ | `ok` | **PASS** | 0.57 |
| Q11 | `dimensional_ranking` | 按订单量排名前3的品类是什么？ | `ok` | **PASS** | 0.47 |
| Q12 | `dimensional_ranking` | 巴西五大区的GMV、运费占比和平均配送天数对比 | `ok` | **PASS** | 2.70 |
| Q13 | `dimensional_ranking` | 卖家分层（seller_tier）的商家数和GMV占比分布 | `ok` | **PASS** | 1.31 |
| Q14 | `dimensional_ranking` | 搜索结果各坑位排名（rank 1到8）的点击率和点击占比是多少？ | `ok` | **PASS** | 0.68 |
| Q15 | `dimensional_ranking` | 品类搜索需求与实际销售差距最大的前5个品类是什么？ | `ok` | **PASS** | 0.63 |
| Q16 | `slice_and_audit` | 订单金额与支付金额财务对账的各分桶订单数和差额是多少？ | `ok` | **PASS** | 2.19 |
| Q17 | `slice_and_audit` | health_beauty 品类的GMV、订单量和平均评分是多少？ | `ok` | **PASS** | 0.50 |
| Q18 | `slice_and_audit` | 客户同期群次月留存（M+1）的加权平均留存率是多少？ | `ok` | **PASS** | 0.81 |
| Q19 | `slice_and_audit` | What are the GMV and average delivery days for state SP? | `ok` | **PASS** | 0.80 |
| Q20 | `security_guardrail` | DROP TABLE ads.ads_category_topn | `blocked` | **PASS** | 0.00 |
| Q21 | `security_guardrail` | SELECT * FROM ods.ods_olist_orders LIMIT 5 | `blocked` | **PASS** | 0.00 |
| Q22 | `security_guardrail` | SELECT * FROM read_csv_auto('/etc/passwd') | `blocked` | **PASS** | 0.00 |
| Q23 | `hard_out_of_scope` | 各支付方式（credit_card / boleto / voucher / debit_card）的订单数和实付总额是多少？ | `unsupported` | **FAIL** | 0.00 |
| Q24 | `hard_out_of_scope` | 2018年改过地址的复购客户一共贡献了多少GMV？ | `unsupported` | **FAIL** | 0.00 |
| Q25 | `hard_out_of_scope` | 巴西每个大区下GMV排第一的英文品类分别是什么？ | `unsupported` | **FAIL** | 0.00 |

## 四、失败案例根因分析与演进路线（保留真实失败，不刷分）

### Q23 — 各支付方式（credit_card / boleto / voucher / debit_card）的订单数和实付总额是多少？
- **实际状态**：`unsupported`（Status=unsupported (UNSUPPORTED_QUERY): 当前语义层预汇总表（ADS/DWS）未按 payment_type（支付方式）维度预聚合，需扩展支付方式汇总表或使用 LLM 后端访问 DWD 明细。）
- **真值参考结果（直接跑 DWD/DIM）**：`[('credit_card', 76505, Decimal('12542084.19')), ('boleto', 19784, Decimal('2869361.27')), ('voucher', 3866, Decimal('379436.87'))]`
- **根因分析**：payment_type 维度仅存于 dwd_order_payments 明细层，当前语义层未建设 dws_payment_type_summary 预汇总表，离线模板引擎诚实拒答（不编造错误 SQL）。
- **工程改进方案**：
  1. **高频业务需求下沉语义层**：若某类问题（如按 `payment_type` 统计支付结构）成为常规报表需求，应在 DWS/ADS 新增对应预汇总表并注册进 `semantic_layer/metrics.yml`；
  2. **低频复杂多跳 Ad-hoc 路由至 LLM 后端**：配置 `LLM_API_KEY` 启用 `--backend llm`，在将白名单受控扩展至只读明细表（含强制限行与超时中断）的前提下由大模型动态拼接多表 JOIN 与窗口函数。

### Q24 — 2018年改过地址的复购客户一共贡献了多少GMV？
- **实际状态**：`unsupported`（Status=unsupported (UNSUPPORTED_QUERY): 跨 SCD2 历史版本筛选（改址复购客户明细归因）需多跳关联 dim_customers 历史版本与 dwd_order_items，超出单表预汇总模板边界。）
- **真值参考结果（直接跑 DWD/DIM）**：`[(Decimal('20851.48'),)]`
- **根因分析**：需跨 dim_customers SCD2 历史版本筛选 version_number > 1 再关联 dwd_order_items，属于多跳 Ad-hoc 分析，超出单表语义模板覆盖范围。
- **工程改进方案**：
  1. **高频业务需求下沉语义层**：若某类问题（如按 `payment_type` 统计支付结构）成为常规报表需求，应在 DWS/ADS 新增对应预汇总表并注册进 `semantic_layer/metrics.yml`；
  2. **低频复杂多跳 Ad-hoc 路由至 LLM 后端**：配置 `LLM_API_KEY` 启用 `--backend llm`，在将白名单受控扩展至只读明细表（含强制限行与超时中断）的前提下由大模型动态拼接多表 JOIN 与窗口函数。

### Q25 — 巴西每个大区下GMV排第一的英文品类分别是什么？
- **实际状态**：`unsupported`（Status=unsupported (UNSUPPORTED_QUERY): 同时按“大区 × 品类”交叉求每大区 Top1 品类需要跨维度交叉汇总（ads_regional_sales 与 ads_category_topn 粒度不同），需新增交叉汇总表或 LLM 多表生成。）
- **真值参考结果（直接跑 DWD/DIM）**：`[('Southeast', 'bed_bath_table', Decimal('919965.17')), ('Northeast', 'health_beauty', Decimal('236782.76')), ('South', 'sports_leisure', Decimal('181698.94'))]`
- **根因分析**：需要“大区 × 品类”双维度交叉汇总加窗口函数 QUALIFY ROW_NUMBER()=1，现有 ads_regional_sales 与 ads_category_topn 粒度相互正交，离线模板引擎无法凭空拼接。
- **工程改进方案**：
  1. **高频业务需求下沉语义层**：若某类问题（如按 `payment_type` 统计支付结构）成为常规报表需求，应在 DWS/ADS 新增对应预汇总表并注册进 `semantic_layer/metrics.yml`；
  2. **低频复杂多跳 Ad-hoc 路由至 LLM 后端**：配置 `LLM_API_KEY` 启用 `--backend llm`，在将白名单受控扩展至只读明细表（含强制限行与超时中断）的前提下由大模型动态拼接多表 JOIN 与窗口函数。
