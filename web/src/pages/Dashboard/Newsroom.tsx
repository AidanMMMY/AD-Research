import { useEffect, useState } from 'react';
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

function Entry({item}:{item:Observation}) {
  return <Link state={{fromList:'/dashboard'}} to={'/news/'+item.id} className="press-entry" title={item.title}>
    <b data-busy={running(item)}>{stages[item.kind]}</b>
    <span dir="auto">{item.title}</span>
    <small>{SOURCE_LABELS[item.source]?.label||item.source}</small>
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
  const latest=items[0];
  return <section className="press-wire" aria-label="编辑部动态">
    <div className="press-line">
      <h2><i aria-hidden="true" data-active={!!latest}/>编辑部动态</h2>
      {expanded&&latest?<span className="press-quiet">最近 15 分钟 · 选录 {items.length} 条动态</span>:latest?<Entry key={stamp(latest)} item={latest}/>:<span className="press-quiet">
        {isPending?'正在读取处理记录…':stale?'动态暂不可用':'近 15 分钟暂无处理记录'}
      </span>}
      <button type="button" aria-expanded={expanded} aria-controls="recent-news-work"
        onClick={()=>setExpanded(v=>!v)}>{expanded?'收起':'处理记录'} <DownOutlined /></button>
    </div>
    <div id="recent-news-work" hidden={!expanded}>
      <p>最近 15 分钟的部分自动采集、正文提取与批量翻译记录。每 10 秒刷新，时间为北京时间，进行中的任务优先显示。译文可能仅含摘录。
        {' '}<Link to="/news">全部资讯 →</Link></p>
      {expanded&&items.length>0&&<ol>{items.map(item=><li key={stamp(item)}><Entry item={item}/></li>)}</ol>}
    </div>
  </section>;
}
