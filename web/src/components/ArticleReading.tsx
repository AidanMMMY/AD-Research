import { leadOnly, leadReason } from '@/utils/newsEvidence';
import { sourceLanguage } from '@/utils/newsLanguage';
import { useState } from 'react';
import { Segmented } from 'antd';
import type { NewsArticle } from '@/types/news';
import { prepareNewsBody } from '@/utils/text';
import { formatDateTime } from '@/utils/datetime';
import { SENTIMENT_LABELS, formatSentimentScore } from '@/utils/sentiment';
import { SOURCE_LABELS, MARKET_BADGE } from './NewsCard';
import Markdown from './Markdown';
import './article-reading.css';

export function originalUrl(url: string) {
  return /^https?:\/\//i.test(url) ? url : undefined;
}

// Feed descriptions are not verified audio/video transcripts.
export function mediaNote(source: string) {
  if (source?.startsWith('pod_')) return '播客说明';
  if (source?.startsWith('yt_')) return '视频说明';
}

export function articleText(item: NewsArticle) {
  const clean = (value?: string | null) => prepareNewsBody(value || '', item.title).trim();
  const stored = item.ai_cleanup_status === 'failed' ? '' : clean(item.full_content);
  const excerpt = clean(item.body) || clean(item.summary);
  const translation = prepareNewsBody(item.translated_zh || '', item.title_zh).trim();
  const original = stored || excerpt;
  const stale = !!(translation && stored && item.full_content_fetched_at && item.translation_generated_at &&
    Date.parse(item.full_content_fetched_at) > Date.parse(item.translation_generated_at));
  const note = mediaNote(item.source);
  const label = original && note ? note : original && item.evidence_status === 'flash' ? '快讯'
    : stored && leadOnly(item) ? '收录文本' : stored
    ? item.full_content_fetched_at ? '已收录正文' : '来源文本'
    : excerpt ? '来源摘录' : '暂无可读原文';
  return { original, stored, label, translation, stale };
}

export function ArticleMeta({ item }: {item:NewsArticle}) {
  return <div className="story-meta">
    <span>{SOURCE_LABELS[item.source]?.label || item.source}</span>
    <time dateTime={item.published_at}>{formatDateTime(item.published_at, 'YYYY-MM-DD HH:mm', '发布时间未知')} 北京时间</time>
    <span title="按采集来源标注，译文不改变原文分类">原文 · {sourceLanguage(item.language)}</span>
    {item.author && <span>{item.author}</span>}
    {item.source === 'global_diff_wikimedia' && <a href="https://creativecommons.org/licenses/by-sa/4.0/" target="_blank" rel="noreferrer">Wikimedia Diff · CC BY-SA 4.0{item.translated_zh ? ' · 含机器翻译' : ''}</a>}
    {!item.link_only && MARKET_BADGE[item.market] && <span>{MARKET_BADGE[item.market].label}</span>}
    {!leadOnly(item) && <span>{item.importance ? '重要度 ' + item.importance + '/5'
      : item.evidence_reason === 'stale_analysis' ? '评级待复核' : '未评级'}</span>}
  </div>;
}

export function EvidenceNote({item}: {item:NewsArticle}) {
  if (item.link_only) return null;
  if (!leadOnly(item)) {
    return item.evidence_reason === 'stale_analysis'
      ? <div className="story-evidence" role="note">旧分析与当前正文版本尚未核对，已隐藏未核对的结果。</div>
      : null;
  }
  return <div className="story-evidence" role="note">
    <strong>仅线索 · {leadReason(item)}</strong>
    <span>请先核对原文和上下文，暂不据此作出判断。</span>
  </div>;
}

export function ArticleReading({item, pending = false, actions, preview = 0, hideSummary = false}: {
  item: NewsArticle; pending?: boolean; actions?: React.ReactNode; preview?:number; hideSummary?:boolean;
}) {
  const { original, label, translation, stale } = articleText(item);
  // Preserve a manual choice across rerenders of this revision only.
  const revision = [item.id, item.full_content_fetched_at, item.translation_generated_at, stale].join('/');
  const [choice, setChoice] = useState<{ revision: string; original: boolean }>();
  const preferOriginal = choice?.revision === revision ? choice.original : stale;
  if (item.link_only) return <p className="story-original">{item.source.startsWith('global_medium_') && <>作者个人观点，部分内容需要会员权限。 </>}仅线索 · 仅收录标题与出处，请到来源网站阅读原文。
    {item.source.startsWith('global_voices_') && <> · Global Voices <a target="_blank" rel="noopener noreferrer" href="https://creativecommons.org/licenses/by/3.0/">CC BY 3.0</a></>}
    {item.source.startsWith('global_pressenza_') && <> · <a target="_blank" rel="noopener noreferrer" href="https://www.pressenza.com/it/informazioni/">Pressenza 授权说明</a></>}
  </p>;
  if (item.evidence_status === 'flash' && item.content_quality === 'wire_line') {
    return <div className="story-reading"><p className="story-evidence">单句快讯 · 上方已显示收录的整句电报，未见另附长文。</p></div>;
  }
  const language = (item.language || '').toLowerCase();
  const foreign = !!language && !/^(zh|cn)(-|$)/.test(language);
  const translated = !!translation && (!original || !preferOriginal);
  const note = mediaNote(item.source);
  const summary = !leadOnly(item) && item.summary_zh?.trim();
  const translationLabel = stale ? '较早译文'
    : note ? note + '译文'
    : label === '快讯' ? '快讯译文'
    : label === '来源摘录' ? '摘录译文'
    : label === '已收录正文' ? '正文译文'
    : '来源文本译文';
  const text = translated ? translation : original;
  const plain = preview ? text.replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/(^|\n)\s*#{1,6}\s+/g, '$1').replace(/\*\*|__/g, '').replace(/\s+/g,' ').trim() : '';
  const short = Array.from(plain.slice(0, preview * 2)).slice(0, preview).join('');
  const more = plain.length > short.length;
  return <div className="story-reading">
    {!hideSummary && summary && summary !== original && summary !== translation &&
      <div className="story-summary"><small>AI 摘要 · 已缓存</small><p>{summary}</p></div>}
    <div className="story-bar">
      {translation && original && <Segmented
        value={translated ? 'zh' : 'original'} onChange={v => setChoice({revision, original: v === 'original'})}
        options={[{value:'zh', label:'中文译文'}, {value:'original', label: language.toUpperCase() + ' 原文'}]} />}
      <span>{translated ? translationLabel + (item.translation_generated_at ? ' · ' + formatDateTime(item.translation_generated_at, 'MM-DD HH:mm', '') : '') : label}</span>
      {actions}
    </div>
    {note && text && <small>仅据节目页面文字阅读，未核验音视频逐字稿。</small>}
    {stale && <small>译文早于最近一次正文更新，可能只覆盖摘录。</small>}
    {foreign && !translation && !pending && original && <small>暂无中文译文，当前显示原文</small>}
    {!translated && item.ai_cleanup_status === 'failed' && <small>未能提取正文{originalUrl(item.url) ? '，可到来源网站查看。' : '。'}</small>}
    {preview ? <>
      {short && <p className="news-preview__text">{short}{more && '…'}</p>}
      {more && <small>节选 · 在站内详情继续阅读</small>}
    </> : text && <Markdown source={text} />}
  </div>;
}

export function ArticleSignals({ item }: { item: NewsArticle }) {
  const stats = (['likes','comments','shares','views'] as const)
    .map((k,i) => item.engagement?.[k] != null ? item.engagement[k] + [' 赞',' 评论',' 分享',' 浏览'][i] : null)
    .filter(Boolean);
  const label = item.sentiment_label && SENTIMENT_LABELS[item.sentiment_label];
  return <>
    {!!stats.length && <p className="story-meta">{stats.join(' · ')}</p>}
    {!leadOnly(item) && (label || item.sentiment_score != null || !!item.sentiment_drivers?.length || item.sentiment_confidence != null) &&
      <section className="story-signals">
        <strong>文章情绪 {label} {item.sentiment_score != null && formatSentimentScore(item.sentiment_score)}</strong>
        {item.sentiment_confidence != null && <span>模型置信度 {Math.round(item.sentiment_confidence*100)}%</span>}
        {!!item.sentiment_drivers?.length && <div>驱动因素 {item.sentiment_drivers.join(' · ')}</div>}
      </section>}
  </>;
}
