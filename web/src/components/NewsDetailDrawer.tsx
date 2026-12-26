import { createPortal } from 'react-dom';
import { useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { Button, Space } from 'antd';
import type { NewsArticle } from '@/types/news';
import DetailDrawer from './DetailDrawer';
import { ArticleMeta, ArticleReading, ArticleSignals, originalUrl } from './ArticleReading';
import { EventCategoryTag, NewsSymbolChip } from './NewsCard';

export default function NewsDetailDrawer({article, onClose, onPickSymbol, onRead, loading, failed}: {
  article: NewsArticle | null; onClose: () => void; onPickSymbol: (sym:string) => void;
  onRead?: (article: NewsArticle) => void; loading?: boolean; failed?: boolean;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  useEffect(() => {
    if (article) onRead?.(article);
  }, [article?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  return createPortal(<DetailDrawer open={!!article} onClose={onClose}
    title={article?.title_zh || article?.title} ariaLabel="资讯详情"
    footer={article && <Space wrap>
      <Button type="primary" onClick={() => navigate('/news/' + article.id, {state:{fromList:location.pathname}})}>打开完整页面</Button>
      {originalUrl(article.url) && <Button href={article.url} target="_blank" rel="noopener noreferrer">查看原文 ↗</Button>}
    </Space>}>
    {article && <>
      <ArticleMeta item={article} />
      {article.title_zh && article.title_zh !== article.title && <p className="story-original">原文标题：{article.title}</p>}
      {loading ? <p role="status">正在读取文章…</p> : failed ?
        <p role="alert">文章读取失败，请在完整页面重试。</p> :
        <ArticleReading key={article.id} item={article} />}
      <ArticleSignals item={article}/>
      <EventCategoryTag value={article.event_category}/>
      <div className="story-instruments">
        {article.symbols?.map(s => <NewsSymbolChip key={s.symbol} {...s} onPickSymbol={sym => {onClose();onPickSymbol(sym);}} />)}
      </div>
    </>}
  </DetailDrawer>,document.body);
}
