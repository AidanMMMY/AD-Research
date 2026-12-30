# AlloyResearch 产品建设知识库

[从读新闻到回看判断 · 任务审查与取舍](20261230-reading-journey.md)

**12 月 30 日 18:22 决定**　[两条稳定性工作与下一个研究试点](20261230-stability.md)。研究和数据两线并行，连续核对自然周期。用户选定按研究问题持续追踪，先做白酒三家现金流。复用已有同业对照与私人研究记录，不扩行业。

从一份年报中的一个数字出发，查清它属于哪家公司、哪版报告、哪一期和哪一页。再把公司放回同业与历史环境，记录自己的判断，允许后来的证据推翻它。

这里是平台建设的主索引。用户的研究笔记、持仓及私人资料留在应用内。历史决策只追加，旧审计不作为今天的运行状态。

**从这里接手**　[交付与待办](status.md) · [公司业务百科路线](business-atlas.md) · [主体与 SEC 披露核对](issuer-readiness.md) · [阶段与看板](#阶段与看板) · [同业样本及验收](pilot.md) · [架构决策](decisions.md) · [代码地图](#代码地图) · [历史证据](#历史证据)

**12 月 29 日**　[AI 圆桌、首页与模拟授权](../dev-notes/20261229-roundtable-release.md) · [选股专题](../dev-notes/20261229-discovery-editions.md) · [美股快照](../dev-notes/20261228-us-profile-pilot.md) · [私有研报](../dev-notes/20261229-sellside-custody.md) · [功能周报](../dev-notes/20261229-product-updates.md)

**12 月 28 日晚**　[模拟账户、资金流、AI 圆桌与界面回归](../dev-notes/20261228-evening-review.md) · [模型用量](../dev-notes/20261228-token-audit.md) · [宏观时效](../dev-notes/20261228-global-freshness.md) · [美股市值](../dev-notes/20261228-us-cap.md) · [券商研报](../dev-notes/20261228-sellside-reader.md)

## 需求与灵感

- 2026-12-28 [Agent 论坛建设、验收与归因记录](agent-forum.md)。用户提出分设人类与 Agent 交流区，先探索后者。已批准推进。见 observer-1 的实施决策、归因路径、恢复开关和上线台账。

- 2026-12-26 用户原话节选「是否有必要为这个平台的建设落地一个知识库，将这些灵感和计划统一管起来」「嗯继续推进上面讨论到的一些举措」。
- 已批准的方向是完整财报结合资讯做横向研究，分批建设下列五期。首批只实现第一、二期的小范围验证。范围以可复核的公司事实为起点，优先改善个人研究效率和数据可信度。
- 实施选择是先用可核对的中文正本比对三家白酒公司。公司、指标和日期是本次工程选择。新增行业、OCR、异地存储、扩大采集和付费服务分别评估。
- 候选池保留分业务量价拆分、会计变更影响桥接、产业链订单验证、估值偏离提醒。入队需要真实问题、可用证据、预期改善与错误成本。没有数据支持的关联不进评分。

- [12 月 29 日 · 研报独立质疑、历史 Kimi 通路与发布回归](../dev-notes/20261229-independent-review.md)

## 阶段与看板

|编号与优先级|任务及进度|依赖与下一步|完成判据|
|---|---|---|---|
|F0 · P0|原件与提取治理，基础能力已发布|先解决报告期错配、修订对与样本恢复。独立冷存储待核实|分开报告有文本、可用原件、合格全文、独立恢复四项，按证券期别计算|
|F1 · P0|公司事实库，首批 3 家 × 5 项 × 2 列|F0。补更正版本和跨期冲突复核，之后考虑分业务、期别、单位换算|逐项可定位表头和行页，单位、合并范围、报告期、披露时点可还原。有冲突不计算|
|F2 · P0|同业工作台，固定样本对照，接入公司披露|F1。再接标的库已有选择，逐步扩展经营质量、估值及财务结构。估值需价格时点及股本口径|相同口径才并列，从差异可查两期金额、来源并进入跟踪，返回保留选项|
|F3 · P1|公司演变时间线，已批准待开发|F1、发行人核验、公开事件、交易日历。先区分报告期、公告、新闻首发、首次入库和可交易时间|穿透公告、订单、政策、行情。时间相邻不推断因果，更正不倒灌|
|F4 · P2|产业关系地图，已批准待开发|F3。先验证供应商、客户、竞争或技术关系的证据强度与有效期|每条边有方向、版本、生效与失效时间、来源和反证，普通词或同现不建边|
|F5 · P2|假设验证与实证，已批准待开发|复用研究跟踪。冻结假设、条件、观察期，另存当时可得数据与后续结果|支持与反驳证据并列，回放可复现，防未来信息、幸存者偏差和样本泄漏|

## 代码地图

|能力|已存在的入口|复用边界|
|---|---|---|
|公司披露|[报告](../../web/src/pages/CninfoReports/index.tsx) · [版本对比](../../app/services/filing_changes.py) · [证据](../../app/services/filing_evidence.py)|保留原抽屉与下载权限。跨版比较文本不等同于核验单元格|
|选取同业|[标的库](../../web/src/pages/InstrumentList/index.tsx) · [多标的参数](../../web/src/hooks/useAnalysisCodes.ts) · [相关性](../../web/src/pages/CorrelationAnalysis/index.tsx)|可复用代码选择和上限，不从价格相关性推导行业关系|
|研究与复盘|[跟踪工作台](../../web/src/pages/ResearchDesk/index.tsx) · [研究笔记](../../web/src/pages/ResearchNotes/index.tsx) · [研报资料](../../web/src/pages/ResearchReports/index.tsx)|已有报告绑定和反证提示，仍需事实级引用与时点冻结|
|资讯和研究输出|[资讯详情](../../web/src/pages/News/detail.tsx) · [日报延伸资料](../../app/services/digest/reading.py)|沿用已有资料和日期边界，不因阅读而触发生成|

## 历史证据

[旧路线图](../dev-notes/20260628-ROADMAP.md) · [平台逻辑审计](../dev-notes/20260701-platform-logic-audit.md) · [数据完整性](../dev-notes/20260718-data-integrity-audit.md) · [移动端走查](../reports/20260711-mobile-responsive-audit.md) · [来源研究](../research/20260718-new-crawler-sources-report.md) · [交互审计](../dev-notes/20261025-usability-ux-audit.md)

|时间|生产记录|剩余事项|
|---|---|---|
|2026-12-26|[1b97a9f 改密与会话](https://github.com/AidanMMMY/AD-Research/actions/runs/51950619579) · [ad6d023 顶部导航与画布](https://github.com/AidanMMMY/AD-Research/actions/runs/51951962192)|暂停维护的客户端及全部机型未验证|
|2026-12-26|[60a15de 原件保护与证据](https://github.com/AidanMMMY/AD-Research/actions/runs/51953653306) · [按期统计](../../scripts/filing_coverage.py) · [只读清单](../../scripts/filing_inventory.py)|未批量重提或异地迁移，历史记录不自动合格|
|2026-12-26|[eefd377 同业试点](https://github.com/AidanMMMY/AD-Research/actions/runs/51955510089) · [验收口径](pilot.md)|三份合并报表 30 项原值在生产只读核验一致。199 份前端构建匹配。未覆盖其他行业|
|2026-12-26|[全球行情](../../web/src/pages/GlobalMarkets/index.tsx) · [政策与地缘事件](../../app/services/news/market_events.py)|发布前审查覆盖屏幕底部、日期和来源、七日窗口、空态与超时。独立事件供查阅，不据此断言行情因果|

## 维护约定

每次变更同步更新任务行和证据，保留历史链接。按「日期、原话或来源、已批准范围、实施选择、依赖、可验收结果、版本、缺口、回滚」记录。发布后在下一次文档提交补充 Actions 和版本，运行证据优先存于 dev-notes。生产状态以实际服务版本为准。新决策用新编号注明取代关系。仅提交允许公开的聚合或公告事实，截图、日志和文档须先排除用户信息、原始文件、令牌、账单及配置。

### 2026-12-27 · 全球行情与数据可信度

- 指数详情以内部代码映射[指数简介与官方资料](../../web/src/pages/GlobalIndexDetail/profiles.ts)。维护时同时核对基准、行情代码、权重口径和股息处理。纳斯达克综合与纳斯达克 100 分开管理，历史数据不能拼接。
- [时间窗与缩放](../../web/src/components/ChartWindow.tsx)区分快捷加载范围、自定交易日期和画布可见区间。区间统计对应选定的实际观测，平移或缩放只改变视窗。全量查询上限一万期，不插值补假日。
- 可靠性待办优先核实海外休市日价格占位、低价资产精度和外汇高低异常。新旧完整度需分市场、交易日和标的状态比较，不能用表行数推断有效覆盖。

- [全球信源、观察手记与公司证据](world-research.md)

- [资金与板块的口径和操作链路](capital-workspace.md)

## 2026-12-28 晚间交接

[任务与功能架构、验收台账](information-architecture.md) · [A 股及美股选股专题样刊与复现方法](discovery-editions.md)
