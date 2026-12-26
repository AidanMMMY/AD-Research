import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import client from '@/api/client';
import { SOURCE_LABELS } from '@/components/NewsCard';
import type { NewsArticle } from '@/types/news';
import { formatDateTime } from '@/utils/datetime';

export function groupHeadlines(items: NewsArticle[]) {
  const articles: NewsArticle[]=[];
  const groups=new Map<number,NewsArticle[]>();
  const leaders=new Map<number,NewsArticle>();
  for (const item of items) {
    const key=item.duplicate_of || item.id;
    const lead=leaders.get(key);
    if (!lead || Math.abs(Date.parse(lead.published_at)-Date.parse(item.published_at))>48*3600000) {
      articles.push(item);
      leaders.set(key,item);
    } else {
      const others=groups.get(lead.id) || [];
      others.push(item);
      groups.set(lead.id,others);
    }
  }
  return {articles,groups};
}
const numbers=(s:string)=>s?.match(/[+-]?\d[\d,.]*[%万亿]?/g)?.join('、') || '';
const stamp=(t:string)=>formatDateTime(t,'MM-DD HH:mm','未知');
export function RelatedHeadlines({item,others}:{item:NewsArticle;others?:NewsArticle[]}) {
  if (!others?.length) return null;
  const diffs=others.some(a=>numbers(a.title)!==numbers(item.title));
  return <details className="news-origin">
    <summary>另有 {others.length} 条近似报道{diffs?' · 标题数字不同，需核对口径':''}</summary>
    <p>按已加载的相似稿件归组，不能作为独立佐证。当前原题 · {item.title}</p>
    {others.map(a=><p key={a.id}><Link to={'/news/'+a.id} state={{fromList:'/news'}}>
      {stamp(a.published_at)}　{SOURCE_LABELS[a.source]?.label || a.source} · {a.title} →</Link></p>)}
  </details>;
}
type Slice={truncated:boolean;items:{id:number;title:string;source:string;published:string;received:string}[]};
export function Replay({source,query}:{source?:string;query:string}) {
  const [value,setValue]=useState('');
  const [params,setParams]=useState<{at:string;source?:string;q?:string}>();
  const result=useQuery({queryKey:['news-replay',params],enabled:!!params,retry:false,staleTime:60000,
    queryFn:async()=>(await client.get<Slice>('/news/replay',{params})).data});
  return <details className="news-origin">
    <summary>按收录时间回看</summary>
    <p>独立查询所选时点前 24 小时内已发布且已收录的原题。只沿用来源和关键词，不带入后来的评分、摘要或翻译。标题可能被原站修订。</p>
    <form onSubmit={e=>{e.preventDefault(); if(value)setParams({at:value+':00+08:00',source,q:query.trim() || undefined});}}>
      <label>北京时间 <input type="datetime-local" required value={value} onChange={e=>setValue(e.target.value)}/></label>
      <button type="submit">查看当时资料</button>
    </form>
    {params && <p>{params.at.slice(0,16).replace('T',' ')} 前 · {params.source||'全部来源'} · {params.q||'全部原题'}</p>}
    {result.isFetching && <p>正在查询…</p>}
    {result.isError && <p role="alert">读取失败，请核对时间并重试。<button onClick={()=>void result.refetch()}>重试</button></p>}
    {result.data && <>
      <p>{result.data.truncated?'仅列最近 30 条':result.data.items.length?'共 '+result.data.items.length+' 条':'无符合条件的记录，无法区分未收录和当时无更新'} · 打开详情将显示当前版本</p>
      {result.data.items.map(a=><p key={a.id}><small>{stamp(a.published)} 发布 · {stamp(a.received)} 收录 · {SOURCE_LABELS[a.source]?.label||a.source}</small>　<Link state={{fromList:'/news'}} to={'/news/'+a.id}>{a.title}</Link></p>)}
    </>}
  </details>;
}
