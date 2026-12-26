# 重要股指日线向前延长

[12 月 27 日基线](20261227-audit/global.csv) · [工具](../../scripts/backfill_global_history.py) · [测试](../../app/tests/test_global_history_backfill.py) · [指数身份](../../web/src/pages/GlobalIndexDetail/profiles.ts)

每次一个已登记的 yfinance 股票指数。默认从 2000-01-01 寻找上市后交易日。[S&P/ASX 200 发布方](https://www.spglobal.com/spdji/en/indices/equity/sp-asx-200/)注明 2000-04-03 前为回测，程序硬性排除。只接通现行 13 个海外股票指数。上证、深证、沪深 300 已分别到 1990、1991、2002 年，沿用原 akshare 记录。旧 ^NDX 与当前 ^IXIC 分开，本次将前者独立恢复到同步表。DXY、VIX、汇率、期货及 FRED 收盘序列不接入。工具不纠正旧区间内部缺口或最新报价。

## 单批预演

在仓库根目录运行。先在已装 exchange_calendars 的复核机导出独立日历，再将该文件与脚本带到有数据库连接的后端环境。生产无需加装日历包。选用私有可写目录，快照与日历不提交仓库。

```bash
python -m scripts.backfill_global_history global_sp500 --export-sessions /tmp/sp-days.json
python -m scripts.backfill_global_history global_sp500 --snapshot /tmp/sp.json --sessions /tmp/sp-days.json
```

- 初次预演只读数据库，快照不存在时请求一次历史，沿用 [provider](../../app/data/providers/yfinance_indices_provider.py) 的日线复权和成交量口径。按交易所本地零点取日期，绝不跨时区平移。再次预演复用同一快照。串行执行，遵循来源限制，出现限流或拒绝即停。快照与日历只信任本人生成并核验的文件，哈希仅用于检测复核后的变动。
- 缺日历只能预览。对比从目标日至原表最早 60 期末尾，默认交易日差集必须为空。允许独立复核后在 reviewed_discrepancies 逐日指定 missing 和 exclude，合计不超过 1%，只限重叠期之前。多出日期剔除，缺失不填，明示不完整。合法节假日、临时闭市与特殊周末交易依独立日历判定，不填平、不插零。XNSE 若日历包无支持，或其他市场超出日历有效期，需另备独立核验的同结构日历。不得用行情日期反推日历。先核例外，再按需要对同份快照加 `--start 2010-01-01` 或更晚日期复核，公开实际首日及放弃的区间。
- 代码、市场、源、日线口径与时区锁定。拒绝重复、乱序、非有限或不包住开收的价格。保留双精度，零成交量依旧链路留空。最早 60 期重叠逐日核对，四价任一差超过 0.01 点即拒绝。成交量差异超过 6 期拒绝，其余差异也需人工查明后再写。检查旧首日前后的连续性及异常跳价。预演仅在全部程序检查通过且有新增时给出 plan_sha256。

## 写入与读回

确认来源、首末日、数量、差异和预演散列后，原预演命令追加 `--apply <当批 plan_sha256>`。避免与日常刷新重叠。PostgreSQL 在短事务中对该日线表申请 SHARE ROW EXCLUSIVE NOWAIT，遇并发写立即退出，普通读可继续。持锁期会阻塞新的写入。重新读取全量旧行并核对散列，仅对旧首日前数据执行 INSERT，冲突、原有记录变化、批次指纹或详情统计不符都会回滚。仅提交成功才输出 committed。再次执行已有前缀无新增。

保存提交输出及快照。第二个连接读取同代码总量、最早日、最新两期与旧区间，访问 `/api/v1/macro/indicators/global_sp500/detail?limit=10000` 和 `/global/global_sp500?range=ALL`，核对日期、曲线、最新报价。回退前按 code、source、first 至 last、fetched_at 精确筛选，导出并逐行校验。用工具的 read_history 按日期升序取行，去掉 fetched_at 后以 digest 复算 batch_sha256，条数等于 count。任何差异停止自动处理。脚本不含删除操作，回退需单独授权。

## 本地证据

本地 37 项回归通过，包括旧版全球指数测试。用原纳指快照及其当时 154 条旧记录离线重放，最早 60 个重叠日四价最大差 0，成交量差异 0，独立 XNAS 日历差集为空，识别应补 2010-01-04 至 2026-05-15 共 4,117 条，符合既有验收。仅重放内存数据，未再次写库。后续生产执行结果见[批次台账](20261227-audit/history.md)。
