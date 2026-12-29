# 简历项目 Bullet 草稿（全部基于真实运行实测数字，零夸大）

> 建议根据投递岗位选 3–4 条放入简历，所有指标数字均可在仓库实际复现（对应验证脚本：`run_stage1.py` / `run_stage2.py` / `run_stage3.py` / `verify_idempotency.py` / `eval_nl2sql.py`）。

---

## 一、中文版（面向国内数据开发 / 数仓实习简历）

**电商离线数仓 + 搜索漏斗主题域 + 语义层 NL2SQL**（个人项目 | `dbt Core · DuckDB · Python · sqlglot · GitHub Actions`）

- **离线数仓分层与 SCD2 维度建模**：基于 Olist 巴西电商 9 张原始表（**155 万行**），采用国内数仓分层规范（`ODS → DWD/DIM → DWS → ADS`）映射 dbt `staging/intermediate/marts` 落地 **35 个模型**与 **1 个 SCD2 拉链快照**；ODS 全字符原样保真防止 **2.5 万+** 前导零邮编截断，通过 5 个历史半年批次 `dbt snapshot`（`check + updated_at`）捕捉 **142 位真实复购客户改址**并支持历史时点关联（Point-in-Time Join）。
- **增量幂等重跑与财务级数据质量门禁**：基于 `delete+insert` 封装统一日期分区增量宏，覆盖全部 **8 张增量表**，编写自动化校验脚本证实连续重跑、分段冷启动追平与任意历史窗口回溯 **0 重复主键、校验和一致**；建设 **252 项 dbt 数据质量测试**，通过 `dws_order_payment_reconciliation` 逐笔勾稽全量 **99,441 笔订单**（双端一致率 **99.69%**，775 笔无商品项订单解释 98.35% 净差异），实现 DWD→DWS→ADS 有效 GMV（**15,735,527.03 BRL**）**0.00 BRL 跨层守恒**；DWS/ADS 预汇总使核心分析查询耗时加速 **19.9x–141.9x**。
- **合成搜索漏斗主题域与跨域归因（明确标注合成数据）**：编写确定性脚本（`seed=42`）合成 **256 万行**通用搜索埋点（`session → query → impression → click`）并引用真实 Olist 客户/商品/英文品类，实现 **24h 商品级 Last-Click 归因**与跨午夜双时间基准对齐（消除渗透率失真并补齐归因窗口 `-1 day` 增量回刷），产出搜索点击率（55.82%）、零结果率（5.60%）、搜索贡献 GMV（56.52%）及「品类搜索需求 vs 实际销售差距」榜单。
- **语义层治理与安全只读 NL2SQL**：用 YAML 结构化沉淀 **13 张白名单表与 12 项核心指标口径**，基于 `sqlglot` AST 实现静态安全护栏（拦截非 SELECT/多语句注入/越权访问 ODS/文件读取函数、强制 `LIMIT 200`）与 DuckDB 只读超时执行；在 **25 题评测集**上实测全量准确率 **88.0%（22/25）**、语义层覆盖内 **100%（22/22）**、恶意注入拦截率 **100%**、中位查询耗时 **0.97 ms**，并留存 3 例跨表多跳失败案例根因分析与 GitHub Actions 全链路 CI。

---

## 二、English Version（面向荷兰 Analytics Engineer / Data Engineering 岗位）

**E-Commerce Analytics Warehouse, Synthetic Search Funnel & Semantic-Layer NL2SQL** (`dbt Core · DuckDB · Python · sqlglot · GitHub Actions`)

- **Dimensional Warehouse & SCD Type 2 Modeling**: Architected a 4-layer warehouse (`ODS → DWD/DIM → DWS → ADS`, organized via dbt `staging/intermediate/marts`) on the real Olist Brazilian e-commerce dataset (**1.55M raw rows**, 9 tables), delivering **35 dbt models** and a `dim_customers` **SCD Type 2 snapshot** (`check + updated_at`) capturing **142 real repeat-customer address transitions** with point-in-time attribution to `dwd_order_items` and `ads_regional_sales`.
- **Idempotent Incremental Pipelines & Automated Data Quality**: Engineered a reusable date-partitioned `delete+insert` incremental macro across **8 incremental tables** with automated proof of zero duplicates and bit-exact checksums across repeat runs, sliced catch-up, and historical backfills; enforced **252 dbt data tests** including order-vs-payment financial reconciliation across **99,441 orders** (**99.69%** match rate) and 0.00 BRL cross-layer GMV conservation, achieving **19.9x–141.9x** median query speedups on pre-aggregated marts.
- **Cross-Domain Synthetic Search Attribution**: Built a deterministic (`seed=42`) **2.56M-row** synthetic search telemetry generator (`session → query → impression → click`, explicitly flagged synthetic) joined to real Olist conformed dimensions (`dim_date`, `dim_customers`, `dim_products`) to model **24h product-level Last-Click attribution**, position CTR decay, and a Category Demand-vs-Sales Gap mart, including a `-1 day` incremental attribution lookback fix.
- **Semantic Layer & AST-Guarded NL2SQL**: Authored a Pydantic-validated YAML semantic catalog (**13 whitelisted tables, 12 metrics**) powering a dual-backend NL2SQL engine protected by a `sqlglot` AST guardrail (read-only enforcement, schema whitelist, blocked file functions, forced `LIMIT 200`, 5s timeout); benchmarked on a **25-question evaluation suite** (**88.0%** overall / **100%** in-scope / **100%** injection block rate, **0** hallucinations, **0.97 ms** median execution) with documented multi-hop failure analysis and end-to-end GitHub Actions CI.
