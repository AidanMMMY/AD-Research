# 公司百科与全球资讯联动 · 任务 15

## 首批回执

北京时间 2026-12-31 22:23:29 生产只读快照。实际调用[公司百科的资讯选择逻辑](../../app/services/atlas_signals.py)，11 家沪深和美股样本，44 条不同资讯。中文 30、英文 12、西语 1、法语 1，以来源语言字段统计。42 条原文栏非空、非抓取失败且不等于标题，另 2 条仅来源文本，纯标题 0。**13 条有公司和业务词同句线索，31 条未命中此口径。已验证独立交叉印证 0 组**。单句共现不能证明收入、订单、产品归属或因果关系。

|标的百科|测试主题|依据|页面线索|有原文栏|正文或来源文本同句|语言|
|---|---|---|---:|---:|---:|---|
|[NVDA.US](https://www.alloyresearch.net/instruments/NVDA.US?tab=atlas)|图形处理器|CIK 0001045810|6|6|3|en、zh|
|[MSFT.US](https://www.alloyresearch.net/instruments/MSFT.US?tab=atlas)|Azure|CIK 0000789019|6|6|1|en、es、zh|
|[TSLA.US](https://www.alloyresearch.net/instruments/TSLA.US?tab=atlas)|汽车工业|CIK 0001318605|6|6|3|en、zh、fr|
|[AAPL.US](https://www.alloyresearch.net/instruments/AAPL.US?tab=atlas)|AirPods|CIK 0000320193|6|5|0|zh、en|
|[600276.SH](https://www.alloyresearch.net/instruments/600276.SH?tab=atlas)|肿瘤|1225032585 · 第58页|2|1|0|zh|
|[688981.SH](https://www.alloyresearch.net/instruments/688981.SH?tab=atlas)|晶圆|1225037057 · 第26页|2|2|0|zh|
|[002594.SZ](https://www.alloyresearch.net/instruments/002594.SZ?tab=atlas)|汽车|1225045351 · 第29页|6|6|5|zh|
|[300750.SZ](https://www.alloyresearch.net/instruments/300750.SZ?tab=atlas)|动力电池|1225002214 · 第24页|6|6|1|zh|
|[000333.SZ](https://www.alloyresearch.net/instruments/000333.SZ?tab=atlas)|智能家居|1225065145 · 第49页|4|4|0|zh|
|[000977.SZ](https://www.alloyresearch.net/instruments/000977.SZ?tab=atlas)|服务器|1225096638 · 第12页|0|0|0|—|
|[600690.SH](https://www.alloyresearch.net/instruments/600690.SH?tab=atlas)|电冰箱|1225038336 · 第42页|0|0|0|—|

沪深主题仅取[2025 年报已核页码样本](../../app/services/atlas_verified.json)，本轮没有重复打开 PDF。美股取[描述快照](../../app/services/atlas_us.json)的产品或行业与本地 CIK 名录一致且各自唯一的主体，不代表已核 SEC 分部收入。每家公司仅测一个已有主题。空结果表示当前选择窗口未见线索，不能断言没有新闻。

## 有效性与反例

- [比亚迪的界面线索](https://www.alloyresearch.net/news/9665691)与[财联社线索](https://www.alloyresearch.net/news/9664941)发布相隔 81 秒，共有至少 80 个连续非空白字符。两者均命中汽车主题，须先查共同公告或引用，无法据此判断转载方向。每家公司按发布时间倒序，先查同题、去跟踪参数后的同链接及可用正文指纹，再以步长 20 抽取连续 80 字片段查重叠，之后标来源或主机名重复。全样本 1 条共享片段、9 条同渠道再现、34 条其余渠道观察，三者互斥。共享片段也可能是固定文案，跨语言转载可能漏判。不同网站的报道不直接算独立证据。
- [西语材料](https://www.alloyresearch.net/news/9685751)原题提及 Microsoft，[法语材料](https://www.alloyresearch.net/news/9685266)原题提及 Tesla。均有原文栏，当前未检出 Azure、汽车各自与对应主体同句。保留在一般动态，不把其它业务叙事强挂上去。
- [样本 9682936](https://www.alloyresearch.net/news/9682936) 与 [9597570](https://www.alloyresearch.net/news/9597570) 仅有来源文本。原文栏有值也不能据此保证完整。不得用译文、模型摘要或标题补写事实。
- 下一步先从命中项回看同一事件的原始公告与独立采写，分别列已核、同源、暂未确认。当前只提供审查线索，无自动关联、入库、推荐排序或用户界面变化。

## 复验边界

在已有授权应用容器项目根目录运行 `python -B -m scripts.audit_atlas_network`。以只读、可重复读事务复用入口最近 10 万个文章 ID、每股最多 96 条已有证券关联、通过验证后最多 6 条的逻辑。逐条检查标题和原文栏前 2,000 字，原文不可用时用来源正文前 800 字。该窗口会滚动，样本不代表全库或固定时长。输出文章 ID、时间、来源、主体依据和分层，不输出文章内容。未触发抓取、模型或写入，未验收浏览器登录与显示。

[脚本](../../scripts/audit_atlas_network.py)与[16 个离线正负例](../../app/tests/test_audit_atlas_network.py)通过 Ruff 和 pytest。覆盖纯标题、失败原文、跨句、集团和子公司、同名歧义、CIK 冲突、同渠道及跨站重复。回退仅撤回审计工具，无生产状态需要撤销。
