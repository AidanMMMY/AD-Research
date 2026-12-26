# 订阅模型分工和研报验收

2026-12-27。采用[老 Token Plan 已列入的三款模型](https://platform.minimax.cn/docs/m-plan/token-plan-notice)，不修改订阅、按量设置或授权范围。候选要先过原任务验证。[模型参数](https://platform.minimax.cn/docs/guides/text-models-matrix)按实际能力分别发送。旧历史版本保留 m3_daily 作为兼容的自动生成类别，真实模型以 llm_model 和网关返回为准。

## 最小验证

- 02:07 国内订阅的只读模型目录仍含原 M3、MiniMax-M3.1-Flash、MiniMax-M4 和 DeepSeek-Flash，未查到公开停用日。M4-Highspeed 不纳入。
- 02:13 用 ECS 上公开数据聚合器与实际 DigestGenerator 生成一份只读草稿，新闻窗口改为当时向前 24 小时。未使用未来 06:30 截止时间。无业务写入或通知，网关用量按实际记录。宏观 65、板块 12、评分 20、资金 11、资讯 60、关注 6，情绪与卖方均零。M3.1 Flash 全部 7 次返回指定模型和 stop。用时合计 50.43 秒，输入 28,398（缓存 2,304），输出 4,380（推理 730）。六章正文 6,516 字符，摘要 118 字符。不能将草稿视为已发布日报。
- 初步数值检查发现五个符号或精度差异。四项为把正负号改成流入流出描述，一项原始浮点日元汇率出现过多小数。原值能找到不代表方向、因果或观点已完全复核。正式入口仍按覆盖标记 partial。优先对齐输入精度、单位和时点。
- 容器回滚开关 MINIMAX_SUBSCRIPTION_DIGEST_MODEL=MiniMax-M3，仅原模型仍受支持时使用。若已下线，不得退到其他计费路径。高频评级独立走 MINIMAX_SUBSCRIPTION_RATING_MODEL，验证通过后再将原 M3 改为 DeepSeek-Flash。交互、摘要、翻译各自单独选型，未验收不自动全量迁移。

## 两层核验实验

第一层按来源核对报告期、发布时点、数字单位、方向、币种、证券及财务口径。第二层针对高影响、冲突或不确定结论给复核者原始证据与明确问题，先独立推导，后比差异。证据不足时保留未知，不按票数决定，不改原文。抽样保留不加复核的对照，记录改对、改错、仍未知、额外耗时与订阅消耗，按净纠错率决定是否上线。

智谱在 ECS 上使用 Claude Code 实际审阅了研报校验规则，GLM-5.3-Flash 7.1 秒返回测试建议。按[智谱环境](https://docs.bigmodel.cn/cn/coding-plan/tool/others)与[接入范围](https://docs.bigmodel.cn/cn/coding-plan/faq)区分个人工具与网站。按 [Kimi 公约](https://www.kimi.com/code/docs/kimi-code/community-guidelines.html)保留本人交互复审。[方舟 Agent Plan](https://docs.volcengine.com/docs/ark/agent-plan-personal-plan-overview?lang=zh)的[个人 Hermes 实测](20261226-hermes-comparison.md)与网站 API 计费分开。
