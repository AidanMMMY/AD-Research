import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { DownOutlined } from '@ant-design/icons';
import client from '@/api/client';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { formatDateTime } from '@/utils/datetime';

import './newsroom.css';

const stages = {
  received: '新收录', fetching: '获取正文中', stored: '正文已入库',
  translating: '翻译中', title: '标题已译', body: '内容已译',
};
type Observation = {id:number; kind:keyof typeof stages; title:string; source:string; at:string};
type Feed = {observed_at:string; items:Observation[]};
const running = (item:Observation) => item.kind==='fetching'||item.kind==='translating';
const stamp = (item:Observation) => [item.kind,item.id,item.at].join('-');

function Entry({item,fresh}:{item:Observation;fresh:boolean}) {
  return <Link state={{fromList:'/dashboard'}} to={'/news/'+item.id} className="press-entry" data-new={fresh} title={item.title}>
    <b data-busy={running(item)}>{stages[item.kind]}</b>
    <span dir="auto">{item.title}</span>
    <small>{SOURCE_LABELS[item.source]?.label||item.source||'来源未标注'}</small>
    <time dateTime={item.at}>{formatDateTime(item.at,'HH:mm:ss')}</time>
  </Link>;
}

export default function Newsroom(){
  const [expanded, setExpanded] = useState(false);
  const {data,dataUpdatedAt,isError,isPending} = useQuery({
    queryKey:['news','newsroom'],
    queryFn:async({signal})=>(await client.get<Feed>('/news/newsroom',{signal,timeout:6000})).data,
    retry:false, refetchInterval: query => query.state.status==='error'?60000:10000,
    refetchIntervalInBackground:false, staleTime:5000,
  });
  // A stale browser tab must never keep displaying a running job indefinitely.
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{
    const sync=()=>setNow(Date.now());
    const timer=window.setTimeout(sync,Math.max(0,dataUpdatedAt+22000-Date.now()));
    document.addEventListener('visibilitychange',sync);
    return ()=>{window.clearTimeout(timer);document.removeEventListener('visibilitychange',sync);};
  },[dataUpdatedAt]);
  const stale=isError||now-dataUpdatedAt>=22000;
  const items=!stale&&data ? data.items : [];
  const track=useRef<HTMLOListElement>(null);
  const header=useRef<HTMLButtonElement>(null);
  const previous=useRef<Set<string>>();
  const anchor=useRef<{key:string;offset:number}>();
  const current=useRef<string>();
  // Keep the reader's place as the server prepends or retires events.
  function remember(){
    const list=track.current;
    if(!list) return;
    const top=list.getBoundingClientRect().top;
    const first=Array.from(list.children).find(row=>row.getBoundingClientRect().bottom>top);
    anchor.current=list.scrollTop>0&&first?{key:first.id,offset:first.getBoundingClientRect().top-top}:undefined;
  }
  useLayoutEffect(()=>{
    const list=track.current;
    const a=anchor.current;
    const focusKey=current.current;
    const rows=Array.from(list?.children??[]);
    if(list && a){
      const row=rows.find(x=>x.id===a.key);
      if(row) list.scrollTop+=row.getBoundingClientRect().top-list.getBoundingClientRect().top-a.offset;
    }
    if(focusKey){
      const link=rows.find(x=>x.id===focusKey)?.querySelector('a');
      if(!link) header.current?.focus({preventScroll:true});
      else if(list){
        const box=link.getBoundingClientRect(), outer=list.getBoundingClientRect();
        if(box.bottom>outer.bottom) list.scrollTop+=box.bottom-outer.bottom;
        if(box.top<outer.top) list.scrollTop+=box.top-outer.top;
      }
    }
    remember();
    previous.current=data&&!stale?new Set(data.items.map(stamp)):undefined;
  },[data,stale,expanded]);
  return <section className="press-wire" aria-label="编辑部动态">
    <div className="press-line">
      <h2><i aria-hidden="true" data-active={!!items.length}/>编辑部动态</h2>
      <div className="press-clock">
        <span>最近 15 分钟选录{items.length?' · '+items.length+' 条':''}</span>
        {data?.observed_at&&!stale&&<time dateTime={data.observed_at}>北京时间 {formatDateTime(data.observed_at,'HH:mm:ss')} 刷新</time>}
      </div>
      <button ref={header} type="button" aria-expanded={expanded} aria-controls="recent-news-work"
        onClick={()=>setExpanded(v=>!v)}>{expanded?'收起':'处理记录'} <DownOutlined /></button>
    </div>
    <div id="recent-news-work" data-expanded={expanded}>
      {expanded&&<p>每 10 秒刷新，时间为北京时间。进行中的任务优先显示，译文可能仅含摘录。
        {' '}<Link to="/news">全部资讯 →</Link></p>}
      {items.length?<ol ref={track} data-expanded={expanded} onScroll={remember}
        onBlur={()=>{current.current=undefined;}}>
        {items.map(item=>{
          const key=stamp(item);
          return <li key={key} id={'event-'+key} onFocus={e=>{current.current=e.currentTarget.id;}}>
            <Entry item={item} fresh={!!previous.current&&!previous.current.has(key)}/>
          </li>;
        })}
      </ol>:<p role="status">{isPending?'正在读取处理记录…':stale?'动态暂不可用':'近 15 分钟暂无处理记录'}</p>}
    </div>
  </section>;
}
