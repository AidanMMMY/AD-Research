import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import client from '@/api/client';
import { useAuthStore } from '@/stores/auth';
import { FullSearch, PeriodicalReader, ReprintReader, type Shelf, type OpenPage } from './PeriodicalReader';
import index2013 from './yanhuang2013.json';
import index2015 from './yanhuang2015.json';
import index2016 from './yanhuang2016.json';
import { Link, useSearchParams } from 'react-router-dom';
import series from './yanhuangReprints.json';
import issues from './yanhuangIssues.json';

const catalog = Object.entries(issues);
const years = [...new Set(catalog.map(([id]) => id.slice(0, 4)))];
const base = 'https://archive.org/download/yanhuang-chunqiu-1991-2016/';

const pdf = (id: string) => base + encodeURIComponent('Yanhuang Chunqiu 炎黄春秋 ' + id + '.pdf');

type Entry = {
  issue: number;
  printed: number;
  title: string;
  credit: string;
  toc: number;
  pdfPage?: number;
  tocTitle?: string;
  annualIssue?: number;
  annualPrinted?: number;
  note?: string;
};

const indexes: Partial<Record<string, Entry[]>> = {
  '2013': index2013, '2015': index2015, '2016': index2016,
};

function Contents({year, entries, shelf, open}: {year: string; entries: Entry[]; shelf?: Shelf; open: OpenPage}) {
  const eachIssue = year === '2016';
  const issuePdf = (issue: number) => pdf(year + '-' + String(issue).padStart(2, '0'));
  const numbers = [...new Set(entries.map(row => row.issue))].sort((a, b) => a - b);
  const [query, setQuery] = useState('');
  const [issue, setIssue] = useState('');
  const matches = entries.filter(row => (!issue || String(row.issue) === issue)
    && [row.title, row.credit, row.tocTitle].some(value => value?.includes(query.trim())));
  return <section className="issue-contents" aria-label={year + ' 年篇目'}>
    <h2>{year} 年篇目</h2>
    <p>{eachIssue ? '取自第 1–7 期各期目录，题名有出入时并列显示。' : '取自第 12 期卷末总目。期号和页码有出入时，以原刊为准。'}
      已定位 {entries.filter(row => row.pdfPage).length} 条原页。</p>
    <div className="issue-picker">
      <input type="search" placeholder="搜索题名或署名" aria-label="搜索题名或署名"
        value={query} onChange={e => setQuery(e.target.value)}/>
      <select aria-label="限定期号" value={issue} onChange={e => setIssue(e.target.value)}>
        <option value="">全部已收录期号</option>
        {numbers.map(i => <option key={i} value={i}>第 {i} 期</option>)}
      </select>
      <span role="status">{matches.length} 条</span>
    </div>
    {matches.length === 0 && <p>未匹配题录。可选择全部期号或缩短关键词。</p>}
    {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- Keyboard scroll target for the bounded list in WebKit. */}
    <div className="issue-results" role="region" aria-label="篇目搜索结果" tabIndex={0}>
    {matches.map(row => <div className="issue-record" key={row.issue + '-' + row.printed + row.title}>
      <span>第 {row.issue} 期 · {row.pdfPage ? '第 ' + row.printed + ' 页' : '页码待核'}</span>
      {row.pdfPage && shelf?.issues.some(i=>i.id===year+'-'+String(row.issue).padStart(2,'0')) ?
      <button className="yh-title" onClick={e=>open(year+'-'+String(row.issue).padStart(2,'0'),row.pdfPage!,e.currentTarget)}>
        {row.title} · 站内阅读
        {row.tocTitle && <span className="issue-variant">目录题名「{row.tocTitle}」</span>}
        {row.annualIssue && <span className="issue-variant">年度索引原标第 {row.annualIssue} 期</span>}
        {row.annualPrinted && <span className="issue-variant">年度索引原标第 {row.annualPrinted} 页</span>}
      </button> :
      <a target="_blank" rel="noopener noreferrer"
        href={issuePdf(row.issue) + (row.pdfPage ? '#page=' + row.pdfPage : '')}>
        {row.title} · {row.pdfPage ? '看原页' : '打开整期'}
        {row.tocTitle && <span className="issue-variant">目录题名「{row.tocTitle}」</span>}
        {row.annualIssue && <span className="issue-variant">年度索引原标第 {row.annualIssue} 期</span>}
        {row.annualPrinted && <span className="issue-variant">年度索引原标第 {row.annualPrinted} 页</span>}
        {row.note && <span className="issue-variant">{row.note}</span>}
      </a>}
      <span>{row.credit || '署名待核'}</span>
      <a target="_blank" rel="noopener noreferrer" href={issuePdf(eachIssue ? row.issue : 12) + '#page=' + row.toc}>{eachIssue ? '核对目录' : '核对总目'}</a>
    </div>)}
    </div>
  </section>;
}

export default function YanhuangArchive() {
  const id = useAuthStore(s=>s.user?.id);
  const session = useAuthStore(s=>s.session);
  return <Archive key={String(id)+'-'+session} signedIn={!!id}/>;
}

function Archive({signedIn}:{signedIn:boolean}) {
  const [shelf,setShelf]=useState<Shelf>();
  const [failed,fail]=useState(false);
  const [attempt,retry]=useState(0);
  const origin=useRef<HTMLElement|null>(null);
  const navigate=useNavigate();
  useEffect(()=>{
    if(!signedIn) return;
    const controller=new AbortController();
    client.get<Shelf>('/yanhuang/catalog',{signal:controller.signal}).then(({data})=>{
      if (!controller.signal.aborted && data.revision && data.issues.length) setShelf(data);
    }).catch(()=>{if(!controller.signal.aborted) fail(true);});
    return ()=>controller.abort();
  },[signedIn,attempt]);
  const [params, setParams] = useSearchParams();
  const reprint=shelf?.reprints?.find(r=>r.id===params.get('reprint'));
  const issue=shelf?.issues.find(i=>i.id===params.get('issue'));
  const n=Number(params.get('leaf'));
  const valid=!!reprint || !!(issue && Number.isInteger(n) && n>0 && n<=issue.pages);
  const read=(id:string, trigger:HTMLElement)=>{
    origin.current=trigger;
    const next=new URLSearchParams(params);
    next.delete('issue');next.delete('leaf');
    next.set('reprint',id);
    setParams(next);
  };
  const show=(id:string,page:number,replace:boolean)=>{
    const next=new URLSearchParams(params);
    next.delete('reprint');
    next.set('issue',id);
    next.set('leaf',String(page));
    setParams(next,{replace});
  };
  const open:OpenPage=(id,page,trigger)=>{
    origin.current=trigger;
    show(id,page,false);
  };
  const back=()=>{
    if(origin.current) {navigate(-1);return;}
    const next=new URLSearchParams(params);
    next.delete('issue');next.delete('leaf');next.delete('reprint');
    setParams(next,{replace:true});
  };
  useLayoutEffect(()=>{
    if(!valid && origin.current) {
      const element=origin.current;
      origin.current=null;
      element.focus({preventScroll:true});
      element.scrollIntoView({block:'center'});
    }
  },[valid]);
  const selected = params.get('year') || '2015';
  const year = years.includes(selected) ? selected : years[0];
  const index = years.indexOf(year);
  const entries = indexes[year];
  const volumes = catalog.filter(([id]) => id.startsWith(year + '-'));
  const to = (value: string) => {
    const next = new URLSearchParams(params);
    next.set('year', value);
    return next;
  };
  return <>
    {reprint && shelf && <ReprintReader revision={shelf.revision} item={reprint} back={back}/>}
    {valid && !reprint && issue && shelf && <PeriodicalReader shelf={shelf} issue={issue} n={n} source={pdf(issue.id)}
      go={page=>show(issue.id,page,true)} back={back}/>}
    <div hidden={!!valid}>
    <h1>炎黄春秋</h1>
    {failed && <p role="alert">站内阅览暂不可用。<button onClick={()=>{fail(false);retry(attempt+1);}}>重试</button></p>}
    {shelf && (params.has('issue') || params.has('reprint')) && !valid && <p role="alert">未找到此期、页码或转载文章。<button onClick={back}>回到过刊</button></p>}
    {shelf && <FullSearch shelf={shelf} open={open} read={read}/>}
    <p>1991 年创刊至 2015 年共 285 期，另有 2016 年第 1–7 期。选择年份，点期号在新窗口查阅外部馆藏 PDF。</p>
    <div className="issue-picker">
      <label>刊年
        <select value={year} onChange={event => setParams(to(event.target.value))}>
          {years.map(y => <option key={y} value={y}>{y} 年</option>)}
        </select>
      </label>
      {index > 0 && <Link to={{search: to(years[index - 1]).toString()}}>上一年</Link>}
      {index + 1 < years.length && <Link to={{search: to(years[index + 1]).toString()}}>下一年</Link>}
    </div>
    <p role="status">{year} 年 · {volumes.length} 期</p>
    {year === '2016' && <p>第 8–12 期暂未取得可核验的公开原刊。可查询
      <a href="https://ci.nii.ac.jp/ncid/AA11443927" target="_blank" rel="noopener noreferrer">图书馆馆藏记录</a>。</p>}
    {year==='2016' && <section className="yh-search">
      <h2>转载单篇</h2>
      <p>按转载网页所注期号收录，保留转载版本，未与纸刊逐字比对。以下篇目不计入整期馆藏。</p>
      <ol>{series.map(r=><li key={r.id}>
        {shelf?.reprints?.some(v=>v.id===r.id) ?
        <button className="yh-result" onClick={e=>read(r.id,e.currentTarget)}>
          <span>第 {Number(r.id.slice(-2))} 期 · 中共中央党史和文献研究院网站 · {r.posted}</span>{r.title}
        </button> :
        <a className="yh-result" href={r.source} target="_blank" rel="noopener noreferrer">
          <span>第 {Number(r.id.slice(-2))} 期 · 中共中央党史和文献研究院网站 · {r.posted}</span>{r.title} ↗
        </a>}
      </li>)}</ol>
    </section>}
    {entries && <Contents key={year} year={year} entries={entries} shelf={shelf} open={open}/>}
    <h2>整期查阅</h2>
    <ul className="issue-shelf">
      {volumes.map(([id, bytes]) => <li key={id}>
        {shelf?.issues.some(i=>i.id===id) && <button className="yh-read" onClick={e=>open(id,1,e.currentTarget)}>站内读第 {Number(id.slice(-2))} 期</button>}
        <a href={pdf(id)}
          target="_blank" rel="noopener noreferrer">
          <span>{year} 年{ id === '1991-01' && ' · 创刊号' }</span>
          <strong>第 {Number(id.slice(-2))} 期</strong>
          <span>PDF · {(bytes / 1048576).toFixed(1)} MiB ↗</span>
        </a>
      </li>)}
    </ul>
    <p>2013、2015、2016 年提供篇目检索。全文请以原刊为准。若文件无法打开，可查
      <a href="https://archive.org/details/yanhuang-chunqiu-1991-2016" target="_blank" rel="noopener noreferrer">馆藏总目</a>。
    </p>
    </div>
  </>;
}
