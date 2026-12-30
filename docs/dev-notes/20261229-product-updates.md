# 每周功能更新邮件

## 发版查漏

1. 每批发布检查用户实际能做的新事，包括容易错过的入口、会改变判断的数据口径、重要的体验改进。零散微调合并表述。无实质变化可以不出刊。功能仍在验证、后台排障和未交付计划留在工作台账。
2. 每期优先 1–3 条，按补记当日新增期号。每条说明用途、边界和第一步，链接直达。不给普通成员展示受限管理入口，不含个人记录、凭据或内部日志。不要只改老期内容导致已读用户收不到提醒。
3. 在 web 下运行 npm run check:ci。检查结构、历史、账户已读隔离及周报清单一致性。发布后对照 /health、实际页面资源和 /release-editions.json，从已登录顶栏与 /learning?updates=all 分别打开新期、历史和每个目标。将已核版本、验证结果及暂缓条目记入验收记录。
4. 北京时间每天 16:45 由本机 Codex 查漏。首次从 356600be 起，后续从上次核实版本起重叠复查 main 至生产实际版本的变更。离线漏跑、部署未结束或关键作业繁忙时留待续查，未核项不越过。仅对已核实、尚未收录的变化补记，沿正常发布流程验收。无新增不改清单，不手动发信。设备离线时仍可按上述步骤在发版时执行。

## 维护与离线预览

1. 只把随当前版本正式发布的功能写到 [releaseEditions.json](../../web/src/components/releaseEditions.json) 首部，以北京时间填写日期，保持按发布时间倒序和唯一的 `YYYY-MM-DD.序号`。每个功能一条，链接使用站内路径。保留旧期次。摘要与周报共同读取该数据，不需要生成任务。
2. [releaseNotes.ts](../../web/src/components/releaseNotes.ts) 约束客户端结构。Vite 将同一份 JSON 输出为 `release-editions.json`。后台只读当前镜像的 `/app/web/dist-image/release-editions.json`。可用 `cmp` 比对构建文件与源文件。
3. 在仓库根目录运行以下预览，仅生成本地 HTML，不读取用户、偏好或生产快照，不发信。选择包含目标版本的周五。离线预览无法扣除上周已发送的周五更新。

```sh
.venv/bin/python -m scripts.preview_product_updates --cutoff 2027-01-01 > /tmp/product-updates.html
```

## 运行和回滚

- `product_updates_weekly` 按上海时间周五 18:00–23:55 每 5 分钟检查。服务自 18:15 才放行，每次最多处理 20 位，必须启用 `PRODUCT_UPDATES_ENABLED=1`、已配置正式 HTTPS 站点和安全 SMTP。改为 0 并按原流程更新服务即可暂停后续投递，不删除任何凭据、偏好或记录。
- 首次有新内容时，将截至本周五的更新和名单一起冻结。上周五已纳入上期的版本排除，周五冻结后发布的版本可进入下期。按目标路径选最新描述，邮件最多五项，完整历史由「更新摘要」提供。无新功能不发，已冻结不重新生成。
- 每封只有一个收件人。只考虑启用且有有效邮箱的用户，排除待完成开户、待验证自注册和主动停收用户。邮箱规范化后去重，投递前复查账号状态、原地址指纹及订阅。更换地址不转寄。邮件链接指向 `/learning?updates=email`，登录后明确点击才停收或恢复，避免首访首页的引导遮罩。日常可从顶栏「更新摘要 → 功能周报 · 邮件偏好」进入。不影响密码邮件。
- 无数据库迁移。`opportunity_edition.period='product'` 存公版快照，`report_delivery.period='product'` 存投递状态，偏好使用 `period='upd_pref'`。仅使用独立的 `pu_` 状态，避免被研报投递器领取。查看汇总不需读取地址或用户标识。

```sql
SELECT cutoff, status, count(*) AS recipients, sum(attempts) AS attempts
FROM report_delivery
WHERE period = 'product'
GROUP BY cutoff, status
ORDER BY cutoff DESC, status;
```

- `pu_accepted` 仅代表 SMTP 接受。明确 4xx 拒绝进入 `pu_retry`，至少 10 分钟后重试，最多三次尝试。永久拒绝或超过尝试次数为 `pu_failed`。未确认最终回执、发送中断超过 15 分钟为 `pu_uncertain`，禁止自动重发。账号或地址复核不通过为 `pu_skipped`。下周清退旧的待发记录为 `pu_expired`。不得通过清空队列或手改状态重新群发。

## 隔离验收

后端用 SQLite、模拟 SMTP 和测试邮箱验证投递与去重、异常回执、站点和 TLS 开关、原报告通道隔离。前端测试覆盖偏好读取失败、显式停收和历史更新。以本机构建文件在桌面 Chromium 1440 和移动 WebKit 393 验证首访链接与停收交互。真实网关接受、各邮件客户端渲染及收件箱到达须等待正式窗口单独核实。
