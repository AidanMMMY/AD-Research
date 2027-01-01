# 资讯翻译拒写的排查和验收

适用于 `news_translate_multilingual_1m` 后台任务。代码版本 `ae6d7239`。本次的[真实样本和线上回执](../product/20270101-translation.md)与[日期回归测试](../../app/tests/news/test_translation_calendar.py)分开维护。

## 先分清分母

按上海时间和实际运行代码切窗。先查调度失败、上游冷却、跳过和返回有效字段分母的批次数。旧任务、跳过或缺少回执的批次不能计为零次拒写或全部成功。字段按每次请求统计，同一文章有标题与正文，也可能重试。正文包含来源文本、全文栏或摘录，检查来源分列及过期译文刷新。

```sql
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'Asia/Shanghai';
SET LOCAL statement_timeout='5s';
WITH batches AS (
  SELECT start_time, status, extra_data::jsonb AS e
  FROM etl_log
  WHERE job_name = 'news_translate_multilingual_1m'
    AND start_time >= now() - interval '1 hour'
    AND end_time IS NOT NULL
)
SELECT date_trunc('minute', start_time) AS started, status,
       e ? 'calendar_candidates' AS calendar_metrics,
       (e->>'titles_requested')::int + (e->>'bodies_requested')::int AS requested,
       (e->>'first_titles')::int + (e->>'first_bodies')::int AS first_written,
       (e->>'titles')::int + (e->>'bodies')::int AS written,
       e->>'first_numeric_rejected' AS flagged, e->>'rejected_numbers' AS remaining,
       e->>'calendar_saved' AS date_saved, e->>'repair_saved' AS repair_saved,
       e->>'fields_missing' AS missing, e->>'fields_unapplied' AS stale_or_raced
FROM batches ORDER BY started DESC;
ROLLBACK;
```

## 再定位哪一关丢失

- 请求字段应可拆成写入、未返回、被拒及未应用四类。状态为 partial 仍可能成功写入多个字段。缺字段先查响应结构及重复键。数字拒写与含链接、文字系统不符等分开看。
- 数字首拒先看保护符损坏、数字增减、同数目但值变动、字面冲突。年月日是独立语义，数字增加可能来自将英文月份译成阿拉伯数字。先看日历候选和实际保存，再核验冲突。只可严格证明日期和前后其他数值等价，不能直接删除月份再比剩余数字。
- 纠错看 defer_* 的段落数、窗口、去重及额度限制，再看 guard_* 的返回值和整文重组。repair_failed 按调用统计，其余多数字段按请求项统计。calendar_repair_saved、paragraph_saved 都包含在 repair_saved 内，禁止重复相加。重要字段复核具有否决权，候选数不能当成功数。
- 回放需包含正确日期、变更月份、漏日、币种或量级错位、同一日期重复次数、空行与跨段案例。严禁猜补译文中的数字。线上核对自然批次，抽已保存的公开资料，通过资讯详情切换原文和译文。不得为验收重放历史请求或打印被拒正文。
- 如出现日期误放行，可在正常发版窗口把 NEWS_TRANSLATION_CALENDAR 设为 0 关闭新等值恢复，保留冲突拒写。该开关不追溯修改既有记录，需单独圈定时间、受影响语种与字段后再处理。
