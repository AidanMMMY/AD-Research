import {useQuery} from '@tanstack/react-query';
import client from '@/api/client';
import {sourceLanguage} from '@/utils/newsLanguage';
import {formatDateTime} from '@/utils/datetime';

type Feed = {source:string; label:string; desk:string; language:string;
  last:null | {at:string; latest?:string; result:string; found:number; written:number}};

function outcome(last:Feed['last']) {
  if (!last) return '暂无近七天轮询记录';
  if (last.result==='saved') return '上次新增 '+last.written+' 条';
  if (last.result==='no_insert') return '有候选，未新增';
  if (last.result==='no_recent_match') return '无符合时间和来源条件的条目';
  return '暂未读取 · '+last.result;
}

export default function Discovery({market,choose}:{market:string;choose:(source:string)=>void}) {
  const query=useQuery({queryKey:['news','discovery'],staleTime:90000,
    queryFn:async()=>(await client.get<{feeds:Feed[]}>('/news/discovery')).data.feeds});
  const feeds=(query.data || []).filter(f=>market==='opinion'?f.source.startsWith('global_medium_'):f.desk===market);
  if (query.isError) return <button onClick={()=>void query.refetch()}>重试读取来源状态</button>;
  if (query.isLoading) return <span>读取来源状态…</span>;
  if (!feeds.length) return <span>本栏目暂无启用的订阅。</span>;
  return <details className="wire-catalog">
    <summary>本栏 {feeds.length} 个订阅 · 查看上次轮询</summary>
    <p>每小时轮询一轮，每源最多保留近 90 分钟的 3 条原题。以下只显示最近一次采集，未新增可能来自重复或写入失败。</p>
    <div>{feeds.map(f=><button type="button" key={f.source} onClick={()=>choose(f.source)}>
      <b>{f.label}</b> · {sourceLanguage(f.language)}
      <span>{f.last && formatDateTime(f.last.at,'MM-DD HH:mm','')+'　'}{outcome(f.last)}</span>
    </button>)}</div>
  </details>;
}
