import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import { formatDateTime } from '@/utils/datetime';

type Sample = {first?: Sample; article_date?: string; parts?: number; credit?: string; state: string; issue: string; chars?: number; paragraphs?: number; url?: string; front: string};
type Entry = {
  name: string; kind: string; province?: string; owner?: string; page?: number;
  check?: string; local?: Sample; server?: Sample; repeated?: boolean;
  candidate?: {front: string; source: string};
  intake?: Sample & {checked_at: string; path_date?: string; links?: number; opened?: boolean; story_opened?: boolean; distinct_days?: number};
  party?: boolean; scheduled?: boolean; review?: string; sample?: string;
};
type Registry = {
  at: string; date: string; pdf: string; partyDirectory: string;
  entries: Entry[];
  channels: Record<string, {source: string; seen: number; accepted: number; missing: number; short: number; single?: number; days?: number}[]>;
};

const states: Record<string, string> = {
  video: '音视频稿待核', masthead: '站名待核', redirect: '入口跳转待核', unsafe: '地址未通过检查', text_candidate: '正文样本待复核',
  check_error: '检查异常', oversize: '页面过大', timeout: '读取超时', incomplete: '响应不完整', empty: '空响应',
  unmatched_text: '段落与整页文字不符', bounded: '正文首尾可读', issue: '刊期待核', thin: '短稿或段落缺失', mixed: '图文混排待核',
  template: '版式待核', ending: '缺少完整结尾', continuation: '转版或内容待核', access: '访问受限',
  title: '标题未能对应', visibility: '含隐藏节点待核', visual_review: '图文待核', cooldown: '原站冷却中',
  network: '连接失败', http_error: '响应异常', policy: '访问规则待核', no_stories: '未匹配稿件',
  robots_disallowed: '原站限制访问', redirect_shell: '跳转后待核',
  origin: '署名来源待核', date_conflict: '刊期与网页时间冲突', mixed_date: '图文混排及时间冲突',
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
  const queued = data.entries.filter(e => e.candidate);
  const checked = queued.filter(e => e.intake);
  const sampled = checked.filter(e => e.intake?.state === 'text_candidate');
  const ready = sampled.filter(e => (e.intake?.distinct_days ?? 0) >= 2);
  const stages: Record<string, (e: Entry) => boolean> = {
    '省级党报': e => !!e.party,
    '有合格正文': e => passing.includes(e),
    '有快讯': e => wires.includes(e),
    '高频达标': frequent,
    '已映射栏目': e => !!channels(e),
    '已抽查': e => !!(e.check || e.server || e.review && !['directory_only','duplicate'].includes(e.review)),
    '按日抽查': e => e.scheduled ?? !!e.server,
    '并行初核': e => !!e.candidate,
    '等待初核': e => !!e.candidate && !e.intake,
    '初核待处理': e => !!e.intake && e.intake.state !== 'text_candidate',
    '正文样本': e => sampled.includes(e),
    '多日样本': e => ready.includes(e),
  };
  const entries = data.entries.filter(e =>
    (!province || e.province === province) &&
    (!kind || (stages[kind] ? stages[kind](e) : kind === e.kind)) &&
    [e.name, e.owner, e.province].some(s => s?.includes(text.trim()))
  );
  return <>
    <p>按 {data.date} 稿源名单和省级党报目录查漏。网站、报纸、政务平台分别列示，可能同源。目录记录不代表已采集、已授权或独立信源。</p>
    <p><strong>已映射 {mapped.length} 项 · 有合格正文 {passing.length} 项 · 有快讯 {wires.length} 项 · 长文高频达标 {passing.filter(frequent).length} 项</strong></p>
    {queued.length > 0 && <p><strong>并行初核 {checked.length} / {queued.length} 项</strong> · 入口可读 {checked.filter(e => e.intake?.opened).length} · 已读到稿件页 {checked.filter(e => e.intake?.story_opened).length} · 正文样本 {sampled.length} · 多日样本 {ready.length}<br/>
      取最近 8 天各入口的最新结果。多日样本需有至少两个发稿日的不同正文，供接入复核。未找到近期稿件可能与链接格式或刊期有关。首篇遇图片、音视频、短文或结构不符时，最多补抽一篇。初核不写入资讯库。</p>}
    <p>按近 168 小时发稿显示「合格正文 / 去重收录」，快讯单列，含原本只有一句话的电报，不因没有长文判为失败。长文高频达标指同一渠道近 7 个北京时间自然日（含今天）至少 5 天入库过目前验收合格的正文。低频发布另看刊期。旧稿缺回执、未映射均待核。统计于 {formatDateTime(data.at)}。</p>
    {data.channels['香港特区政府新闻公报']?.map(c => <p key={c.source}>
      名单外公开数据 · <Link to={'/news?source='+c.source}>香港特区政府新闻公报 · {c.accepted} / {c.seen}</Link>
    </p>)}
    <div className="press-register-filters">
      <input type="search" aria-label="搜索稿源" placeholder="报刊、机构或地区" value={text}
        onChange={e => { setText(e.target.value); setLimit(10); }} />
      <select aria-label="稿源层级与类型" value={kind} onChange={e => { setKind(e.target.value); setLimit(10); }}>
        <option value="">全部类型</option>
        {[...Object.keys(stages),...kinds].map(k => <option key={k}>{k}</option>)}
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
        {e.candidate && <div>
          <a href={e.candidate.source} target="_blank" rel="noreferrer">目录依据</a>
          {e.intake ? <>
            {e.intake.first && <span>首抽 · {states[e.intake.first.state] || '待核对'} <a href={e.intake.first.url} target="_blank" rel="noreferrer">首篇</a> · 补抽 </span>}
            初核 {formatDateTime(e.intake.checked_at)} · {states[e.intake.state] || '待核对'}
            {e.intake.links != null && ` · 近期链接 ${e.intake.links}`}
            {e.intake.article_date && ` · 稿件日期 ${e.intake.article_date}`}
            {e.intake.path_date && ` · 链接日期 ${e.intake.path_date}`}
            {e.intake.chars && ` · ${e.intake.paragraphs} 段 ${e.intake.chars} 字`}
            {e.intake.state === 'text_candidate' && ` · 不同正文覆盖 ${e.intake.distinct_days} 天`}
            {' '}{e.intake.opened && <a href={e.candidate.front} target="_blank" rel="noreferrer">入口</a>}
            {e.intake.story_opened && e.intake.url && <a href={e.intake.url} target="_blank" rel="noreferrer">稿件</a>}
          </> : '等待初核'}
        </div>}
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
