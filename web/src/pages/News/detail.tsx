import { leadOnly } from '@/utils/newsEvidence';
import ReviewDraft from '@/components/ReviewDraft';
import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Tag } from 'antd';
import { MessageOutlined as ChatOutlined } from '@ant-design/icons';
import { newsApi } from '@/api/news';
import type { NewsArticle } from '@/types/news';
import { formatDateTime } from '@/utils/datetime';
import { formatSentimentScore } from '@/utils/sentiment';
import { ArticleMeta, ArticleReading, ArticleSignals, EvidenceNote, articleText, originalUrl } from '@/components/ArticleReading';
import { EventCategoryTag, SOURCE_LABELS } from '@/components/NewsCard';
import PageShell from '@/components/PageShell';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import SourceCheck from './SourceCheck';
import './detail.css';

function RetailSentimentPanel({ symbol }: { symbol: string }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['news-retail-sentiment', symbol],
    queryFn: () => newsApi.retailSentiment(symbol, '7d').then((r) => r.data),
    staleTime: 5 * 60_000, retry:false,
    refetchOnWindowFocus: false,
  });

  return (
    <Panel
      variant="default"
      title={
        <span>
          <ChatOutlined className="ad-icon-mr" />
          散户讨论
          <span className="ad-text-secondary ad-text-12 ad-ml-2">{symbol}</span>
        </span>
      }
      className="ad-mt-5"
      padding="md"
    >
      {isLoading ? (
        <LoadingBlock size="sm" />
      ) : isError || !data ? (
        <EmptyState
          title="暂无可用讨论"
          description="暂时无法读取该标的的讨论样本"
        />
      ) : (
        <div className="ad-flex ad-flex-col ad-gap-3">
          <div className="ad-flex ad-items-baseline ad-gap-3">
            <span className="ad-text-12 ad-text-secondary">整体情绪</span>
            <span className="ad-text-18 ad-font-medium">
              {formatSentimentScore(data.overall)}
            </span>
            <span className="ad-text-12 ad-text-tertiary">
              （-1.00 ~ +1.00；正值偏多）
            </span>
          </div>
          {(data.bull_bear_ratio?.bull != null || data.bull_bear_ratio?.bear != null) && (
            <div className="ad-flex ad-items-baseline ad-gap-3">
              <span className="ad-text-12 ad-text-secondary">多空比</span>
              <span className="ad-text-14 tabular-nums">
                {data.bull_bear_ratio?.bull ?? 0}
              </span>
              <span className="ad-text-12 ad-text-tertiary">vs</span>
              <span className="ad-text-14 tabular-nums">
                {data.bull_bear_ratio?.bear ?? 0}
              </span>
            </div>
          )}
          {typeof data.controversy === 'number' && (
            <div className="ad-flex ad-items-baseline ad-gap-3">
              <span className="ad-text-12 ad-text-secondary">分歧度</span>
              <span className="ad-text-14 tabular-nums">
                {data.controversy.toFixed(2)}
              </span>
              <span className="ad-text-12 ad-text-tertiary">（0=一致，1=分歧）</span>
            </div>
          )}
          {data.main_themes && data.main_themes.length > 0 && (
            <div className="ad-flex ad-flex-wrap ad-gap-1">
              <span className="ad-text-12 ad-text-secondary">主题</span>
              {data.main_themes.slice(0, 5).map((t, i) => (
                <Tag key={i}>{t.theme}</Tag>
              ))}
            </div>
          )}
          {data.summary && (
            <div className="ad-text-13 ad-text-secondary">
              {data.summary}
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}

export default function NewsDetail() {
  const { id } = useParams();
  return <ArticleView key={id} articleId={Number(id)} />;
}

function ArticleView({articleId}: {articleId: number}) {
  const {state} = useLocation();
  const navigate = useNavigate();
  const back = () => state?.fromList ? navigate(-1) : navigate('/news');
  const valid = Number.isSafeInteger(articleId) && articleId > 0;
  const article = useQuery({
    queryKey:['news-detail', articleId],
    queryFn: async () => (await newsApi.get(articleId)).data,
    enabled: valid, staleTime: 60000, retry:false,
  });
  const data = article.data;
  useEffect(() => {
    if (!data) return;
    const previous = document.title;
    document.title = (data.title_zh || data.title) + ' · 资讯';
    return () => { document.title = previous; };
  }, [data]);

  return <PageShell maxWidth="full" className="press-detail">
    <div className="press-return">
      <Button onClick={back}>← {state?.fromList && state.fromList !== '/news' ? '返回上一页' : '返回资讯列表'}</Button>
      {data && originalUrl(data.url) && <Button href={data.url} target="_blank" rel="noopener noreferrer">查看原文 ↗</Button>}
    </div>
    {article.isLoading ? <LoadingBlock size="lg"/> : data ? <Story item={data} /> :
      <EmptyState title={valid ? '加载资讯失败' : '无效的资讯编号'}
        action={valid && <Button onClick={() => void article.refetch()}>重试</Button>} />}
  </PageShell>;
}

function Story({item}: {item: NewsArticle}) {
  const initialCheck = new URLSearchParams(useLocation().search).get('check') === '1';
  const [checking,setChecking] = useState(initialCheck);
  const cache = useQueryClient();
  const text = articleText(item);
  const id = item.id;
  const update = (patch: Partial<NewsArticle>) => {
    cache.setQueryData<NewsArticle>(['news-detail',id], old => old ? {...old,...patch} : old);
  };
  const fetchBody = useMutation({
    mutationFn: async () => {
      const { data } = await newsApi.fetchContent(id);
      if (!data.success || !data.content?.trim()) throw new Error();
      return data;
    },
    onSuccess: data => {
      update({
        full_content: data.content,
        content_quality: undefined,
        full_content_fetched_at: data.full_content_fetched_at ?? null,
        ai_cleanup_status: data.ai_cleanup_status ?? null,
      });
      void cache.invalidateQueries({queryKey:['news-detail',id]});
    },
  });
  const translation = useMutation({
    mutationFn: async () => {
      const {data} = await newsApi.translate(id);
      if (!data.translation?.trim()) throw new Error();
      return data;
    },
    onSuccess: data => {
      update({translated_zh:data.translation, translation_generated_at:data.generated_at});
      void cache.invalidateQueries({queryKey:['news-detail',id]});
    },
  });
  const sourceLink = '/news?source=' + encodeURIComponent(item.source);
  const topicLink = '/news?event_category=' + encodeURIComponent(item.event_category || '');
  const error = translation.error as {response?:{status?:number}} | null;
  const disabled = fetchBody.isPending || translation.isPending;
  const paidOnly = ['paid_wall','vip_preview'].includes(item.content_quality ?? '');
  const noticeOnly = ['access_notice', 'notice_only'].includes(item.content_quality ?? '');
  const canTranslate = !item.link_only && !/^(zh|cn)(-|$)/i.test(item.language || '') && text.original && (!text.translation || text.stale);
  return <div className="press-grid">
    <article>
      <div className="press-kicker">
        <Link to={sourceLink}>查看同源资讯 →</Link>
        {item.event_category && <Link to={topicLink}><EventCategoryTag value={item.event_category}/> 同类资讯</Link>}
      </div>
      <h1>{item.title_zh || item.title}</h1>
      {item.title_zh && item.title !== item.title_zh && <p className="story-original">原文标题：{item.title}</p>}
      <ArticleMeta item={item}/>
      {['cn_cas_yx', 'cn_cas_office', 'cn_tj_gov', 'cn_zyshgzb'].includes(item.source) && <p className="story-original">按发布页时间收录 · <a href={item.url} target="_blank" rel="noreferrer">核对官方原文</a></p>}
      {item.source === 'uk_gov_news' && <p className="story-original">
        英国政府 · <a href={item.url} target="_blank" rel="noreferrer">核对 GOV.UK 原文及署名</a> · {' '}
        <span lang="en">Contains public sector information licensed under the{' '}
          <a href="https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/" target="_blank" rel="noreferrer">Open Government Licence v3.0</a>
        </span>
      </p>}
      {item.source === 'cn_nea' && <p className="story-original">来源为国家能源局网站 · <a href={item.url} target="_blank" rel="noreferrer">核对官方原文</a></p>}
      {item.source === 'hk_isd_zh' && <p className="story-original">来源为香港特别行政区政府新闻处 · <a href="https://data.gov.hk/sc-data/dataset/hk-isd-gnmis-gnmis/resource/70d46d9a-659e-4ee9-9e19-28b62e1e6882" target="_blank" rel="noreferrer">DATA.GOV.HK</a>，资料及知识产权归香港特区政府及有关机构所有。</p>}
      <EvidenceNote item={item}/>
      {item.evidence_reason === 'ranking_tail' && <p role="note">这条资讯混入了网页的热门排行，暂时只展示来源线索。请查看原文核对。</p>}
      {!leadOnly(item) && paidOnly && <p role="note">来源为付费或会员栏目，平台未取得可用正文。已停止自动补抓，并从圆桌证据中排除。</p>}
      {!leadOnly(item) && noticeOnly && <p role="note">来源页面仅返回声明或访问提示，未取得可用正文。该片段已排除在圆桌证据之外，请从原文入口核对。</p>}
      {!leadOnly(item) && item.content_quality === 'truncated' && <p role="note">原文栏疑似截断，当前仅供查看来源线索。</p>}
      <SourceCheck item={item} original={text.original} label={text.label} initial={initialCheck} onChange={setChecking}/>
      <ArticleReading item={item} hideSummary={checking}
        pending={translation.isPending} actions={<>
          {!noticeOnly && !paidOnly && !text.stored && originalUrl(item.url) && <Button size="small" disabled={disabled} loading={fetchBody.isPending}
            onClick={() => fetchBody.mutate()}>尝试读取正文</Button>}
          {canTranslate && (item.can_translate === false ? <span>{item.translation_restricted ? '来源声明限制 AI 使用，未生成新译文' : '当前账号未开放翻译'}</span> :
            <Button size="small" disabled={disabled} loading={translation.isPending} onClick={() => translation.mutate()}>
              {translation.isPending ? '正在翻译' : text.stale ? '更新译文' : text.stored ? '翻译已收录文本' : '翻译摘录'}
            </Button>)}
        </>} />
      {fetchBody.isError && <p role="alert">未取得可读正文，部分来源限制访问，请到原文页面阅读。</p>}
      {translation.isError && <p role="alert">{error?.response?.status === 429 ? '翻译请求达到限额，请稍后再试。'
        : error?.response?.status === 409 ? <>
          来源或译文可能已更新，或仍在处理中。
          <Button size="small" type="link" onClick={() => {
            translation.reset();
            void cache.invalidateQueries({queryKey:['news-detail',id]});
          }}>刷新内容</Button>
        </> : '翻译暂不可用，已保留原文。'}</p>}
      {!item.link_only && item.title_zh?.trim() && item.title_zh !== item.title &&
        <ReviewDraft label="核对标题译文" question="核对原题和译题的主体、语气、否定、数字、单位与时间。逐点列出偏差并给出修订。"
          evidence={[item.title, item.title_zh]} />}
      <ArticleSignals item={item} />
      {originalUrl(item.url) && <a className="press-original" href={item.url} target="_blank" rel="noopener noreferrer">到来源网站阅读原文 ↗</a>}
    </article>
    <Related item={item} checking={checking}/>
  </div>;
}

function Related({item,checking}: {item:NewsArticle;checking:boolean}) {
  const symbols = item.symbols ?? [];
  const [selected, setSelected] = useState('');
  const [discuss, setDiscuss] = useState(false);
  const code = symbols.find(s => s.symbol === selected)?.symbol || (symbols.length === 1 ? symbols[0].symbol : '');
  const topic = item.event_category !== 'other' && item.event_category;
  const related = useQuery({
    enabled:!checking,
    queryKey: ['news-reading',item.id,code,topic,item.source],
    queryFn: async () => (await newsApi.list({
      page:1, page_size:6, compact:true,
      ...(code ? {symbol:code} : topic ? {event_category:[topic]} : {source:item.source}),
    })).data.items.filter(a => a.id !== item.id).slice(0,5),
    staleTime:60000, retry:false,
  });
  return <aside>
    <section><h2>关联标的</h2>
      {!symbols.length && <p>未找到有可靠依据的标的关联。</p>}
      {symbols.map(s => <div key={s.symbol} className="press-symbol">
        <Link to={'/instruments/' + encodeURIComponent(s.symbol)}>{s.name_zh || s.name} {s.symbol} ↗</Link>
        <small>{s.match_type === 'us_issuer' ? '实体名称' : s.match_type === 'filing_metadata' ? '公告标的' :
          s.symbol.endsWith('.US') ? '原文明确代码' : '文中提及'}</small>
        {symbols.length > 1 && <button type="button" aria-pressed={code === s.symbol}
          onClick={() => {setSelected(code === s.symbol ? '' : s.symbol);setDiscuss(false);}}>{checking?'选择标的':'相关资讯'}</button>}
      </div>)}
      {code && <div className="press-symbol-tools">
        <Link to={'/research-desk?symbol='+encodeURIComponent(code)}>起草跟踪判断</Link>
        <Link to={'/news?symbol=' + encodeURIComponent(code)}>全部标的资讯</Link>
        <Link to={'/sentiment?tab=instrument&code=' + encodeURIComponent(code)}>情绪样本</Link>
        <button type="button" aria-expanded={discuss} onClick={() => setDiscuss(!discuss)}>近七日讨论</button>
      </div>}
      {discuss && code && <RetailSentimentPanel symbol={code}/>}
    </section>
    {!checking && <section>
      <h2>{code ? code + ' · 最新资讯' : topic ? '同类事件 · 最新' : '同一来源 · 最新'}</h2>
      {related.isLoading ? <LoadingBlock size="sm"/> : related.isError ?
        <Button onClick={() => void related.refetch()}>重试加载相关资讯</Button> :
        !related.data?.length ? <p>暂无其他条目</p> :
        related.data.map(row => <Link key={row.id} className="press-related" to={'/news/' + row.id} state={{fromList:'/news/' + item.id}}>
          {row.title_zh || row.title}
          <small>{leadOnly(row) && '仅线索 · '}{SOURCE_LABELS[row.source]?.label || row.source} {formatDateTime(row.published_at,'MM-DD HH:mm','')}</small>
        </Link>)}
    </section>}
  </aside>;
}
