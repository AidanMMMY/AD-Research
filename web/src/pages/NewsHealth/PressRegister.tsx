import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import { formatDateTime } from '@/utils/datetime';

type Entry = {
  name: string; kind: string; province?: string; owner?: string; page?: number;
  party?: boolean; review?: string; sample?: string;
};
type Registry = {
  at: string; date: string; pdf: string; partyDirectory: string;
  entries: Entry[];
  channels: Record<string, {source: string; seen: number; accepted: number; missing: number; short: number}[]>;
};

const states: Record<string, string> = {
  robots_disallowed: '原站限制访问', redirect_shell: '跳转后待核',
  date_conflict: '刊期与网页时间冲突', mixed_date: '图文混排及时间冲突',
  mixed_content: '图文混排待核', duplicate: '名单重复列名 · 已合并', time_limited: '浏览时段受限',
  one_bounded_sample: '单篇样本可读', joined: '单篇跨版已接续',
};

function Coverage({data}: {data: Registry}) {
  const [province, setProvince] = useState('');
  const [kind, setKind] = useState('');
  const [text, setText] = useState('');
  const [limit, setLimit] = useState(10);
  const provinces = [...new Set(data.entries.flatMap(e => e.province ? [e.province] : []))];
  const kinds = [...new Set(data.entries.map(e => e.kind))];
  const channels = (e: Entry) => e.kind === '中央网站' ? data.channels[e.name] : undefined;
  const entries = data.entries.filter(e =>
    (!province || e.province === province) &&
    (!kind || (kind === '省级党报' ? e.party : kind === '已映射栏目' ? channels(e) : kind === '已抽查' ? e.review && e.review !== 'directory_only' && e.review !== 'duplicate' : kind === e.kind)) &&
    [e.name, e.owner, e.province].some(s => s?.includes(text.trim()))
  );
  return <>
    <p>按 {data.date} 稿源名单和省级党报目录查漏。网站、报纸、政务平台分别列示，可能同源。目录记录不代表已采集、已授权或独立信源。</p>
    <p>已映射栏目按近 7 天发稿统计，显示「通过正文验收 / 去重收录」，不计快讯为正文。未映射的覆盖未知。北京时间 {formatDateTime(data.at)}。</p>
    <div className="press-register-filters">
      <input type="search" aria-label="搜索稿源" placeholder="报刊、机构或地区" value={text}
        onChange={e => { setText(e.target.value); setLimit(10); }} />
      <select aria-label="稿源层级与类型" value={kind} onChange={e => { setKind(e.target.value); setLimit(10); }}>
        <option value="">全部类型</option>
        {['省级党报','已映射栏目','已抽查',...kinds].map(k => <option key={k}>{k}</option>)}
      </select>
      <select aria-label="稿源地区" value={province} onChange={e => { setProvince(e.target.value); setLimit(10); }}>
        <option value="">全部地区</option>{provinces.map(p => <option key={p}>{p}</option>)}
      </select>
      <span aria-live="polite">{entries.length} 条记录</span>
    </div>
    <ul>
      {entries.slice(0, limit).map(e => <li key={[e.kind,e.name,e.province,e.owner].join('/')}>
        <div><strong>{e.name}</strong> · {e.party ? '省级党报' : e.kind} {e.province || e.owner}
          {' '}<a href={e.page ? data.pdf + '#page=' + e.page : e.party ? data.partyDirectory : e.sample}
            target="_blank" rel="noreferrer">{e.page ? '名单第 ' + e.page + ' 页' : e.party ? '仅见党报目录' : '地方补充样本'}</a>
        </div>
        <div>{channels(e)?.map(c =>
          <Link key={c.source} to={'/news?source=' + c.source}>{c.source} · {c.accepted} / {c.seen}{c.missing > 0 && ` · 缺回执 ${c.missing}`}{c.short > 0 && ` · 快讯标记 ${c.short}`}</Link>
        ) ?? (states[e.review ?? ''] || '待核对入口与正文')}
        {e.page && e.sample && <> · <a href={e.sample} target="_blank" rel="noreferrer">原版样本</a></>}</div>
      </li>)}
    </ul>
    {!entries.length && <p>没有匹配项，试试清空地区或缩短报刊名。</p>}
    {entries.length > limit && <button type="button" onClick={() => setLimit(limit+20)}>再看 20 条</button>}
  </>;
}

export default function PressRegister() {
  const [open, setOpen] = useState(false);
  const query = useQuery({
    queryKey: ['news-health-press', 'admin'],
    queryFn: () => client.get<Registry>('/news/health/press').then(r => r.data),
    enabled: open, staleTime: 300000, refetchOnWindowFocus: false, retry: false,
  });
  return <details className="news-health-schedule press-register ad-mb-4"
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>全国稿源核对 · 中央、地方与省级党报</summary>
    {open && (query.isError ? <p>名单暂不可用。<button type="button" onClick={() => void query.refetch()}>重试</button></p>
      : query.data?.entries ? <Coverage data={query.data} /> : <p>正在核对栏目覆盖…</p>)}
  </details>;
}
