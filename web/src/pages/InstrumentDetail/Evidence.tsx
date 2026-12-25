import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { deskKey, fetchDesk } from '@/api/researchDesk';
import { useCninfoReportList } from '@/api/cninfoReportApi';
import { formatDateTime } from '@/utils/datetime';
import QueryFailure from '@/components/QueryFailure';

function PeriodicEvidence({code}:{code:string}) {
  const reports = useCninfoReportList({ts_code:code, page:1, page_size:8});
  const list = reports.data?.items ?? [];
  return <section>
    <header><h2>定期报告</h2><Link to={'/cninfo-reports?symbol='+encodeURIComponent(code)}>完整目录 →</Link></header>
    {reports.isError ? <QueryFailure subject="报告" retry={reports.refetch} /> :
      reports.isLoading ? '正在读取披露记录…' : !list.length ? <p>暂无匹配报告，请同时核对公司公告。</p> :
      list.map(r => {
        const params = new URLSearchParams({symbol:code,type:r.adjunct_type,current:String(r.id)});
        return <div className="evidence-row" key={r.id}>
          <div><strong>{r.announcement_title}</strong>
            <small>{formatDateTime(r.announcement_time, 'YYYY-MM-DD')} · {r.extraction_status === 'extracted' ? '已有正文' : '仅目录'}</small>
          </div>
          <div className="evidence-links">
            {r.extraction_status !== 'extracted' && <Link to={'/cninfo-reports?symbol='+encodeURIComponent(code)}>查目录</Link>}
            {['annual','semi','q1','q3'].includes(r.adjunct_type) &&
              <Link to={'/filing-changes?'+params}>{r.extraction_status === 'extracted' ? '对比原文' : '查可比期'}</Link>}
            {r.extraction_status === 'extracted' && <Link to={'/research-desk?symbol='+encodeURIComponent(code)+'&track=1&report='+r.id}>跟踪目标</Link>}
          </div>
        </div>;
      })}
  </section>;
}

export default function Evidence({code, isStock}:{code:string;isStock:boolean}) {
  const desk = useQuery({queryKey:[...deskKey,'all'],queryFn:fetchDesk,gcTime:0,retry:false});
  const symbol = encodeURIComponent(code);
  const cases = desk.data?.cases.filter(c => c.symbol.toUpperCase() === code.toUpperCase()) ?? [];
  const mainland = isStock && /^[0-9]{6}\.(SH|SZ|BJ)$/.test(code);
  return <div className="evidence-grid" data-mainland={mainland}>
    {mainland && <PeriodicEvidence code={code} />}
    <section>
      <header><h2>我的判断</h2><Link to={'/research-desk?symbol='+symbol}>记录判断 ＋</Link></header>
      {desk.isError ? <QueryFailure subject="研究记录" retry={desk.refetch} /> :
        !desk.data ? '正在读取研究记录…' : !cases.length ? <p>尚无判断。先写下预期、反证条件和核对日期。</p> :
        cases.map(c => <Link className="evidence-row" key={c.id} to={'/research-desk?case='+c.id}>
          <span>{c.thesis}<small>{c.archived ? '已归档' : c.due_on+' 核对'} · {c.reviews.length} 次复核</small></span>
          <b>{c.archived ? '查看' : c.due || c.changed ? '待核对' : '跟踪中'} ↗</b>
        </Link>)}
      <footer>{mainland && <Link to={'/research-reports?symbol='+symbol}>券商研报 →</Link>}
        <Link to={'/research?symbol='+symbol}>研究笔记</Link>
        </footer>
    </section>

  </div>;
}
