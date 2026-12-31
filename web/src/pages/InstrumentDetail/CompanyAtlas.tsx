import { useQuery } from '@tanstack/react-query';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { getCompanyAtlas, type DisclosureTimeline } from '@/api/atlas';
import { SOURCE_LABELS } from '@/components/NewsCard';
import QueryFailure from '@/components/QueryFailure';
import { formatDateTime, formatDateTimeSeconds } from '@/utils/datetime';
import { useRadarReturn } from '../Digest/useRadarReturn';
import './atlas.css';

function SourceLine({ source }: { source: { label: string; date: string | null; url: string | null } }) {
  return <div className="atlas-source">
    <span>{source.label || '来源待核'}</span>
    {source.date ? <time dateTime={source.date}>{source.date}</time> : <span>日期待核</span>}
    {source.url && /^https:\/\//i.test(source.url) &&
      <a href={source.url} target="_blank" rel="noopener noreferrer">
        {source.label.startsWith('Wikidata') ? '查看来源' : '核对原件'} ↗
      </a>}
  </div>;
}

function BusinessText({ text }: { text: string }) {
  const characters = Array.from(text);
  const limit = /[一-龥]/.test(text) ? 180 : 440;
  if (characters.length <= limit + 60) return <p dir="auto">{text}</p>;
  // Never split a number, product name, or unfinished qualification to make a preview.
  const boundary = characters.findIndex((c, i) => i >= limit &&
    (/[。！？；\n]/.test(c) || (/[.!?]/.test(c) && /\s/.test(characters[i + 1]))));
  if (boundary < 0 || boundary >= characters.length - 30) return <p dir="auto">{text}</p>;
  const cut = boundary + 1;
  return <>
    <p dir="auto">{characters.slice(0, cut).join('')}</p>
    <details>
      <summary>展开其余描述</summary>
      <p dir="auto">{characters.slice(cut).join('')}</p>
    </details>
  </>;
}

type Milestone = DisclosureTimeline['events'][number];

function Disclosure({ event }: { event: Milestone }) {
  const source = /^https:\/\/static\.cninfo\.com\.cn\/finalpage\/\d{4}-\d{2}-\d{2}\/\d+\.pdf(?:#page=\d+)?$/i;
  const revision = event.edition === 'revision';
  return <li>
    <time dateTime={event.published}>{event.published}</time>
    <div>
      <strong>{event.period || event.title || '仅存登记时点'}</strong>
      {revision && <span className="atlas-revision">修订或更正</span>}
      {event.fact && <p>{event.fact}</p>}
    </div>
    <details>
      <summary>入库 {formatDateTime(event.recorded_at, 'YYYY-MM-DD')}</summary>
      <div className="atlas-note">
        {event.title && <span>{event.title}</span>}
        <span>巨潮公告 {event.announcement}</span>
        <span>首次入库 {formatDateTimeSeconds(event.recorded_at)}</span>
        <span>目录最早可查日 {event.available_on}（按披露和入库推算）</span>
        {event.edition === 'unknown' ? <span>未留存当时版本，无法反查正文。</span> :
          <span>{event.extracted_at ? '记录提取时间 ' + formatDateTimeSeconds(event.extracted_at) : '提取时间未核实'}</span>}
      </div>
    </details>
    <div className="atlas-docs">
      {event.pages.map(page => source.test(page.url) &&
        <a key={page.url} href={page.url} target="_blank" rel="noopener noreferrer">{page.label} ↗</a>)}
      {!event.pages.length && (event.url && source.test(event.url)
        ? <a href={event.url} target="_blank" rel="noopener noreferrer"
            aria-label={`查看巨潮公告 ${event.announcement}`}>查看公告 ↗</a>
        : <span>版本待核</span>)}
    </div>
  </li>;
}

function Timeline({ data, today, onChange }: {
  data: DisclosureTimeline; today: string; onChange: (day: string) => void;
}) {
  const end = formatDateTime(data.as_of, 'YYYY-MM-DD');
  const count = data.historical ? data.events.length : 3;
  return <section className="atlas-timeline" aria-label="公司演变时间线">
    <header>
      <h2>公司演变 <span>定期披露 · 试点</span></h2>
      <form onSubmit={e => {
        e.preventDefault();
        onChange(String(new FormData(e.currentTarget).get('day')));
      }}>
        <input type="date" name="day" aria-label="时间线回看日期" min="1990-01-01" max={today} defaultValue={end} required />
        <button type="submit">按日回看</button>
        {data.historical && <button type="button" onClick={() => onChange('')}>返回当前</button>}
      </form>
    </header>
    {data.historical && <p className="atlas-asof">仅回看截至 {formatDateTimeSeconds(data.as_of)} 的目录。页首行情仍为当前数据。</p>}
    <p className="atlas-note">巨潮 · {data.start} 至 {end} · 北京时间。按披露日倒序，同日不分先后。展开入库日期核对时间与版本。</p>
    {data.events.length ? <>
      <ol>{data.events.slice(0, count).map(event => <Disclosure key={event.announcement} event={event} />)}</ol>
      {data.events.length > count && <details className="atlas-older">
        <summary>更早披露 · {data.events.length - count} 份</summary>
        <ol>{data.events.slice(count).map(event => <Disclosure key={event.announcement} event={event} />)}</ol>
      </details>}
    </> : <p className="atlas-note">所选时段内，尚无同时满足已披露和已入库条件的记录。</p>}
    {data.limited && <p className="atlas-note">目录超出本次核对范围，仅列部分披露。</p>}
  </section>;
}

export default function CompanyAtlas({ code }: { code: string }) {
  const { pathname, search, state } = useLocation();
  const [params, setParams] = useSearchParams();
  const day = params.get('timeline_at') || '';
  function changeDay(value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set('timeline_at', value);
    else next.delete('timeline_at');
    setParams(next, { replace: true, state, preventScrollReset: true });
  }
  const query = useQuery({
    queryKey: ['company-atlas', code, day],
    queryFn: ({ signal }) => getCompanyAtlas(code, signal, day),
    staleTime: 60_000,
    retry: false,
  });
  const data = query.data;
  const { root, remember } = useRadarReturn(data ? 'atlas-' + code : undefined);
  if (query.isError) return <>
    <QueryFailure subject={day ? '披露时间线' : '公司百科'} retry={query.refetch} />
    {day && <button className="atlas-reset" onClick={() => changeDay('')}>返回当前</button>}
  </>;
  if (!data) return <p role="status">正在读取公司资料与披露…</p>;

  const timeline = data.timeline && <Timeline key={code + day} data={data.timeline}
    today={formatDateTime(data.as_of, 'YYYY-MM-DD')} onChange={changeDay} />;
  if (day) return <div className="company-atlas" ref={root}>
    {timeline || <><p>该标的暂无可回看的披露时间线。</p>
      <button className="atlas-reset" onClick={() => changeDay('')}>返回当前</button></>}
  </div>;

  const { business, depth, signals } = data;
  const publicLead = business?.label.startsWith('Wikidata');
  const businessHeading = publicLead ? '业务线索' : '主营业务';
  const directories = depth.filter(entry => entry.basis === 'directory');
  const sharedLimit = directories.length > 1 && directories.every(entry => entry.limit === directories[0].limit)
    ? directories[0].limit : null;
  const categories = [...new Set([data.sector, data.industry].filter(Boolean))];
  return <div className="company-atlas" ref={root}>
    <header className="atlas-meta">
      <span>行业分类 <b>{categories.join(' / ') || '待核'}</b></span>
      {data.listed && <span>上市日 <b>{data.listed}</b></span>}
      <span>查询时间 <time dateTime={data.as_of}>{formatDateTime(data.as_of)}</time> 北京时间</span>
    </header>
    {timeline}
    <div className="atlas-columns">
      <div>
        <section className="atlas-business" aria-label={businessHeading}>
          <h2>{businessHeading}</h2>
          {business?.text.trim() ? <>
            <BusinessText key={code} text={business.text} />
            {publicLead && <p className="atlas-note">公开资料仅作线索，主营构成与收入占比仍需查证公司披露。</p>}
            <SourceLine source={business} />
          </> : <p className="atlas-note">暂无可核实的主营描述。行业分类无法说明具体产品或收入构成。</p>}
        </section>
        <section className="atlas-depth" aria-label="披露与核验">
          <h2>披露与核验</h2>
          {!depth.length && <p className="atlas-note">暂无可展示的披露材料，业务细节仍待核实。</p>}
          {depth.map((entry, i) => <article key={i}>
            <h3><span data-basis={entry.basis}>{entry.basis === 'verified' ? '已核对' : '仅目录'}</span>{entry.title}</h3>
            {entry.detail && <p dir="auto">{entry.detail}</p>}
            {entry.limit && (entry.basis !== 'directory' || !sharedLimit) && <p className="atlas-note">{entry.limit}</p>}
            <SourceLine source={entry} />
          </article>)}
          {sharedLimit && <p className="atlas-note">{sharedLimit}</p>}
        </section>
      </div>
      <section className="atlas-signals" aria-label="资讯线索">
        <h2>资讯线索</h2>
        <p className="atlas-note">{data.signals_status === 'timeout'
          ? '资讯查询暂时超时，可稍后再试。'
          : signals.length
          ? '从近期入库的关联报道中选录最多 6 条。提及公司不能证明订单或供货关系。'
          : '近期入库范围内暂无符合核对条件的关联资讯。'}</p>
        {signals.map(item => <Link key={item.id} to={'/news/' + item.id}
          state={{ fromList: pathname + search }} onClick={remember} data-radar-link={'news-' + item.id}>
          <strong dir="auto">{item.title}</strong>
          <span className="atlas-source">
            <span>{SOURCE_LABELS[item.source]?.label || item.source || '来源待核'}</span>
            <time dateTime={item.date}>{formatDateTime(item.date)}</time>
            {item.basis && <span>{item.basis}</span>}
          </span>
        </Link>)}
      </section>
    </div>
  </div>;
}
