# 研究库索引实物核对

北京时间 2026-12-27 08:31–08:33，生产只读。Alembic 当前版本与本地 head 均为 `762ecba09c11`。按本地迁移祖先遍历，[索引迁移](../../alembic/versions/e8f0a2c4d6e8_add_perf_indexes.py)在其中。版本号无法证明现有表和索引符合该迁移。尚未确认何时产生差异。

先核对当前 schema 的 pg_index 与现有键列，再用[目录核对 SQL](../../scripts/audit_research_indexes.sql)复查。全部 9 个期望前缀均未找到可用的全表 B-tree 索引。以下行数取 pg_class.reltuples 的估计值，表大小不含索引。没有执行全表计数。

|表|估计行数|缺失的前缀|建议|
|---|---:|---|---|
|signal|3,279,140|created_at 和 (etf_code, trade_date)|优先。767 MiB 主表。分别验证最新页、按标的历史和分页。近期查询按创建时间、ID 倒序，同秒记录须稳定。|
|etf_score|3,157,704|(template_id, trade_date, rank_overall)|392 MiB 主表。按真实榜单与排序语句评估，不能凭单列索引推定覆盖。|
|sentiment_data|106,251|(instrument_code, ingested_at) 和 published_at|48 MiB 主表。先查现有查询是否仍使用该表。|
|notification_log|387|(config_id, created_at)|暂不变更。|
|ai_chat_session、ai_chat_message|19、45|user_id 和 (session_id, created_at)|暂不变更。|
|research_note|9|(instrument_code, created_at)|暂不变更。|

### 已执行和后续操作边界

- 仅对候选 SQL 使用 EXPLAIN。旧设计若用全量反连接，会同时处理整批行情与信号数据，故改用已授权范围内的分页、主键批查和游标。没有执行生产大范围 EXPLAIN ANALYZE，不能把执行计划估算当作响应时间。
- 审计 SQL 仅查元数据。隔离 PostgreSQL 临时 schema 验证了同名键、异名同前缀、缺失、同名部分索引四种结果并整体回滚。比较键前缀只用于筛查，仍须人工核对 ASC/DESC、NULL 顺序、操作符、谓词与真实查询计划。
- 不重放已记账的迁移。下一步先在副本验证高优先级查询与并发建索引的磁盘、WAL、CPU 占用，再结合业务低峰定变更窗口。先检查长事务、锁、剩余容量与备份，逐项建设，确认有效性、应用查询耗时及写入影响。回滚只针对本次新增、已记录归属及依赖的索引。此次未做任何生产 DDL。
