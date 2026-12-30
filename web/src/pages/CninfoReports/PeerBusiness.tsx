import { Link } from 'react-router-dom';

import { evidence, type Report } from './liquorEvidence';

const articleDay = '2026-12-23';

type Props = {
  companies: Report[]; issuer: string | null;
  choose: (symbol: string) => void; openReport: (id: number) => void;
};

export default function PeerBusiness({ companies, issuer, choose, openReport }: Props) {
  const report = issuer ? companies.find(c => c.symbol === issuer) : companies.find(evidence) ?? companies[0];
  const profile = report && evidence(report);
  return <section className="peer-business" aria-label="主营业务与资讯">
    <div className="peer-business-head">
      <strong>主营业务与资讯</strong>
      <div role="group" aria-label="选择公司">
        {companies.map(c => <button key={c.symbol} type="button" aria-pressed={report === c}
          aria-controls="peer-business-content" onClick={() => choose(c.symbol)}>{c.name}</button>)}
      </div>
    </div>
    <div id="peer-business-content" aria-live="polite">
      {report && profile ? <>
        <div>
          <strong>{report.name} · 2025 年报选读</strong>
          <small>{report.date} 披露 · 巨潮公告 {report.announcement}</small>
          <ul>{profile.facts.map(([text, page]) => <li key={page}>{text}{' '}
            {report.url ? <a href={report.url + '#page=' + page} target="_blank" rel="noreferrer">
              第 {page} 页 ↗</a> : <span>第 {page} 页</span>}
          </li>)}</ul>
          <button type="button" onClick={() => report.report_id && openReport(report.report_id)}>打开站内年报</button>
        </div>
        <div>
          <strong>待验证 · {profile.question}</strong>
          <p>{profile.check}</p>
          <small>按报道当天检索 · {articleDay} · 可在资讯页扩展日期</small>
          <div className="peer-links">
            {[report.name, '白酒', '开瓶率', '经销商 打款'].map(q =>
              <Link key={q} to={'/news?' + new URLSearchParams({from: articleDay, to: articleDay, q})}>{q}</Link>)}
          </div>
          <p><Link to="/news/9481817?check=1" state={{fromList:'/cninfo-reports'}}>12 月 23 日 · 虎嗅谈开瓶率与打款</Link>{' '}{profile.mention}
            后续报道不能证明 2025 年现金变化的原因。</p>
        </div>
      </> : <p>{report?.name ?? '该公司'} · 年报未匹配已核原件，暂不展示主营业务与资讯线索。</p>}
    </div>
  </section>;
}
