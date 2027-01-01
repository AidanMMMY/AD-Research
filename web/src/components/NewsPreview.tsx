import { useIsMobile } from '@/hooks/useBreakpoint';
import { Link, useLocation } from 'react-router-dom';
import type { NewsArticle } from '@/types/news';
import { ArticleReading, EvidenceNote, originalUrl } from './ArticleReading';
import { NewsSymbolChip } from './NewsCard';
import './news-preview.css';

export default function NewsPreview({article, id, onClose, onReadFull, onPickSymbol, loading, failed, showSummary}: {
  article: NewsArticle; id:string; onClose: () => void; onReadFull: () => void;
  onPickSymbol?: (sym:string) => void; loading?: boolean; failed?: boolean; showSummary?:boolean;
}) {
  const mobile = useIsMobile();
  const location = useLocation();
  const source = originalUrl(article.url);
  return <section id={id} aria-label="资讯速读" className="news-preview"
    onKeyDownCapture={e => {if (e.key === 'Escape') {e.stopPropagation(); onClose();}}}>
    {article.title_zh && article.title_zh !== article.title && <div className="story-original">原文标题：{article.title}</div>}
    <EvidenceNote item={article}/>
    {loading ? <p role="status">正在读取文章…</p> : failed ?
      <p role="alert">预览暂不可用，可在详情页重试。</p> :
      <ArticleReading key={article.id} item={article} preview={mobile ? 128 : 220} hideSummary={!showSummary} />}
    {onPickSymbol && !!article.symbols?.length && <div className="story-instruments">
      {article.symbols.slice(0,4).map(s => <NewsSymbolChip key={s.symbol} {...s} onPickSymbol={onPickSymbol} />)}
    </div>}
    <div className="news-preview__actions">
      <Link to={'/news/' + article.id} state={{fromList:location.pathname}} onClick={onReadFull}>站内详情 →</Link>
      {source && <a href={source} target="_blank" rel="noopener noreferrer">来源网站 ↗</a>}
      <button type="button" onClick={onClose}>收起 ↑</button>
    </div>
  </section>;
}
