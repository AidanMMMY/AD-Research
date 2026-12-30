import { useQuery } from '@tanstack/react-query';
import { Link, useLocation } from 'react-router-dom';
import { getCompanyAtlas } from '@/api/atlas';
import { SOURCE_LABELS } from '@/components/NewsCard';
import QueryFailure from '@/components/QueryFailure';
import { formatDateTime } from '@/utils/datetime';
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

export default function CompanyAtlas({ code }: { code: string }) {
  const { pathname, search } = useLocation();
  const query = useQuery({
    queryKey: ['company-atlas', code],
    queryFn: ({ signal }) => getCompanyAtlas(code, signal),
    staleTime: 60_000,
    retry: false,
  });
  const data = query.data;
  const { root, remember } = useRadarReturn(data ? 'atlas-' + code : undefined);
  if (query.isError) return <QueryFailure subject="公司百科" retry={query.refetch} />;
  if (!data) return <p role="status">正在读取公司资料与披露…</p>;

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
