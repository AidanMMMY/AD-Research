# 上市公司百科准备清单

[产品建设索引](README.md) · 代码基线 `e1aa569` · 只读审查，以下改造和验收均待执行。

**首批范围**　以沪深活跃 A 股和平台已跟踪的美股股票为入口。先回答证券属于谁、何时有效、能查到哪一版披露。公司、上市证券、申报主体和文件分别计数。缺少可靠映射时保留证券入口，暂不合并公司或发布财务结论。

## 证据与边界

主线程提供的生产快照为沪深活跃股票 5,242 条、美国股票 513 条且交易所全为 NYSE、SEC 披露表 49 个不同 CIK。本次未访问生产。上述数字没有同一时点的逐行交集，不能直接推导覆盖率。

|环节|仓库与原始来源能证明的事实|仍需核实|
|---|---|---|
|沪深名单|[Tushare 适配](../../app/data/providers/tushare_provider.py#L257) 按 SSE、SZSE、BSE 分别取 `stock_basic/list_status=L`，单所空表会跳过。[发现流程](../../app/data/pipelines/a_share_stock_discovery.py#L82) 把返回项标 active，按 code 更新，无缺席证券的退市判定。北京时间[周一 01:00](../../app/core/scheduler.py#L2282) 注册 ID 为 `a_stock_discovery`，ETL 名为 `a_share_stock_discovery`。|按相同截止日拆沪、深，北交所另列。核对新上市、退市、暂停上市、改名换码、单所空结果及最新成功时间。|
|巨潮映射|[静态映射](../../app/data/static/cninfo_org_ids.json) 按后缀统计 SH 2,474、SZ 3,109，合计 5,583 个键、5,576 个不同映射值。如 300114.SZ 与 302132.SZ 同值。[目录服务](../../app/services/cninfo_report_service.py#L239) 校验代码形状和裸码唯一性，[入库](../../app/services/cninfo_report_service.py#L291) 复核证券代码。|静态键包含哪些历史代码须与披露日期和交易所变更公告核对。不能把差额 341 解释成缺失公司，也不能按 orgId 自动合并历史主体。|
|美国股票|[FMP](../../app/data/providers/fmp_provider.py#L142) 取标普成分，交易所缺值默认 NYSE，[公共 CSV 回退](../../app/data/providers/fmp_provider.py#L71) 一律填 NYSE。两者都排序。[周日 02:00](../../app/core/scheduler.py#L2108) 的[发现流程](../../app/data/pipelines/us_stock_discovery.py#L90) 只取前 500 个代码，冲突会覆盖交易所、类型和状态，未处理离开名单者。[补充流程](../../app/data/pipelines/us_stock_enrichment.py#L119) 只补行业等字段。|足以解释全 NYSE 的风险。需历史批次日志和来源快照验证哪条路径实际生效。513 条可能包含历史或其他入口，不能把多出的 13 条直接停用。离开指数也不代表退市。|
|SEC 名单|[内置样本](../../app/data/static/sec_tickers.json) 标注 2026-07-02，57 个代码、57 个 CIK，排序前 50 个有 50 个不同 CIK，末项 TMO。[缓存读取](../../app/data/providers/sec_edgar_provider.py#L128) 命中即返回，无过期检查。[远程解析器](../../app/data/providers/sec_edgar_provider.py#L373) 仅接收列表，[SEC 原始目录](https://www.sec.gov/files/company_tickers.json) 实际为数字键对象，强刷有写空缓存风险。|比对容器缓存指纹、内置样本、执行日志与库中集合。修复解析及原子替换之前不要强刷。|
|SEC 调度与披露|[周六北京时间 14:00](../../app/core/scheduler.py#L2996) 的 `sec_edgar_daily` [每次取 50](../../app/core/scheduler.py#L1463)，[服务](../../app/services/sec_filing_service.py#L83) 固定取目录字母序前 50，无游标，也没与平台美股求交。[解析](../../app/services/sec_filing_service.py#L298) 仅处理 recent 中的 10-K、10-Q、20-F 和对应修订。|固定前缀可造成后段长期遗漏，49 的差异尚未定位。按 CIK 分别核对未选中、抓取失败、无目标表单、解析失败、写入失败及人工刷新。|
|SEC 数字证据|[SEC Companyfacts 样本](https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json) 含概念下的 units 层。[提取器](../../app/data/providers/sec_edgar_provider.py#L240) 在概念层直接找 USD，未保留 accn，也未按具体文件筛选。[服务](../../app/services/sec_filing_service.py#L136) 允许空数组记 success。现有链接按公司和表单搜索。|重新统计空数组、错误对象、非空且能回指原件的数量。未验证前不将成功标志用于百科或同业计算。|

## 身份与来源选择

- 保留 [etf_info.code](../../app/models/etf.py#L38) 和已有深链。新增独立发行人 ID、证券 ID、上市记录、来源标识及有效区间。保留原始代码、交易所、股类、来源版本、有效起止、首次可知时间与校验结果。代码复用和更名按时点解析，歧义留待核实。
- 沪深用现有授权名单发现候选，以交易所上市、终止上市及变更公告逐项核实冲突。巨潮按证券、公告编号、正本或修订与披露日绑定，沿用原件治理（本地归档 `../dev-notes/20261226-filing-custody.md`）。交易所、板块和行业分类分别维护，保留原始分类与映射版本。
- 美国以现有股票为核查范围，指数成分单独记录日期和来源。用 [SEC 交易所关联表](https://www.sec.gov/files/company_tickers_exchange.json) 提名候选，按[官方说明](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) 该表不保证完整准确。再以 [Submissions](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)、发行人披露封面及上市交易所资料核实。未知交易所留空，低置信来源不得覆盖已核实值。仅剥离末尾 .US，保留股类符号，BRK.B 与 BRK-B 等别名须有证据。
- CIK 用十位字符串标识申报主体，允许多个股类。[披露表](../../app/models/sec_filing.py#L100) 保持 accession 唯一，另存主体与证券关系，避免[同一文件最后一次写入的 ticker](../../app/services/sec_filing_service.py#L364) 决定可见性。金额须核对 accession、概念、单位、期间、合并范围和截至时点。保留更正前版本，文件链接直达对应主文。

## 分批执行与回滚

1. **P0 基线**　冻结截止时间、代码版本、来源时间和快照指纹。先只读输出逐代码差集、重复映射和缺失原因，分市场列出证券数、唯一发行人数、有有效披露数、可定位事实数。每个输入代码仅归入已核验、待核实或明确排除之一，三项加总须等于该批输入数。
2. **P0 隔离复现**　固定样本测试沪深单所空响应、改名换码、美股缺交易所、双股类、SEC 对象与列表、空响应、修订及多期单位。无效刷新保留上次有效版本，重复执行无新增重复记录，空事实不得记合格。验收 57 项样本分两轮覆盖 50 + 7，重启能续跑。
3. **P1 小批影子核对**　先各取沪深、美股 10 个有代表性的证券，逐项点验来源和日期。SEC 按有效名单映射后按 CIK 去重，优先从未成功者并轮转。保持现有请求预算和访问限制，定时与手动共用领取锁，失败退避。记录选中、响应、无目标表单、新增、更新、有效事实及最老未核验时间。任一错误归属、来源大面积空白或跨期串值即停止扩大。
4. **P1 有限开放**　影子结果通过后按市场独立开关，先展示可核实身份与原件，数字单独验收。核查标的详情、同业、新闻关联及自选深链仍指向原证券。保留批次前后值和版本指针，撤销时关闭新读取并回退版本。若后续获准回写，仅按批号且现值仍等于该批写入值时恢复旧值，冲突人工核实。不得删除历史证券、披露或原件。

本轮只完成仓库检查和公开样本核对。尚无生产差集、授权额度核实、影子运行或修复上线结果。
