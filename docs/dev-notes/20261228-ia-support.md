# 策略实验、管理运维与账户路径审计

2026-12-28 · 基于本地 `885100be` 工作树的静态走查。入口以 [navigation.ts](../../web/src/navigation.ts#L37) 和 [AppLayout](../../web/src/components/AppLayout.tsx#L147) 为准，路由权限见 [routes.tsx](../../web/src/routes.tsx#L204)。下列页面引用相对 [web/src/pages](../../web/src/pages)，目录默认指 index.tsx。P0 优先防止误写和误判，P1 修通操作链，P2 整理命名。建议均待实施。

## 策略实验

保留「策略与回测」「模拟账户」两个入口。前者围绕同一个已保存配置复现实验，后者围绕一个账户查看虚拟流水。两个流程之间缺少明确的信号范围确认，继续加教程难以解决这个问题。

|路径与代码|实际动作及后续|优先处理|
|---|---|---|
|/strategy-library · StrategyLibrary 124、173、204|模板可创建配置，试运行只看计数，快速回测携带 strategy_type 和 create=1|P1 区分「预览信号」「存为策略」「选择配置回测」，显示是否保存|
|/strategies · StrategyList 108–138、183–196、275|管理和启停配置。「回测」传 strategy_id 筛选历史，删除提示涉及回测、信号|P1 分开「看历史」与「新建回测」，默认归档，删除前列依赖数|
|/backtests · [BacktestList 41–61、115、338](../../web/src/pages/BacktestList/index.tsx#L115)|按 ID 服务端筛选，按类型前端过滤。快速回测用 find 预选首个同类型配置|P0 同类多配置时显式选择并核对参数，不能默认认定第一条就是预期配置。无配置引导新建|
|/backtests/:id · BacktestDetail 331 起|净值、成本、交易明细，返回列表或进入信号，后者没有本次参数上下文|P1 保留来源筛选，关联配置 ID 和参数快照，区分历史成交与近期信号|
|/signals · SignalDashboard 233、293|近期 50 条信号可筛选及跳标的，去模拟时筛选不随行|P1 改称「近期信号」，标出窗口和生成策略，去模拟前预告真实范围|
|/portfolio · Portfolio 176、236–289|汇总账户，按 account 跳模拟页，管理员还可进入实盘设置|P1 定位「模拟账户总览」，区分余额与持仓明细，隐藏跨环境捷径|
|/paper-trading · [PaperTrading 360、646、664](../../web/src/pages/PaperTrading/index.tsx#L646)|活跃账户每日北京时间 09:30 参与模拟，手动执行处理当日适格信号，忽略看板筛选。默认 USDT 账本，多市场按原值记账|P0 现有文字已提示。增加账户、标的、买卖范围预览及自动参与确认，混币账本分币种展示，避免展示单币可比收益|
|/live-trading · TradingPanel 352、389、446|仅管理员可进，含交易所配置、订单、撤单、风控。页面存在不能证明交易已开启|P0 单独放在受限管理区，显著区分环境，保留服务端开关和授权，禁止模拟链路误入|

## 数据运行和平台管理

[AppLayout 261](../../web/src/components/AppLayout.tsx#L261) 对普通成员隐藏整个运维组，两个只读路由仍允许登录访问。建议按「成员查数据」「管理员处理故障」「管理员管理权限」组织，保留深链和后端鉴权。

|路径与代码|实际动作及后续|优先处理|
|---|---|---|
|/etl-status · ETLStatus 38–49、89–119|筛选最近任务，limit=50，查询失败缺独立展示；[ETL 接口](../../app/api/v1/etl.py) 按权限处理错误信息|P1 成员从数据时点跳只读记录，区分请求失败、未运行、无匹配|
|/admin/etl-status · ETLOpsDashboard 205、249、322–340|30 秒刷新，查看新鲜度、运行中任务，可触发允许的任务|P1 作为调度总览，按任务 ID 和日期下钻同一份运行记录，重跑前显示最近完成和运行状态|
|/news/health · NewsHealth 115、130、374|源健康度可回到 /news?source=… 和 /cninfo-reports，worker 区仅管理员|P1 在资讯筛选处补「来源状态」，对成员只展示覆盖、延迟和入口|
|/scanner · MarketScanner 30–41、96–101|「标的库同步」实际同步 A 股 ETF，立即扫描会写库。[同步服务 56–126](../../app/services/etf_scanner_service.py#L56) 防空集，非空残缺快照仍有把缺失标记退市的风险|P0 改「A 股 ETF 目录同步」，提交前预览新增、缺失、退市差异，异常下降暂停写入，保留可恢复快照|
|/admin/users · AdminUsers 383、450、535、638、671|开户、角色、资料、临时密码及重发。重置撤销会话，邮件提交失败后仍需处理|P1 在目标账户显示最近处理、收件地址掩码、失效时间和安全重发，跳到对应审计记录|
|/admin/activity · UserActivity 110–146|按操作者、目标、事件查活跃与日志，有效互动和登录浏览口径不同|P1 与用户管理并列，带入目标 ID，分开业务活跃、认证和管理审计；邮件提交状态不能证明收件|
|/admin/data-usage · AdminDataUsage 13–15、54、104、131|X-API-Key 外部数据通道请求、耗时、错误和近期 100 条，无法据此核对模型套餐|P2 改「外部数据 API 调用」，归数据运行，模型调用账本另列|
|/admin/deployments · AdminDeployments 370、411–476|可触发 GitHub 发布，视环境展示容器日志、健康状态|P1 归发布运维，确认目标版本，区分工作流完成与线上响应版本|

## 账户、通知及兼容路径

|路径与代码|现状与建议|
|---|---|
|/login、/register、/register/verify · Login.tsx 67、83、131，Register.tsx 115，RegisterVerify.tsx 83–91|独立登录，注册入口受开关控制。验证码和邮件链接成功后的去向不同，明确已登录或需重新登录|
|/forgot-password、/reset-password · ForgotPassword.tsx 81–85，ResetPassword.tsx 156–201|链接或验证码重置。P1 将笼统「重置邮件已发送」改为「申请已提交」，保护账户存在性并交代未收到时如何处理|
|账户菜单、/change-password、/change-password/success · [AccountProfile](../../web/src/components/AccountProfile.tsx#L63)，ChangePassword.tsx 54–57，PasswordChanged.tsx 7–13|昵称自管，用户名、邮箱由管理员修改。保留强制改密独立认证页与成功后重新登录。主题、教学等仍放账户偏好|
|/notifications、/notification-logs · NotificationConfig 163、189–209、244，NotificationLogs 21、77–91|个人 SMTP、Webhook、Telegram 配置、测试及投递历史。P1 合为「通知」下渠道与记录两页签，单列失败态，区分个人渠道和开户、重置等系统邮件|
|/、* · [App](../../web/src/App.tsx#L57)、NotFound|根路径与找不到页面可回首页，无管理员权限也会被送回首页。P1 明确提示权限不足并提供返回原页|
|/etfs、/stocks、/etfs/:code、/stocks/:code、/crypto/:code、/etfs/:code/holdings-history、/instrument-sentiment · [兼容路由](../../web/src/routes.tsx#L152)|保留旧链接。列表进标的库，股票带类型，详情统一进 /instruments/:code，持仓历史仍为独立详情，单标情绪转 /sentiment?tab=instrument 并保留 code。无需恢复重复菜单|

## 验收边界

本轮只读源码，未访问生产、触发任务、改动账户或验证浏览器。建议隔离验证同类型双配置和筛选往返、混币模拟预览范围、空及残缺 ETF 快照写保护、普通与管理员直达权限、邮件失败及重新登录、历史书签回跳。没有据此认定生产发生误交易、误退市或越权。
