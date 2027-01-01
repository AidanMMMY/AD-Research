import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import { formatDateTime } from '@/utils/datetime';

type Sample = {first?: Sample; article_date?: string; parts?: number; credit?: string; state: string; issue: string; chars?: number; paragraphs?: number; url?: string; front: string};
type Entry = {
  name: string; kind: string; province?: string; owner?: string; page?: number;
  check?: string; local?: Sample; server?: Sample; repeated?: boolean;
  party?: boolean; scheduled?: boolean; review?: string; sample?: string;
};
type Registry = {
  at: string; date: string; pdf: string; partyDirectory: string;
  entries: Entry[];
  channels: Record<string, {source: string; seen: number; accepted: number; missing: number; short: number; single?: number; days?: number}[]>;
};

const states: Record<string, string> = {
  unmatched_text: '段落与整页文字不符', bounded: '正文首尾可读', issue: '刊期待核', thin: '短稿或段落缺失', mixed: '图文混排待核',
  template: '版式待核', ending: '缺少完整结尾', continuation: '转版或内容待核', access: '访问受限',
  title: '标题未能对应', visibility: '含隐藏节点待核', visual_review: '图文待核', cooldown: '原站冷却中',
  network: '连接失败', http_error: '响应异常', policy: '访问规则待核', no_stories: '未匹配稿件',
  robots_disallowed: '原站限制访问', redirect_shell: '跳转后待核',
  date_conflict: '刊期与网页时间冲突', mixed_date: '图文混排及时间冲突',
  mixed_content: '图文混排待核', duplicate: '名单重复列名 · 已合并', time_limited: '浏览时段受限',
  one_bounded_sample: '单篇样本可读', joined: '单篇跨版已接续',
};

function SampleResult({result, origin}: {result: Sample; origin: string}) {
  return <div>{result.first && <SampleResult result={result.first} origin={origin+'首抽'} />}{origin}{result.first ? '补抽' : ''}{result.credit ? ' · '+result.credit : ''} · {result.issue}{result.article_date && ` 抽查 · 稿件 ${result.article_date}`}{result.parts && result.parts > 1 && ` · 跨 ${result.parts} 版`} · {states[result.state] || '待核对'}
    {result.chars && ` · ${result.paragraphs} 段 ${result.chars} 字`}
    {' '}<a href={result.front} target="_blank" rel="noreferrer">版面</a>
    {result.url && <a href={result.url} target="_blank" rel="noreferrer">稿件</a>}
  </div>;
}

function Coverage({data}: {data: Registry}) {
  const [province, setProvince] = useState('');
  const [kind, setKind] = useState('');
  const [text, setText] = useState('');
  const [limit, setLimit] = useState(10);
  const provinces = [...new Set(data.entries.flatMap(e => e.province ? [e.province] : []))];
  const kinds = [...new Set(data.entries.map(e => e.kind))];
  const channels = (e: Entry) => data.channels[e.name];
  const mapped = data.entries.filter(e => channels(e)?.length);
  const passing = mapped.filter(e => channels(e).some(c => c.accepted > 0));
  const wires = mapped.filter(e => channels(e).some(c => c.short || c.single));
  const frequent = (e: Entry) => channels(e)?.some(c => (c.days ?? 0) >= 5);
  const entries = data.entries.filter(e =>
    (!province || e.province === province) &&
    (!kind || (kind === '省级党报' ? e.party : kind === '有合格正文' ? passing.includes(e) : kind === '有快讯' ? wires.includes(e) : kind === '高频达标' ? frequent(e) : kind === '已映射栏目' ? channels(e) : kind === '按日抽查' ? e.scheduled ?? !!e.server : kind === '已抽查' ? e.check || e.review && e.review !== 'directory_only' && e.review !== 'duplicate' : kind === e.kind)) &&
    [e.name, e.owner, e.province].some(s => s?.includes(text.trim()))
  );
  return <>
    <p>按 {data.date} 稿源名单和省级党报目录查漏。网站、报纸、政务平台分别列示，可能同源。目录记录不代表已采集、已授权或独立信源。</p>
    <p><strong>已映射 {mapped.length} 项 · 有合格正文 {passing.length} 项 · 有快讯 {wires.length} 项 · 长文高频达标 {passing.filter(frequent).length} 项</strong></p>
    <p>按近 168 小时发稿显示「合格正文 / 去重收录」，快讯单列，含原本只有一句话的电报，不因没有长文判为失败。长文高频达标指同一渠道近 7 个北京时间自然日（含今天）至少 5 天入库过目前验收合格的正文。低频发布另看刊期。旧稿缺回执、未映射均待核。统计于 {formatDateTime(data.at)}。</p>
    {data.channels['香港特区政府新闻公报']?.map(c => <p key={c.source}>
      名单外公开数据 · <Link to={'/news?source='+c.source}>香港特区政府新闻公报 · {c.accepted} / {c.seen}</Link>
    </p>)}
    <div className="press-register-filters">
      <input type="search" aria-label="搜索稿源" placeholder="报刊、机构或地区" value={text}
        onChange={e => { setText(e.target.value); setLimit(10); }} />
      <select aria-label="稿源层级与类型" value={kind} onChange={e => { setKind(e.target.value); setLimit(10); }}>
        <option value="">全部类型</option>
        {['省级党报','有合格正文','有快讯','高频达标','已映射栏目','已抽查','按日抽查',...kinds].map(k => <option key={k}>{k}</option>)}
      </select>
      <select aria-label="稿源地区" value={province} onChange={e => { setProvince(e.target.value); setLimit(10); }}>
        <option value="">全部地区</option>{provinces.map(p => <option key={p}>{p}</option>)}
      </select>
      <span aria-live="polite">{entries.length} 条记录</span>
    </div>
    {entries.some(e => e.check || e.scheduled || e.server) && <p>按日抽查每个入口选一篇，遇短稿、转版等最多补抽一篇。抽查只核对版面与正文结构，不计入正文入库。不同报纸可能转载同一篇稿件。</p>}
    <ul>
      {entries.slice(0, limit).map(e => <li key={[e.kind,e.name,e.province,e.owner].join('/')}>
        <div><strong>{e.name}</strong> · {e.party ? '省级党报' : e.kind} {e.province || e.owner}
          {' '}<a href={e.page ? data.pdf + '#page=' + e.page : e.party ? data.partyDirectory : e.sample}
            target="_blank" rel="noreferrer">{e.page ? '名单第 ' + e.page + ' 页' : e.party ? '仅见党报目录' : '地方补充样本'}</a>
        </div>
        <div>{channels(e)?.map(c =>
          <Link key={c.source} to={'/news?source=' + c.source}>{c.source.startsWith('wechat_') ? '同名公众号 · ' : ''}{c.source} · {c.accepted} / {c.seen}{c.days != null && ` · 合格入库 ${c.days} 天`}{c.missing > 0 && ` · 缺回执 ${c.missing}`}{c.short > 0 && ` · 已核快讯 ${c.short}`}{!!c.single && ` · 另有单句电报 ${c.single}（含历史识别）`}</Link>
        ) ?? (e.check || states[e.review ?? ''] || '待核对入口与正文')}
        {e.page && e.sample && e.sample !== e.server?.url && <> · <a href={e.sample} target="_blank" rel="noreferrer">原版样本</a></>}
        {e.scheduled && !e.server && <div>已排入按日抽查，待首轮回执</div>}
        {e.local && <SampleResult origin="本地抽样" result={e.local}/>}
        {e.server && <SampleResult origin="服务器" result={e.server}/>}
        {e.repeated && <small>与其他抽样正文相同</small>}</div>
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
