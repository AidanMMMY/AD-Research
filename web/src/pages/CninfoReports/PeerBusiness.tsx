import { Link } from 'react-router-dom';

type Report = {
  name: string; symbol: string; source?: string; report_id?: number; issue?: string;
  date?: string; announcement?: string; sha256?: string; url?: string;
};

type Profile = {
  name: string; date: string; announcement: string; sha256: string;
  facts: [string, number][];
  question: string; check: string; mention: string;
};

// Reviewed against these exact PDFs. A new filing must be reviewed before reuse.
const profiles: Record<string, Profile> = {
  '600779.SH': {
    name: '水井坊', date: '2026-04-30', announcement: '1225259544',
    sha256: 'e4e0e9a8fa33924cd7318aa1bbd181305490d4932af9a2cd0a8c94f4f4098cb8',
    facts: [
      ['高档产品包括第一坊、水井坊系列，中档包括天号陈等。', 19],
      ['销售模式单列批发代理，地区分国内、国外。', 18],
      ['渠道核对入口为经销商情况。', 25],
    ],
    question: '批发代理变化是否伴随回款放缓？',
    check: '对照销售收现与营业收入。若收现稳定，转查采购付现与税费时点。',
    mention: '水井坊在正文中提及一次，具体影响待核。',
  },
  '603369.SH': {
    name: '今世缘', date: '2026-04-29', announcement: '1225245218',
    sha256: '837871f1ce9300beec0e3de41a72ba5439f53acf8193ae7927e5901baf24db5f',
    facts: [
      ['生产和销售白酒，品牌包括国缘、今世缘、高沟。', 8],
      ['按经营地区与销售模式分别披露，含批发代理。', 13],
      ['省内指江苏，年末省内经销商 782 个、省外 576 个。', 20],
    ],
    question: '现金净流入能否说明当年渠道改善？',
    check: '对照销售收现和合同负债，排查前期回款与支出后移。不同公司的“省外”范围各异。',
    mention: '正文未提今世缘，仅供同业观察。',
  },
  '603589.SH': {
    name: '口子窖', date: '2026-04-23', announcement: '1225145285',
    sha256: '9b1d7688b2467ea3b890cee8385f1dadf3a3a8b13d7d45644b297bf51d10d407',
    facts: [
      ['主要经营环节为采购、生产和销售。', 9],
      ['销售模式分为直销（含团购）和批发代理。', 14],
      ['年末安徽省内经销商 564 个、省外 570 个。', 22],
    ],
    question: '经销网络变化能否解释现金净流出？',
    check: '分开检查销售收现和采购付现。若收现未同步走弱，先核对经营支出的变化。',
    mention: '口子窖在正文中提及一次，具体影响待核。',
  },
};

const articleDay = '2026-12-23';

function evidence(report: Report) {
  const profile = profiles[report.symbol];
  if (!profile || report.issue || !report.report_id || report.source !== 'cninfo'
    || report.sha256 !== profile.sha256 || report.announcement !== profile.announcement
    || report.date !== profile.date || report.name !== profile.name) return;
  return profile;
}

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
          <p><Link to="/news/9481817">12 月 23 日 · 虎嗅谈开瓶率与打款</Link>{' '}{profile.mention}
            后续报道不能证明 2025 年现金变化的原因。</p>
        </div>
      </> : <p>{report?.name ?? '该公司'} · 年报未匹配已核原件，暂不展示主营业务与资讯线索。</p>}
    </div>
  </section>;
}
