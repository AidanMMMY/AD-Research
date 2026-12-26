# AlloyResearch 交付与待办

北京时间 2026-12-27 03:13。负责人为本项目主会话，未移交第三方。按独立工作线维护。已上线须有生产读回，做过代码审计并不表示缺陷已修复。每次收到追加任务保留未完行，遇阻、首次验证、上线、回退或等待自然周期时分别反馈。

|事项|当前状态与证据|下一步和结项条件|
|---|---|---|
|P0 日报模型迁移|[5b91c8c 发布](https://github.com/AidanMMMY/AD-Research/actions/runs/51989308653) · [M3.1 Flash 草稿](../dev-notes/20261227-subscription-routing.md) 7/7，未发布草稿|生产容器已切换 MiniMax-M3.1-Flash，公网版本和容器源码已核对。06:30 自然定时生成后核对 6 章、摘要、覆盖、型号与读回；计划 06:55 复查，不重复生成。|
|P0 高频评级、翻译和摘要|[网关与写回](../dev-notes/20261227-audit/README.md)。DeepSeek-Flash 曾单条抽取通过，已结束本次短窗观察，无待领新稿，未切换|分业务验证。无候选时不重跑旧文。摘要、翻译、主动问答尚未验证继任模型。M4 仅候选。|
|P0 关键数据可靠度|[总体审计](../dev-notes/20261227-audit/README.md) · [四项复现](../dev-notes/20261227-audit/quality.md)|龙虎榜、大宗错日隔离已在 befd104 上线并核对代码，待自然日对账。再修方向缺失、同日重复、断档 ETF 份额和假成功日志，再补三表、宏观代码与极低价格精度。未验证的旧评分不批量重算。|
|P1 指数历史|[补数手册](../dev-notes/20261227-index-history.md) · [批次验收](../dev-notes/20261227-audit/history.md)|生产详情读回 19 项，17 项覆盖到 2010 年或更早。Nifty 50 和美元指数待独立日历与来源复核。另跟踪纳指 100 的下一次常规增量。|
|P1 公司百科和同业|[已上线三家对照](https://www.alloyresearch.net/cninfo-reports?peers=liquor-2025) · [路线](business-atlas.md) · [交互原型](../dev-notes/20261227-audit/atlas.html)|三家公司主营、披露页码、问题和资讯跳转已在 befd104 上线。生产只读核验三个原件指纹、报告 ID，七天正文搜索在 7 秒、10 秒保护下超时，改按报道当天默认检索，生产只读预演 4.008 秒返回 1 条。保留调整日期能力，七天性能待修。继续校准[证券与发行人](issuer-readiness.md)，按三家样本验收，再扩大到 30 家。|
|P1 国际资讯与作者|[入口筛查](../dev-notes/20261227-audit/source-explorer.html) · [审计](../dev-notes/20261227-audit/news.md) · [作者清单](../dev-notes/20261227-audit/voices.md)|40 个国际入口单次探测完成。全球观察筛选、巴西通讯社与 Mongabay 标题通道已在 befd104 上线。后续[德法西五栏目](../dev-notes/20261227-world-language.md)已在 856fb34 上线。东南亚、意语与多语国际栏目下一批，待线上和自然产出对账，零新稿不当作故障。卫报链路待查。|
|P1 资讯原文语言|[筛选接口](../../app/api/v1/news.py) · [显示映射](../../web/src/utils/newsLanguage.ts) · [入口](https://www.alloyresearch.net/news?language=en)。首批 10 种语种及其他、未标明，按已存来源标注。|首批本地交互已通过，[7a86d89 发布](https://github.com/AidanMMMY/AD-Research/actions/runs/51992232751)后中英文各 20 条符合字段。历史默认值造成的错标待校准。未改原始内容、未请求模型。|
|P1 公告与非媒体信源|[12 个入口抽查](../dev-notes/20261227-audit/signals.md)|先回放 5 份更正报告，分离标题发布和全文取证。目录接入及扩源待实施。|
|P1 全文与多层复核|已查原站提取、Jina 熔断、授权边界和个人 Agent 客户端。[复核设计](../dev-notes/20261227-subscription-routing.md)|公开站点按来源抽验，复杂结论独立复核需测净纠错。未改成后台跨套餐转发。|
|P1 财报覆盖与原件|质量机制（本地归档 `../dev-notes/20261226-filing-custody.md`） · [同业证据](pilot.md)|独立冷归档、批量补采、提高下载量仍未执行。不删除原件。|
|P2 更新摘要与界面|[原型](../dev-notes/20261227-audit/updates.html) · 页面验收（本地归档 `../dev-notes/20261227-audit/gallery.html`）|更新摘要已实现，[版本内容与维护](../dev-notes/20261227-world-language.md)，856fb34 线上版本和资源已读回。全站布局和指数指南已上线，真实 Safari 与非抽样数据场景待核。|
|既往账号、导航与阅读|开户与样信（本地归档 `../dev-notes/20261226-identity.md`） · 改密与页面宽度（本地归档 `../dev-notes/20261226-workspace-auth.md`） · 资讯与研报（本地归档 `../dev-notes/20261226-reader-release.md`）|已发布批次保留原验收边界。真实邮件收件箱到达未因此得到证明，不主动重置或发信。|
|治理与持续观测|调度审计基线（本地归档 `../dev-notes/20261225-agent-governance.md`） · [七日任务](../dev-notes/20261227-audit/tasks.csv)|按原因、实际产出、最后成功时间继续对账。未将 221 项一律算健康。原生客户端按决定暂缓。|

## 本批如何验收和回退

- [公司主营试点](https://www.alloyresearch.net/cninfo-reports?peers=liquor-2025)只展示三份匹配公告、日期和 SHA-256 的年报。实际报告页、后续资讯和待验证问题分列。用原件变更及检索无命中验收降级。围绕 12 月 23 日报道示例检索，日期可改。
- [全球观察](https://www.alloyresearch.net/news?market=world)按国际栏目、宏观来源或七类政策事件取并集，未评级不自动排除。收录资格不代表政治分类或可信度。两个新增源每小时每源至多 3 条 90 分钟内链接。不抓正文，不送模型或证券关联。回退时将 NEWS_WORLD_RSS_SOURCES 显式置空并按正式流程重建调度进程，存量链接仍受保护。
- [资金回归](../../app/tests/test_data/test_fund_flow_signal_dates.py)复现前一天的信号错误加分。回退前核对交易日与产出，保留所有历史行。发布后等待正常采集日，不补跑。
- [首批发布记录](https://github.com/AidanMMMY/AD-Research/actions/runs/51991777680)。本批没有数据库迁移。工作台和后端可按原有发布流程回退到 6aef9dc。若已有新增来源链接，应保留其处理限制，优先回退单个功能。

**06:55 复查**　优先核验自然日报，再看 B 至 L 组最近触发时间和各个新增来源的实际新增，按 DESK_FEEDS 与 WORLD_FEEDS 逐源对账。首批两个来源、后续五个及新增十个栏目分别对账，不能用整组成功代替单源成功。

**反馈节点**　开发完成、合入 main、线上版本读回、首个自然周期分别记录。每次交接先核对未完成行和版本，再追加新需求。本文件不会自动启动任何开发或监控。

持续检查以最近一次生产验收为准。定时复查依赖本机调度在线，ECS 的业务任务独立运行。已授权的常规任务不会因新增工作被视为关闭。未授权新增支出或更改订阅。
