# 长文分段进度与整篇翻译的核验方法

[本次回放与边界](../product/20270102-news-continuation.md) · [原有数字校验](20270101-translation-validation.md)

从线上实际服务切换时间起，读取 news_translate_multilingual_1m 的 etl_log.extra_data。分开看单次请求、自然时隙、文章版本。只读提取计数，避免把原文、失败译文、密钥或用户数据输出到日志。

1. 先看 long_requested、long_resumed、long_resume_only。续段时隙复用现有请求，常规标题优先，正文优先分钟不动。快续标志仅表示缩短本地冷却，不保证三分钟内能排到，供应商和主任务门槛优先。
2. 比对 long_parts_requested 和 passed、rejected、missing。正常解码时三项之和应等于所发段数。整包异常另计。long_veto_* 仅分解未通过的段，不能与整篇 body_number_errors 相加。
3. 对有断点而不续的文章，核对是否已超过原发 24 小时、版本是否变化、语言、来源限制、尝试上限、标题及短冷却。断点只存同版本已通过的译段，八小时到期。不可手工清锁、移除退避、推迟原发日或把片段拼进新版本。
4. 检查 long_assembled、long_saved 与数据库。其他翻译路径也可完成长文，不用长文写入总数推导专用通道成功数。按文章口径核对 reading_evidence.reason、正文长度、语种、cached_translation 和详情页返回的译文与原文版本。对比存量须固定首尾时刻、去重和语种，做新增归因须保留同一组候选。
5. 发现异常可关闭 NEWS_TRANSLATION_LONG，保留原始证据和冷却。回归使用 app/tests/news/test_translation_long.py 和 test_translation_continuation.py，隔离数据库与 Redis，不用真实模型补跑。
