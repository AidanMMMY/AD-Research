import { useLayoutEffect, useRef } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { cutoff, dates, question, sources, trialPath, type Cutoff } from './evidence';
import { ExploreUpdates } from './Updates';
import './styles.css';

function Original({ item }: { item: keyof typeof sources }) {
  const source = sources[item];
  return <a href={source.url} target="_blank" rel="noreferrer">{source.label} ↗</a>;
}

function Evidence({ day, path }: { day: Cutoff; path: string }) {
  const updated = day === dates[1];
  const draft = (symbol: 'TER.US' | 'WEC.US', label: string) => (
    <Link className="ait-track" state={{ aiFrom: path }}
      to={'/research-desk?' + new URLSearchParams({ symbol, question, aiAsOf: day })}>{label} →</Link>
  );

  return <>
    <p className="ait-update" role="status">{updated
      ? '与 11 月相比，微软负荷预测未变。另一园区的输电申请有进展，未见新增并网实绩。'
      : '微软已有一座设施运行，另一园区在施工。尚无足够证据确认输电线路获批或晶圆测试设备订单增长。'}</p>
    <div className="ait-columns">
      <article>
        <h3>测试设备 <span>有收入，订单待核</span></h3>
        <p>Teradyne 截至 9 月 27 日的季度，半导体测试收入 <strong className="ait-unit">10.72 亿美元</strong>，同比增长 76.9%。公司将增量主要归于 AI 相关存储与计算测试销售。</p>
        <p>分部收入涵盖多种测试，无法单独识别晶圆测试设备新订单。若增长来自积压订单交货，当期新单仍可能下滑。</p>
        <div className="ait-sources"><Original item="ter" /> 经营业绩 · 三季度分部收入表</div>
        {draft('TER.US', '起草 Teradyne 订单跟踪')}
      </article>
      <article>
        <h3>数据中心供电 <span>按园区核对</span></h3>
        <p><strong>微软 · Mount Pleasant</strong> 首座设施 6 月已运行。WEC 预计到 2031 年，微软及威斯康星州东南部的用电需求将增加 <strong className="ait-unit">3.2 GW</strong>，实际负荷待核。</p>
        <p><strong>Vantage / Oracle · Port Washington</strong> {updated
          ? '12 月 2 日，监管方认定 Ozaukee 输电线路的许可申请材料齐备。线路获批、投运及实际负荷仍需另查。'
          : 'WEC 披露四栋数据中心建筑施工中。施工情况不能证明输电线路已获批准。'}</p>
        <div className="ait-sources"><Original item="first" /><Original item="november" />
          {updated && <Original item="december" />}</div>
        {draft('WEC.US', '起草 WEC 输电许可跟踪')}
      </article>
    </div>
    <details>
      <summary>哪些证据会改变判断？查口径与反例</summary>
      <p>微软 FY2027 第一财季资本开支 452 亿美元（含融资租赁），购置固定资产现金支出 394 亿美元。两者口径不同，不相加。部分第三方容量交付已延后，不能据此断定上述园区延期。</p>
      <div className="ait-sources"><Original item="capex" /> Amy Hood · 资本开支段</div>
      <p>核查同产品新增订单与取消量、同线路监管批复、送电日期和实测负荷。若订单减少或接入延迟，需重新判断传导速度。未披露分项时仍为未知。</p>
      <p>同一家公司的多次披露和转载不重复计证。{updated && 'WEC 两版第 12 页为同一项预测，第 13 页新增进展属于另一项目。'}这些样本无法证明 Teradyne、微软和 WEC 存在直接供货链。</p>
    </details>
    <ExploreUpdates day={day}/>
  </>;
}

const heading = '算力需求传到了晶圆测试设备订单和数据中心供电建设吗？';

export function TransmissionPanel({filtersReady}: {filtersReady: boolean}) {
  const {pathname, search, hash, state} = useLocation();
  const [params] = useSearchParams();
  const expanded = hash === '#' + question || params.has('aiAsOf');
  const intro = useRef<HTMLAnchorElement>(null);
  const prior = useRef(expanded);
  useLayoutEffect(() => {
    if (prior.current && !expanded) intro.current?.focus();
    prior.current = expanded;
  }, [expanded]);
  if (expanded) {
    return <AITransmission filtersReady={filtersReady} collapsible/>;
  }
  return <Link ref={intro} className="ait-intro" to={pathname + search + '#' + question}
    state={state} replace preventScrollReset>
    <span>持续研究</span><strong>{heading}</strong><span>回看两期披露与后续资料 ↓</span>
  </Link>;
}

export default function AITransmission({returnTo, filtersReady = true, collapsible = false}: {
  returnTo?: string; filtersReady?: boolean; collapsible?: boolean;
}) {
  const [params] = useSearchParams();
  const { pathname, search, hash, state } = useLocation();
  const section = useRef<HTMLElement>(null);
  const raw = params.getAll('aiAsOf');
  const day = raw.length === 0 ? dates[1] : raw.length === 1 ? cutoff(raw[0]) : undefined;
  const path = (date: Cutoff) => trialPath(date, returnTo ?? pathname + search + hash);

  useLayoutEffect(() => {
    if (hash !== '#' + question || !filtersReady || window.history.state?.radarPlace) return;
    const frame = requestAnimationFrame(() => {
      if (!section.current || section.current.contains(document.activeElement)) return;
      section.current.querySelector<HTMLElement>('#ait-title')?.focus({preventScroll: true});
      section.current.scrollIntoView?.({block:'start'});
    });
    return () => cancelAnimationFrame(frame);
  }, [hash, filtersReady]);

  const closed = new URLSearchParams(params);
  closed.delete('aiAsOf');

  return <section ref={section} id={question} aria-labelledby="ait-title" className="ait">
    <div className="ait-top">
      <small>研究问题 · 2026 年外部公开原件 · 回看日期仅限本题</small>
      <div role="group" aria-label="按披露日回看">
        {dates.map((date,i) => <Link key={date} aria-current={date === day ? 'date' : undefined}
          replace preventScrollReset state={state} to={path(date)}>{i ? '截至 12 月 5 日' : '截至 11 月 7 日'}</Link>)}
        {collapsible && <Link replace preventScrollReset state={state}
          to={pathname+'?'+closed}>收起研究问题 ↑</Link>}
      </div>
    </div>
    <h2 id="ait-title" tabIndex={-1}>{heading}</h2>
    {day ? <Evidence key={day} day={day} path={path(day)} />
      : <p role="status">这个日期没有核验样本，请选择上方的回看日期。</p>}
  </section>;
}
