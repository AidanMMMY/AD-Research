import { ReviewBrief, type Material } from './ReviewBrief';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { getRadar, DIGEST_STALE_TIME, type Period, type Review } from '@/api/digest';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { sourceLanguage } from '@/utils/newsLanguage';
import { formatDateTime } from '@/utils/datetime';
import { useRadarReturn } from './useRadarReturn';
import { reviewInterruption } from './reviewInterruption';
import './radar.css';

export const periods = [['week', '周报'], ['month', '月报'], ['quarter', '季报']] as const;
export function parsePeriod(v: string | null): Period {
  return v === 'month' || v === 'quarter' ? v : 'week';
}
const labels: Record<string, string> = {
  overnight_news:'隔夜要闻', macro_policy:'宏观政策', market_recap:'行情', sector_rotation:'板块',
  watchlist_lens:'重点观察', outlook_risks:'风险展望', summary:'摘要', OVERVIEW:'本期主线',
};
const source = (value:string) => SOURCE_LABELS[value]?.label || value;
const stamp = (value?:string|null) => value ? formatDateTime(value, 'YYYY-MM-DD HH:mm', '') : '无记录';
const fromReport = {fromList:'/digest'};
type Check = NonNullable<Review['checks']>[number];
const verdictLabels = { pass: '材料核对通过', conflict: '复核有分歧', unknown: '证据不足' };

function checkLabel(check: Check) {
  return check.status === 'pass' || check.status === 'conflict' || check.status === 'unknown'
    ? verdictLabels[check.status] : '结论待核实';
}

function checkedItem(review: Review, item: string) {
  const matches = review.checks?.filter(c => c.key === item) ?? [];
  const check = matches[0];
  if (!['pending', 'held', 'passed'].includes(review.status) || matches.length !== 1 ||
      !['pass', 'unknown', 'conflict'].includes(check.status) ||
      ![check.reason, check.quote, check.finding].every(value => typeof value === 'string' && value.trim())) {
    return undefined;
  }
  return check;
}

function thirdConclusion(review: Review, key: string) {
  const third = review.third;
  if (!third || third.status === 'pending' || third.model !== 'kimi-k3.1-pro') return;
  const rows = third.checks?.filter(x=>x.key===key);
  if (rows?.length !== 1 || !rows[0].reason || !rows[0].quote) return;
  return rows[0];
}

function rankIssue(review: Review, key: string) {
  return key === 'watchlist_lens' && !!review.rank_conflicts?.length;
}

function RankExplanation({review}: {review: Review}) {
  if (!review.rank_conflicts?.length) return null;
  return <p>榜单核对发现名次不符。{review.rank_conflicts.map(({code, stated, expected}) =>
    `${code} 稿件第 ${stated} 名，本期同市场榜单第 ${expected} 名。`).join(' ')}</p>;
}

function itemSummary(review:Review, item:Check) {
  if (rankIssue(review, item.key)) return '名次不符';
  if (!review.third || item.status !== 'pass') return checkLabel(item);
  const extra = thirdConclusion(review,item.key);
  if (!extra) return '第三审待核';
  return extra.status==='pass'?'三轮通过':extra.status==='conflict'?'第三审有分歧':'第三审证据不足';
}

function ThirdEvidence({review, id}:{review: Review; id:string}) {
  const row = thirdConclusion(review,id);
  if (!row) return null;
  return <div className="review-extra" data-assessment={row.status}>
    <strong>Kimi 独立三审 · {row.status==='pass'?'通过':row.status==='conflict'?'有分歧':'证据不足'}</strong>
    <blockquote>{row.quote}</blockquote><p>{row.reason}</p>
  </div>;
}

const waitNotes: Record<string,string> = {
  rate:'上游限流', budget:'当日或当月剩余预算不足', window:'跨日结算保护', cooldown:'调用冷却中',
  truncated:'输出被截断', format:'返回条目或引文未通过校验', in_flight:'等待回执',
  configuration:'配置或预算台账不可用', upstream:'上游拒绝请求', unconfirmed:'未取得有效回执',
};

export function RadarVerdict({ review, item, scope, material }: { material?: Material; review?: Review; item: string; scope?: string[] }) {
  if (!review || review.status === 'off') return null;
  const check = checkedItem(review, item);
  const name = item === 'OVERVIEW' ? '主线' : labels[item] ?? item;
  if (!check) {
    const pending = review.status === 'restricted' ? '材料使用受限'
      : review.status === 'insufficient' ? '缺少复核材料' : '暂无完整核对记录';
    return <div className="radar-verdict" data-verdict="pending">{name} · {pending}</div>;
  }
  // Older editions may mix unrelated subjects in the overview materials.
  // A model objection is not an editorial correction of the report.
  const unclear = item === 'OVERVIEW' && !scope?.length;
  const extra = thirdConclusion(review, item);
  const rankMismatch = rankIssue(review, item);
  const passed = !rankMismatch && check.status === 'pass' && (!review.third || extra?.status === 'pass');
  const thirdIssue = !rankMismatch && check.status === 'pass' && !passed;
  return <div className="radar-verdict" data-verdict={rankMismatch ? 'conflict' : thirdIssue ? extra?.status ?? 'pending' : check.status}>
    {rankMismatch && <RankExplanation review={review} />}
    {!passed && !rankMismatch && <p><strong>{name} · {itemSummary(review,check)}</strong>{' '}
      {unclear ? '旧版未单列主线材料，复核意见可能涉及其他主题。' : thirdIssue ? extra?.reason : '模型意见 · ' + check.reason}
    </p>}
    <details>
      <summary>{passed ? name + ' · ' + itemSummary(review,check) : '查看核对依据'}</summary>
      {!!scope?.length && <p>主线取材 · {scope.join('、')}</p>}
      <blockquote>{check.quote}</blockquote>
      <p>初核 · {check.finding}</p>
      <ThirdEvidence review={review} id={item}/>
      {material && !unclear && <ReviewBrief key={material.cutoff+item} material={material} quote={check.quote} label={name} />}
      {(passed || unclear || thirdIssue) && <p>模型复核 · {check.reason}</p>}
    </details>
  </div>;
}

function jumpToCheck(key: string) {
  const target = document.getElementById('radar-' + key);
  if (!target) return;
  if (target instanceof HTMLDetailsElement) target.open = true;
  target.scrollIntoView({block:'start'});
  target.focus({preventScroll:true});
}

export function LocalReview({review, item}: {review?: Review; item?: string}) {
  if (!review || !item) return null;
  const c = checkedItem(review, item);
  if (rankIssue(review, item)) return <RankExplanation review={review} />;
  if (!c || (c.status === 'pass' && (!review.third || thirdConclusion(review, item)?.status === 'pass'))) return null;
  return <RadarVerdict review={review} item={item} />;
}

export function ReviewTrail({review, index, material}:{material?:(key:string)=>Material|undefined; review?:Review; index?:Record<string,string>}) {
  if (!review || review.status === 'off') return null;
  const checks = review.checks || [];
  const allPassed = (c: Check | undefined) => c?.status === 'pass' && !rankIssue(review, c.key) && (!review.third || thirdConclusion(review,c.key)?.status === 'pass');
  const passed = index
    ? Object.keys(index).filter(key => allPassed(checkedItem(review, key))).length
    : checks.filter(allPassed).length;
  const inconsistent = (!!index || !!review.third) && review.status === 'passed' &&
    (!review.total || passed !== review.total || (index && passed !== Object.keys(index).length) || passed !== checks.length);
  const label = {passed:review.third?'三轮复核通过':'两轮复核通过', held:'存在争议 · 待核', pending:'复核未完成', insufficient:'证据不足', restricted:'材料使用受限'}[review.status];
  return <details className="review-trail" data-ok={review.status==='passed' && !inconsistent}>
    <summary>{inconsistent ? '核对记录不完整' : label}
      {review.third?.status==='pending'
        ? (review.dual_status === 'passed' ? ' · 两轮已通过 · 第三审待核' : ' · 第三审待核')
        : review.status==='pending' && !review.third && review.total && review.completed != null
        ? ` · 已核对 ${review.completed} / ${review.total} 项，其中 ${passed} 项通过`
        : review.total ? ' · ' + passed + ' / ' + review.total + ' 项通过' : ''}
    </summary>
    <RankExplanation review={review} />
    {review.recovery && <p>第 {review.recovery.batch} 批{review.recovery.stage==='review'?'稿件复核':'证据提取'}遇到
      {review.recovery.cause==='gateway'?'上游服务异常':'返回格式异常'}。
      {review.recovery.status==='validated'?'已用同一份材料补核，返回结构校验通过。':
        review.recovery.status==='deferred'?'补核条件未满足，保留已核对项目。':'已补核一次，仍未取得合格结果。'}</p>}
    {review.status === 'pending' && !review.third && <p>
      {review.failed_batch && `第 ${review.failed_batch} 批 · `}{reviewInterruption(review)}。
      {review.response_issue==='duplicate_key' && '模型返回重复字段，无法判定唯一结果。'}
      {review.response_issue==='invalid_json' && '模型返回内容无法解析。'}
      {checks.length > 0 && '以下仅列出已完成核对的项目。'}
    </p>}
    {review.third ? <p>第三审 · Kimi K3.1 Pro · {review.third.status==='pending'
      ? '待核 · '+(waitNotes[review.third.reason || ''] || '尚未完成')
      : review.third.status==='passed'?'已通过':'有分歧或证据不足'}
      {review.third.at && ' · '+stamp(review.third.at)+' 北京时间'}<br/>
      仅对照原料和稿件，未提供前两轮意见。三轮共用资料，仍需核对来源。</p>
      : <p>先独立提取证据，再对照稿件。两轮使用同一批资料，无法替代独立来源。</p>}
    {!!review.models?.length && <small>{review.models.join(' → ')}</small>}
    {index && <div className="radar-review-index">
      {Object.entries(index).map(([key, title]) => {
        const item = checkedItem(review, key);
        return <button key={key} type="button" onClick={() => jumpToCheck(key)}>
          <span>{title}</span><strong>{item ? itemSummary(review,item) : '待核'} →</strong>
        </button>;
      })}
    </div>}
    {!index && checks.map(c=><div key={c.key}>
      <strong>{labels[c.key] || c.key} · {review.third || rankIssue(review, c.key) ? itemSummary(review,c) : c.status==='pass'?'通过':c.status==='conflict'?'冲突':'证据不足'}</strong>
      <blockquote>{c.quote}</blockquote><p>初核 · {c.finding}</p><p>复核 · {c.reason}</p>
      <ThirdEvidence review={review} id={c.key}/>
      {material && checkedItem(review, c.key) && (() => {
        const m = material(c.key);
        return m && <ReviewBrief key={m.cutoff+c.key} material={m} quote={c.quote} label={labels[c.key] || c.key} />;
      })()}
    </div>)}
  </details>;
}

export default function OpportunityRadar({period}:{period:Period}) {
  const [params,setParams]=useSearchParams();
  const original=params.get('original')==='1';
  const cutoff=params.get('cutoff') || undefined;
  const q=useQuery({
    queryKey:['digest','radar',period,cutoff || 'latest',original],
    queryFn:async ()=>(await getRadar(period,cutoff,original)).data,
    staleTime:DIGEST_STALE_TIME, retry:1,
  });
  const r=q.data?.edition;
  const editionKey = r ? [period, r.cutoff, original, q.data?.created_at].join('/') : undefined;
  const brief = (draft:string, sources:string[]) => r && !original && !r.correction && r.review?.status !== 'restricted'
    ? {cutoff:(r.archive ? '事后重建 · ' : '') + r.start + ' 至北京时间 ' + r.cutoff + ' 00:00 前', draft, sources}
    : undefined;
  const evidence = (t: NonNullable<typeof r>['topics'][number]) => t.evidence.map(e=>
    [source(e.source), e.published, e.title, e.note?.basis].filter(Boolean).join(' · '));
  const { root, remember } = useRadarReturn(editionKey);
  const checkIndex: Record<string, string> = {};
  if (r?.topics.length) checkIndex.OVERVIEW = '本期主线';
  r?.topics.forEach((t, i) => { checkIndex['T'+(i+1)] = 'T'+(i+1)+' · '+t.subject+' / '+t.region; });
  r?.lookback.forEach((t, i) => { if (t.new.length) checkIndex['P'+(i+1)] = 'P'+(i+1)+' · '+t.key; });
  const title='中国企业全球商业机会雷达';
  const unit=period==='quarter'?'月':period==='month'?'段':'天';
  const prior='/digest?view=radar&period='+period+'&cutoff='+r?.start;
  return <div ref={root} className="page-shell digest-page opportunity">
    <div className="digest-nav">
      <strong>{title}</strong>
      {q.data && q.data.dates.length>0 && <select aria-label="切换期次" value={r?.cutoff || ''} onChange={e=>{
        const next=new URLSearchParams(params);
        next.delete('original'); next.set('cutoff',e.target.value);
        setParams(next);
      }}>
        {!r && <option value="" disabled>选择期次</option>}
        {q.data.dates.map(d=><option value={d} key={d}>截至 {d} 00:00</option>)}
      </select>}
    </div>
    {q.isLoading ? <p role="status">正在读取已保存的版本…</p> : q.isError ?
      <p role="alert">本期读取失败。 <button onClick={()=>void q.refetch()}>重新读取</button></p> :
      !r ? <p role="status">{cutoff?'未找到该期存档。':'尚未生成首期，稍后再来看看。'} 浏览不会触发生成。</p> :
      <>
        {q.data?.revised && <div className="digest-correction">{r.correction||'以下为被修订的原版，仅供复核。'} <Link to={'/digest?view=radar&period='+period+'&cutoff='+r.cutoff+(original?'':'&original=1')}>{original?'回修订版':'核对原版与争议项'} →</Link></div>}
        <header key={editionKey} className="digest-hero">
          <div id="radar-OVERVIEW" tabIndex={-1}>
            <div className="digest-hero__meta"><span>{r.archive?'事后重建':'本期快照'} · 北京时间</span><span>{r.start} 至 {r.cutoff} 00:00 前</span></div>
            <h1 className="digest-hero__title">{r.headline}</h1>
            {r.topics.length > 0 && <RadarVerdict review={r.review} item="OVERVIEW" scope={r.overview_keys}
              material={brief(r.headline+' '+r.summary, r.topics.filter(t=>r.overview_keys?.includes(t.key)).flatMap(evidence))} />}
            <p className="radar-lead">{r.summary}</p>
            <div className="digest-hero__foot">原题筛选与编辑规则整理 · 保存于 {stamp(q.data?.created_at)}</div>
            {r.archive && <p>仅纳入截止前发布并收录的记录。原文后续修订和当时的去重状态无法完整还原。</p>}
            {r.cutoff!==q.data?.current && <p>正在阅读历史期次</p>}
          </div>
          <div className="digest-facts">
            <div className="radar-stats">{[['扫描原题',r.scanned],['命中原题',r.matches],['主题',r.total]].map(([k,v])=>
              <div key={k}>{k}<strong>{v.toLocaleString()}</strong></div>)}</div>
            <p>覆盖 {r.days} / {r.calendar_days} 天 · 词表含 {r.companies} 家企业、{r.regions} 个市场及部分涉华贸易品类。仅链接来源不参与提炼。</p>
            {(r.truncated || r.days<r.calendar_days) && <p className="digest-correction">{r.truncated?'扫描达到上限。':''}样本覆盖不全，不能据此推断市场沉寂。</p>}
            <ReviewTrail review={r.review} index={checkIndex}/>
            {!!r.sources?.length && <details><summary>来源覆盖 · {r.sources.length} 个观察源</summary>
              <p>仅统计窗口内样本。任务成功不保证有新增，缺记录也不能证明采集中断。</p>
              {r.sources.map(s=><p key={s.name}><b>{source(s.name)}</b> · {s.count} 条 · {s.status||'无任务记录'}<br/>最近收录 {stamp(s.last)} · 任务最近成功 {stamp(s.success)}</p>)}
            </details>}
          </div>
        </header>
        <div className="radar-strip">
          <strong>上期判断回看</strong>
          {r.previous?<Link to={prior}>打开上期研报 →</Link>:<span>没有相邻上期快照，暂不判断变化。</span>}
        </div>
        {r.lookback.map((p,i)=><details className="radar-past" id={'radar-P'+(i+1)} tabIndex={-1} key={editionKey + p.key}>
          <summary>P{i+1} · {p.key} · {p.new.length?'有新标题，待核实进展':'未发现不同原题，仍待核实'}</summary>
          {p.new.length > 0 && <RadarVerdict review={r.review} item={'P'+(i+1)} material={brief(p.question+' '+p.risk,['上期 · '+p.prior,...p.new])} />}
          <p>{p.question} {p.risk}</p><p>上期 · {p.prior}</p>
          {p.new.map((headline,j)=><p key={p.ids[j]}><Link to={'/news/'+p.ids[j]} state={fromReport} data-radar-link={'P'+i+'-'+p.ids[j]} onClick={remember}>本期 · {headline}</Link></p>)}
        </details>)}
        <div className="radar-strip"><strong>线索与反证 · {r.topics.length} / {r.total}</strong>
          <span>按{period==='week'?'日':period==='month'?'月初起每 7 天，末段可不足 7 天':'自然月'}统计原题。同题材可能含转载，报道量不能代表订单量。</span></div>
        {r.topics.map((t,i)=><article className="radar-story" id={'radar-T'+(i+1)} tabIndex={-1} key={editionKey + t.key}>
          <div>
            <small>T{i+1} {t.region} / {t.lens}</small>
            <h2>{t.subject}</h2>
            <div>{t.count} 条 · {t.desks} 个来源 · 涉及 {t.trend.filter(n=>n>0).length} {unit}{t.prior_count!=null?' · 上期 '+t.prior_count+' 条':''}</div>
            <div className="radar-buckets">{t.trend.map((n,j)=><span key={j} data-active={!!n}>{r.buckets[j].slice(5)}<b>{n}</b></span>)}</div>
          </div>
          <div>
            <RadarVerdict review={r.review} item={'T'+(i+1)}
              material={brief([t.key,t.question,t.risk,...t.evidence.map(e=>e.note?.text)].filter(Boolean).join(' / '),evidence(t))} />
            <h3>{t.question}</h3><p>{t.risk}</p>
            {t.evidence.map(e=>e.note && <p key={e.id}>{e.note.text} <a href={e.note.url} target="_blank" rel="noopener noreferrer">{e.note.label} ↗</a></p>)}
            {period==='quarter' && <p>披露核对 · {t.symbol ? <Link to={'/cninfo-reports?symbol='+t.symbol}>{t.filing?t.filing.day+' '+t.filing.title:'窗口内未核到可用定期报告'} →</Link>:'暂无可靠发行人映射'}
              {t.filing && !t.filing.consistent && ' · 年份未核实，禁止据此引用业绩。'} 集团数字不能直接归因到当地业务。</p>}
          </div>
          <div className="radar-evidence">
            {t.evidence.map((e,j)=><details key={e.id} open={j===0}>
              <summary>{source(e.source)} · {sourceLanguage(e.language)} · {stamp(e.published).slice(5)}</summary>
              <Link to={'/news/'+e.id} state={fromReport} data-radar-link={'T'+i+'-'+e.id} onClick={remember}>{e.title} →</Link>
              {e.note && <p>核对依据 · {e.note.basis}</p>}
              <small>收录 {stamp(e.fetched)} · 标题快照，原站可能已修订</small>
            </details>)}
            {t.count>t.evidence.length && <small>列出最早及近期共 {t.evidence.length} 条样本</small>}
          </div>
        </article>)}
      </>}
  </div>;
}
