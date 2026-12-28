# 选股专题 · 样刊 001

2026-12-28 晚，研究提案。以下是两份只读查询样刊，未自动刊发，未触发模型、通知或交易。每期上限 50，样刊各取 10。候选范围是平台当时的活跃股票目录，不代表完整市场。

## 哪些股票上涨时，日常波动仍相对低？

趋势研究者先观察方向是否持续，重视回撤的研究者还会问，价格是否依靠少数大幅跳涨支撑。用同一市场同一观察日的数据，先排除无交易量、无正收盘价、当日合成行情、缺少任一收益指标或波动率非正的股票。在余下标的中按 60 日年化波动率计算升序百分位，要求小于 50%，且平台近一月、三月收益均为正。按三月收益降序，同值以一月收益降序和代码升序打破平局。下表均为百分数，波动为年化估计。百分位包含并列，不是绝对低风险阈值。60 日滚动算法允许短样本，参见[指标实现](../../app/data/indicators/risk.py)，未逐只核对复权及停牌，正式刊发前需完整 64 个真实观测及公司行动核查。

|A 股 · 12 月 28 日|近一月|近三月|波动|美股 · 12 月 24 日|近一月|近三月|波动|
|---|---:|---:|---:|---|---:|---:|---:|
|苏泊尔 002032.SZ|16.27|43.59|28.28|CASY.US|14.08|30.96|25.81|
|大参林 603233.SH|15.79|38.52|42.56|DPZ.US|6.78|29.60|25.20|
|羚锐制药 600285.SH|8.21|37.09|37.08|ROL.US|1.58|28.77|30.85|
|惠而浦 600983.SH|15.57|34.65|47.91|DIS.US|12.11|28.37|23.75|
|山西汾酒 600809.SH|17.35|34.08|38.10|MCK.US|1.46|26.10|27.04|
|福斯达 603173.SH|25.89|33.17|49.26|MRSH.US|0.53|25.23|23.28|
|西麦食品 002956.SZ|5.15|32.34|48.28|TSN.US|1.25|25.06|27.46|
|安图生物 603658.SH|6.00|32.15|30.95|MSI.US|7.55|24.47|18.45|
|隆鑫通用 603766.SH|13.72|31.68|30.65|TKO.US|20.28|24.30|31.71|
|老百姓 603883.SH|10.17|31.61|37.00|AJG.US|0.19|24.05|30.58|

- A 股目录 5,605，当日有指标 5,575，进入比较 5,538，符合 339。西麦食品通过相对标准，年化波动仍为 48.28%。应继续检查高波动行情中的相对排名是否误导。
- 美股目录 515，当日有指标 507，进入比较 504，符合 99。AJG 近一月仅涨 0.19%，稍改阈值就可能落选。两地数据截止日不同，不合榜。
- 复核问题包括剔除最大涨幅日后是否仍上涨、行业集中度、财报公布时点、停复牌、除权及基准差异。样本未验证收益预测力。

## 候选栏目与出刊节奏

|投资者视角|问题|频率与上线条件|
|---|---|---|
|趋势与低波动|上涨同时能否控制波动|先周刊，按各市场已完成的交易周，校验交易日、量价与复权|
|经营质量|利润增长是否有现金流支撑|财报季，合并同期间、同比、经营现金净额，区分金融及非金融。先有原件的同业试点|
|估值与逆向|价格下跌时，经营假设是否仍成立|月刊，补历史股本、拆股和可得估值后再做。暂不以缺失美股市值筛选|
|事件驱动|公告里的变化是否被多家独立来源证实|事件触发，优先公告版本和原句，去除同稿转载。判断与事实分栏|
|产业与海外需求|哪些公司披露了某一产品、地区或渠道的实质收入|月度，引用业务构成与报告页码，不用新闻词频推断收入|

参考 [MSCI 动量](https://www.msci.com/indexes/group/momentum-indexes)、[标普低波动方法](https://www.spglobal.com/spdji/tc/documents/methodologies/methodology-sp-low-volatility-indices.pdf)、[MSCI 质量](https://www.msci.com/indexes/factor-indexes/quality-and-high-dividend-yield-indexes)。样刊使用自定义短窗口，不复制指数规则。

每期记录市场、截至时间、规则版本、可投资范围、排除原因、入选事实与反证、证据路径。按市场与期次唯一入库，历史版本只追加更正，保留退市样本。首页给出一个问题与两个市场独立入口。刊后按当时实际可得信息跟踪 5/20/60 个交易日相对基准表现、回撤和落选反例，披露费用假设与样本数，空刊说明原因。暂不自动建池、发信或模拟下单。

## 可复核查询

使用只读历史快照，当前目录若变动，重查可能变化。

```sql
with s as (
select e.market, i.trade_date,e.code, coalesce(nullif(e.name_zh,''),e.name) as company, i.return_1m as m, i.return_3m as q, i.volatility_60d as v
from etf_info e join etf_indicator i on e.code=i.etf_code join instrument_daily_bar b on b.etf_code=i.etf_code
    and b.trade_date=i.trade_date
where e.instrument_type='STOCK'
    and e.status='active'
and ((e.market='A股'
    and i.trade_date='2026-12-28') or (e.market='US'
    and i.trade_date='2026-12-24'))
    and i.volatility_60d>0
    and i.return_1m is not null
    and i.return_3m is not null
    and b.close>0
    and not b.is_synthetic
    and b.volume>0
),r as (select *,percent_rank() over(partition by market order by v) as vr, count(*) over(partition by market) n from s),f as (select *,row_number() over(partition by market order by q desc,m desc,code) k,count(*) over(partition by market) eligible from r where vr<0.5
    and m>0
    and q>0)
select market,trade_date,code,company,round(m*100,2),round(q*100,2),round(v*100,2),n,eligible from f where k<=10 order by market,k
```
