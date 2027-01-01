import YanhuangArchive from './YanhuangArchive';
import { Link, useSearchParams } from 'react-router-dom';
import PageShell from '@/components/PageShell';
import KnowledgeFeed from '../Learning/KnowledgeFeed';
import MyBookmarks from '../Learning/MyBookmarks';
import '../Learning/styles.css';
import './reading.css';

export default function DeepReading() {
  const [params] = useSearchParams();
  const bookmarks = params.get('view') === 'bookmarks';
  const archive = params.get('view') === 'yanhuang';
  const destination = (saved: boolean) => {
    const next = new URLSearchParams(params);
    next.delete('year');
    next.delete('issue');
    next.delete('leaf');
    if (saved) next.set('view','bookmarks');
    else next.delete('view');
    return {pathname:'/deep-reading', search:next.toString()};
  };
  return <PageShell className="wire-reading" maxWidth="full">
    <nav aria-label="深度阅读栏目" className="wire-reading-tools">
      <Link to={destination(false)} aria-current={!bookmarks && !archive?'page':undefined}>主题文章</Link>
      <Link to={destination(true)} aria-current={bookmarks?'page':undefined}>深读收藏</Link>
      <Link to="/deep-reading?view=yanhuang" aria-current={archive?'page':undefined}>杂志过刊</Link>
    </nav>
    {archive ? <YanhuangArchive/> : <>
    <h1>{bookmarks?'深读收藏':'从一个主题读下去'}</h1>
    <p>{bookmarks?'你在深度阅读和原知识库收藏的文章都在这里，按收藏时间倒序排列。':
      '近 90 天的研究文章与方法解读。主题和难度按来源划分。点标题展开，点书签存入「深读收藏」。'}</p>
    {bookmarks?<MyBookmarks/>:<KnowledgeFeed/>}
    </>}
  </PageShell>;
}
