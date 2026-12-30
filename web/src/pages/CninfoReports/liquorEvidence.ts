export type Report = {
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



export function evidence(report: Report) {
  const profile = profiles[report.symbol];
  if (!profile || report.issue || !report.report_id || report.source !== 'cninfo'
    || report.sha256 !== profile.sha256 || report.announcement !== profile.announcement
    || report.date !== profile.date || report.name !== profile.name) return;
  return profile;
}

// Physical pages, amounts in CNY cents, 2025 followed by the 2024 comparative.
// Bind each row to the same original and revision checks used by PeerBusiness.
export type Pair = readonly [number, number];
type Flow = { pages: [number,number]; sales: Pair; incoming: Pair; paid: Pair; tax: Pair };
export const flows: Record<string,Flow> = {
  '1225259544': {pages:[82,82], sales:[322763839477,534764831758], incoming:[331930012902,545665198965],
    paid:[394360915575,471303319744], tax:[109058610397,177774809319]},
  '1225245218': {pages:[63,63], sales:[1138280413314,1227420464825], incoming:[1202331207832,1255196212213],
    paid:[1051515346816,968524663210], tax:[355504086504,385807489533]},
  '1225145285': {pages:[80,81], sales:[402870887334,644606045795], incoming:[407645168304,645436719339],
    paid:[429262671929,499511792133], tax:[158506586319,200175779580]},
};

export function questionSource(symbol:string) {
  if (!Object.hasOwnProperty.call(profiles,symbol)) return;
  const profile = profiles[symbol];
  const flow = flows[profile.announcement];
  if (!flow) return;
  const pages = [...new Set(flow.pages)].join('、');
  return profile.name+' 2025 年报，披露于 '+profile.date+'，巨潮公告 '+profile.announcement+'，合并现金流量表第 '+pages+' 页（人民币元）。';
}

// Restore only the fixed, explicitly retained citation, never a symbol-only match.
export function cashReference(symbol: string, thesis: string) {
  const citation = questionSource(symbol);
  if (!citation || !thesis.split('\n').some(line => line.trim() === citation)) return;
  const {name, date, announcement, sha256} = profiles[symbol];
  const pages = [...new Set(flows[announcement].pages)];
  return {
    name, date, announcement, sha256, pages,
    pdf: 'https://static.cninfo.com.cn/finalpage/' + date + '/' + announcement + '.PDF',
    peer: cashQuestionPath(symbol),
  };
}

export function cashQuestionPath(symbol?: string) {
  const query = new URLSearchParams({peers:'liquor-2025'});
  if (symbol && questionSource(symbol)) {
    query.set('issuer', symbol);
    query.set('metric', 'operating');
  }
  return '/cninfo-reports?' + query + '#cash-question';
}
