# 全球行情及宏观数据的时效审计

北京时间 2026-12-28 22:52，生产版本 `de98c78`。在生产容器内用 PostgreSQL 只读事务调用列表、近 30 期及部分曲线的查询逻辑，交叉核对日线表、任务记录和实际加载的 AkShare 源码。没有触发刷新、补采、模型请求或写入。未用真实成员账号逐页截图。[逐条结果和核验链接](20261228-global-freshness.csv)包含 78 个显示位置、63 个不同代码。来源切换可能改变统计口径，同代码并不保证同一经济序列。

## [全球宏观看板](https://www.alloyresearch.net/macro?region=global)

实际列表为 7 项。纳指与道指至 12/24，符合[美股交易日历](https://www.nyse.com/trade/hours-calendars)。[FRED 标普](https://fred.stlouisfed.org/series/SP500)至 12/23，[指数公司](https://www.spglobal.com/spdji/en/indices/equity/sp-500/)和站内全球行情已有 12/24。两个入口相差一个交易日。

[美联储 H.10](https://www.federalreserve.gov/releases/H10/) 在美东周一 16:15 发布上一工作周数据。北京时间周一晚，广义美元指数及美元日元到 12/18 仍合理。[布伦特](https://fred.stlouisfed.org/series/DCOILBRENTEU)和 [WTI](https://fred.stlouisfed.org/series/DCOILWTICO) 现货均到 12/22，下次计划于美方 12/30 发布。

**点进图表可能换了指标。** 列表固定查询 FRED，走势图按最新日期选源。实测广义美元指数切换为 Yahoo DXY，布伦特和 WTI 现货切换为期货。表格值与图中价格、涨跌不能直接连接。建议拆分经济含义不同的代码，并把来源及口径固定传递给曲线。头条配置中另有沪、深、港、日四项，当前 FRED 注册表不返回它们，前端自动过滤。

## 中国宏观数据有 12 项明确过期

|项目|站内最新日期|可验证进度|
|---|---|---|
|GDP 年率|2025-07-15|[2026 年第三季度已发布](https://www.stats.gov.cn/sj/zxfb/202610/t20261020_1965658.html)|
|CPI 月率|2025-08-09|[2026 年 11 月已发布](https://www.stats.gov.cn/sj/zxfb/202612/t20261209_1966050.html)。代码 cpi_yoy 所取字段为月环比|
|M2 同比|2025-08-13|[2026 年 11 月金融统计报告](https://jrb.qingdao.gov.cn/jrdt/202612/t20261216_10801335.shtml)已发布|
|制造业 PMI|2025-08-31|[2026 年 11 月已发布](https://www.stats.gov.cn/sj/sjjd/202611/t20261130_1965954.html)|
|SHIBOR 全部 8 个期限|2026-11-13|[中国货币网定价规则](https://www.chinamoney.com.cn/chinese/bkshibor/)按交易日发布，[新华财经 12/28 日报](https://www.cnfin.com/yw-lb/detail/20261228/4514853_1.html)可核对当日行情|

AkShare 1.18.64 中前四项共用金十经济日历加载函数，SHIBOR 也来自金十独立数据文件。PPI 已有 11 月，走东方财富。大小机构两项准备金率停在 2025-05-15，属政策事件，尚未确认同口径新生效日，未判异常。部分原始日期为披露日期，不能直接解释成经济所属月份。未重新请求上游，仍需区分源文件未推进、访问异常及字段解析问题。

## 其他入口与日历

- 全球行情 29 项。上证、深成指、沪深 300 的列表及日线均截至 12/25，[12/28 A 股已收盘](https://www.cnstock.com/commonDetail/848368)，待补一交易日。两条路径都用 AkShare 的 stock_zh_index_daily。10 项当日快照在 17 点可能仍处交易中，另 15 项日期符合周期。余 1 项为 VIX。
- [VIX](https://fred.stlouisfed.org/series/VIXCLS) 和 [欧央行存款便利利率](https://fred.stlouisfed.org/series/ECBDFR) 分别于北京时间 22:37、21:17 更新到 12/24 和 12/28，站内均到 12/23，等待次日 03:00 同步。美国 [2 年](https://fred.stlouisfed.org/series/DGS2)、[10 年](https://fred.stlouisfed.org/series/DGS10)、[30 年](https://fred.stlouisfed.org/series/DGS30)与 [DFF](https://fred.stlouisfed.org/series/DFF) 官方当时均至 12/22。FRED 与市场收益率报价按各自来源判断。
- 上述宏观四区 49 行中，32 行符合周期、12 行明确滞后、2 行待定时同步、1 行跨源日期差、2 行政策事件待核。不将月初、季初的期别标签视作发布日。慢频项目主要核对当前应到报告期，未逐项核验修订版或数值正确性。

## 优先动作

1. 先给冻结的中国指标加明确过期标记，排除其作为当期输入，优先比对统计局、人民银行及中国货币网，按同口径验证后再接替。将 CPI 环比和同比独立存储，保留历史来源。
2. 当日 FRED 03:00、中国 09:30、全球指数 17:00 均报 success，记录数分别为 2,263、20,605、2,892。旧数据更新同样会改写 fetched_at。应记录每条序列最新观测期、实际推进、预计下一披露时间及可接受同步间隔。日刷成功不得覆盖长期停滞告警。
3. 修正 [freshness_hint](../../app/services/macro_service.py) 对几乎所有超过一天的 FRED 序列统一使用 H.10 解释的问题。补充中国指标时效提示，按当地发布日历和休市日判断。调整 SHIBOR 同日定盘后的复核及 A 股盘后复查，月底、季末再做慢频校验。对图表明确区分盘中快照和最终收盘。
