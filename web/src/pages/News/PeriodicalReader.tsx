import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import client from '@/api/client';
import './periodical.css';

type Issue = { id: string; pages: number; readable: number; ocr: number };
type Reprint = { id:string; title:string; source:string; posted:string };
export type Shelf = { revision: string; issues: Issue[]; reprints?: Reprint[] };
export type OpenPage = (id: string, page: number, origin: HTMLElement) => void;
type Hit = { issue: string; n: number; heading: string; before: string; match: string; after: string };
type ExtraHit = Pick<Hit, 'before'|'match'|'after'> & {id:string};
type Results = { reprints?:ExtraHit[]; total: number; items: Hit[]; limit: number };
type Query = { text: string; year: number | null; offset: number };
const describe = (id: string) => id.slice(0, 4) + ' 年第 ' + Number(id.slice(-2)) + ' 期';
const privateQuery = { gcTime: 0, retry: false, refetchOnWindowFocus: false } as const;

export function FullSearch({shelf, open, read}: {shelf: Shelf; open: OpenPage; read:(id:string, origin:HTMLElement)=>void}) {
  const [query, setQuery] = useState<Query>();
  const [message, warn] = useState('');
  const form = useRef<HTMLFormElement>(null);
  const years = Array.from(new Set(shelf.issues.map(i => i.id.slice(0,4))));
  const {data, isFetching, isError, refetch} = useQuery({
    ...privateQuery, queryKey: ['periodical-search',shelf.revision,query], enabled: !!query,
    queryFn: async ({signal}) => (await client.post<Results>('/yanhuang/'+shelf.revision+'/search',query,{signal})).data,
  });
  function move(delta: number) {
    if (!query) return;
    setQuery({...query, offset: query.offset+delta});
    form.current?.scrollIntoView({block:'start'});
    form.current?.querySelector('input')?.focus({preventScroll:true});
  }
  return <section className="yh-search" aria-label="过刊全文检索">
    <h2>全文检索</h2>
    <p>私藏 · {shelf.issues.length} 期 · {shelf.issues.reduce((sum,i) => sum+i.readable,0).toLocaleString('zh-CN')} 页有检索文字。原刊按页列出，含目录。{!!shelf.reprints?.length && <>另收 {shelf.reprints.length} 篇机构转载，单独列出。</>}扫描识别可能漏字，引用请核原页。</p>
    <form ref={form} onChange={() => {warn('');setQuery(undefined);}} onSubmit={e => {
      e.preventDefault();
      const fields = new FormData(e.currentTarget);
      const text = String(fields.get('keyword')).trim();
      if (Array.from(text.replace(/\s/g,'')).length < 2) {warn('请输入至少两个字符');return;}
      warn('');
      setQuery({text,year:Number(fields.get('period')) || null,offset:0});
    }}>
      <input name="keyword" type="search" maxLength={80} autoComplete="off" aria-label="原刊全文关键词" placeholder="搜索原刊正文，如「物价闯关」"/>
      <select name="period" aria-label="全文检索年份">
        <option value="">全部已索引年份</option>
        {years.map(y=><option key={y} value={y}>{y} 年</option>)}
      </select>
      <button type="submit" disabled={isFetching}>搜全文</button>
    </form>
    {message && <p role="alert">{message}</p>}
    {isFetching && <p role="status">正在检索原刊…</p>}
    {isError && <p role="alert">检索未完成。<button onClick={()=>void refetch()}>重试</button></p>}
    {data && query && <>
      {!!data.reprints?.length && <>
        <p role="status">转载单篇 · 命中 {data.reprints.length} 篇</p>
        <ol>{data.reprints.map(hit=><li key={hit.id}>
          <button className="yh-result" onClick={e=>read(hit.id,e.currentTarget)}>
            <span>{describe(hit.id)} · {shelf.reprints?.find(r=>r.id===hit.id)?.title}</span>
            {hit.before}<mark>{hit.match}</mark>{hit.after}
          </button>
        </li>)}</ol>
      </>}
      <p role="status">{data.total ? '命中 '+data.total+' 页 · 当前 '+(query.offset+1)+'–'+(query.offset+data.items.length) : data.reprints?.length ? '整期原刊没有命中。' : '未在已索引文字中找到。可缩短关键词或换个年份。'}</p>
      <ol>{data.items.map(hit=><li key={hit.issue+':'+hit.n}>
        <button className="yh-result" onClick={e=>open(hit.issue,hit.n,e.currentTarget)}>
          <span>{describe(hit.issue)} · PDF 第 {hit.n} 页{hit.heading && ' · 本页起篇「'+hit.heading+'」'}</span>
          {hit.before}<mark>{hit.match}</mark>{hit.after}
        </button>
      </li>)}</ol>
      {data.total>data.limit && <div className="yh-actions">
        <button disabled={!query.offset} onClick={()=>move(-data.limit)}>上一组</button>
        <button disabled={query.offset+data.limit>=data.total} onClick={()=>move(data.limit)}>下一组</button>
      </div>}
    </>}
  </section>;
}

function Facsimile({url,label}: {url:string;label:string}) {
  const picture=useRef<HTMLImageElement>(null);
  const [large,zoom]=useState(false);
  const [failed,fail]=useState(false);
  const image=useQuery({...privateQuery,queryKey:['periodical-image',url],queryFn:async ({signal})=>
    (await client.get<Blob>(url+'/image',{signal,responseType:'blob'})).data});
  useEffect(()=>{
    if (!image.data || !picture.current) return;
    const object=URL.createObjectURL(image.data);
    picture.current.src=object;
    return ()=>URL.revokeObjectURL(object);
  },[image.data,failed]);
  if (image.isError || failed) return <p role="alert">原页加载失败。可切换到文字或打开馆藏 PDF。<button onClick={()=>{fail(false);void image.refetch();}}>重试</button></p>;
  return image.data ? <div className="yh-paper">
    <button className={large?'is-large':''} onClick={()=>zoom(!large)} aria-label={large?'适应宽度':'放大原页'}>
      <img alt={label} ref={picture} onError={()=>fail(true)}/>
    </button>
  </div> : <p role="status">正在打开原页…</p>;
}

export function PeriodicalReader({shelf,issue,n,go,back,source}: {
  shelf:Shelf; issue:Issue; n:number; go:(n:number)=>void; back:()=>void; source:string;
}) {
  const [textMode,toggle] = useState(false);
  const title=useRef<HTMLHeadingElement>(null);
  const url='/yanhuang/'+shelf.revision+'/'+issue.id+'/'+n;
  const {data,isError,refetch}=useQuery({...privateQuery,queryKey:['periodical-text',url],queryFn:async({signal})=>
    (await client.get<{body:string;heading:string}>(url,{signal})).data});
  useLayoutEffect(()=>{
    title.current?.focus({preventScroll:true});
    title.current?.scrollIntoView({block:'start'});
  },[url]);
  const label=describe(issue.id)+' · PDF 第 '+n+' 页';
  const controls=<div className="yh-step">
    <button disabled={n===1} onClick={()=>go(n-1)}>上一页</button>
    <label>PDF 页 <select aria-label="跳到 PDF 页" value={n} onChange={e=>go(Number(e.target.value))}>
      {Array.from({length:issue.pages},(_,i)=><option key={i} value={i+1}>{i+1}</option>)}
    </select> / {issue.pages}</label>
    <button disabled={n===issue.pages} onClick={()=>go(n+1)}>下一页</button>
  </div>;
  return <article className="yh-reader">
    <h2 tabIndex={-1} ref={title}>{label}</h2>
    <div className="yh-actions">
      {controls}
      <button onClick={back}>返回检索</button>
      <button onClick={()=>toggle(!textMode)}>{textMode?'看原页':'读文字'}</button>
      <a href={source+'#page='+n} target="_blank" rel="noopener noreferrer">馆藏 PDF ↗</a>
    </div>
    {data?.heading && <strong>本页起篇 · {data.heading}</strong>}
    <p>{issue.ocr?'扫描识别':'PDF 文字层'}可能缺字或串栏。{textMode?'文字仅供查找，请核对原页。':'点击原页可放大或还原。'}</p>
    {textMode ? <div className="yh-transcript">
      {isError ? <p role="alert">文字加载失败。<button onClick={()=>void refetch()}>重试</button></p> :
        !data ? '正在读取文字…' : data.body || '这一页没有可检索文字，请看原页。'}
    </div> : <Facsimile key={url} url={url} label={label}/>}
    <div className="yh-actions">{controls}<button onClick={back}>返回检索</button></div>
  </article>;
}


export function ReprintReader({revision,item,back}: {revision:string;item:Reprint;back:()=>void}) {
  const title=useRef<HTMLHeadingElement>(null);
  const {data,isError,refetch}=useQuery({...privateQuery,queryKey:['periodical-reprint',revision,item.id],
    queryFn:async({signal})=>(await client.get<Reprint & {body:string}>('/yanhuang/'+revision+'/reprint/'+item.id,{signal})).data});
  useLayoutEffect(()=>{
    title.current?.focus({preventScroll:true});
    title.current?.scrollIntoView({block:'start'});
  },[item.id]);
  return <article className="yh-reader">
    <h2 tabIndex={-1} ref={title}>{item.title}</h2>
    <p>{describe(item.id)} · 单篇转载 · 中共中央党史和文献研究院网站标示日期 {item.posted}</p>
    <div className="yh-actions"><button onClick={back}>返回检索</button>
      <a target="_blank" rel="noopener noreferrer" href={item.source}>核对转载原文 ↗</a>
    </div>
    {isError ? <p role="alert">未能读取转载正文。<button onClick={()=>void refetch()}>重试</button></p> :
      !data ? <p role="status">正在读取正文…</p> :
      <div className="yh-transcript">{data.body.startsWith(item.title+'\n') ? data.body.slice(item.title.length).trimStart() : data.body}</div>}
    <div className="yh-actions"><button onClick={back}>返回检索</button></div>
  </article>;
}
