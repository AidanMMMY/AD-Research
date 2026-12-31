// Hand-checked public exhibits. Page numbers are PDF viewer positions, not printed folios.
// A snapshot starts after publication. Neither a fiscal period nor a quote proves availability.
interface Filing {
  asOf: string;
  published: string;
  period: string;
  id: string;
  evidence: { topic: string; fact: string; page: number }[];
  limit: string;
}

export interface MetalInquiry {
  code: 'AL0' | 'CU0';
  issuer: string;
  symbol: string;
  question: string;
  thesis: string;
  contrary: string;
  filings: Filing[];
}

const inquiries: MetalInquiry[] = [
  {
    code: 'AL0', issuer: '云铝股份', symbol: '000807.SZ',
    question: '氧化铝和用电成本下降，能否改善电解铝毛利率？',
    thesis: '若吨铝氧化铝耗用成本和用电成本合计同比下降，电解铝毛利率会同比上升。另查电网、汽车用铝分项交付。',
    contrary: '若单位投入成本下降而毛利率未升，核对实际售价和产量变化。若毛利率只随售价上升，成本解释仍待证。未拆出采购价、用量或电费时保留未知。',
    filings: [
      {
        asOf: '2026-03-30', published: '2026-03-28', period: '2025 年报', id: '1225043142',
        evidence: [
          { topic: '铝产品成本', fact: '原材料占营业成本 59.14%，燃料及动力占 33.62%。', page: 21 },
          { topic: '公司产销', fact: '铝商品销量 323.44 万吨，同比增长 7.06%。期末库存 4.31 万吨，同比下降 16.47%。', page: 20 },
        ],
        limit: '原材料还含其他投入，燃料及动力也不能全算作电费。公司库存变化无法代表交易所仓单或全市场供需。',
      },
      {
        asOf: '2026-08-31', published: '2026-08-28', period: '2026 半年报', id: '1225522152',
        evidence: [
          { topic: '电解铝毛利', fact: '上半年电解铝毛利率 34.04%，比上年同期提高 19.02 个百分点。同期该产品营业收入增长 20.53%，营业成本下降 6.44%。', page: 21 },
          { topic: '原铝投入', fact: '原铝分部采购氧化铝和电力，氧化铝分部也向集团内部供货。外部报价不能替代实际耗用成本。', page: 134 },
          { topic: '终端用途', fact: '公司列举了输电线路及汽车轻量化相关用途。具体电网、车企订单与交付增量仍待核实。', page: 15 },
        ],
        limit: '毛利率改善已有依据。销售价格、产销量和单位成本贡献尚未拆清。年报成本占比与半年报产品毛利率口径不同。',
      },
    ],
  },
  {
    code: 'CU0', issuer: '金田股份', symbol: '601609.SH',
    question: '数据中心建设能否持续拉动机架母线和散热铜材出货？',
    thesis: '数据中心配电与散热需求将推动机架母线、算力散热铜基材销量持续同比增长。另查电网基建交付，避免混入普通线缆需求。',
    contrary: '若扩产后同口径销量停滞或下降，检查项目延期、客户去库存与订单取消。电网投资额、铜价或公司总营收单独上升均不足以支持判断。',
    filings: [
      {
        asOf: '2026-04-27', published: '2026-04-24', period: '2025 年报', id: '1225158123',
        evidence: [
          { topic: '电网基建', fact: '年报行业回顾列示，2025 年电网工程建设完成投资增长 5.1%。这是行业背景，未拆出公司电网订单。', page: 13 },
          { topic: '算力扩产', fact: '公司计划在越南建设年产 3 万吨液冷散热及机架母线用高精密铜排项目。', page: 16 },
          { topic: '公司产销', fact: '铜线（排）销量同比增长 3.80%，其他铜及铜合金产品销量下降 9.04%。', page: 23 },
        ],
        limit: '项目规划不等于已投产。铜线（排）包含多种用途，无法用总销量推断数据中心分项交付。',
      },
      {
        asOf: '2026-08-20', published: '2026-08-19', period: '2026 半年报', id: '1225479837',
        evidence: [
          { topic: '算力出货', fact: '上半年机架母线铜基材销量 3,185 吨，同比增长 94%。算力散热铜基材销量 1.27 万吨，同比增长 68%。', page: 14 },
        ],
        limit: '两项分产品销量增长支持当期需求判断。未核实新增订单、越南项目贡献或行业整体供需，下一期能否延续仍未知。',
      },
    ],
  },
];

export function inquiryFor(code: string) {
  return inquiries.find(row => row.code === code);
}

export function original(filing: Filing, page: number) {
  return 'https://static.cninfo.com.cn/finalpage/' + filing.published + '/' + filing.id + '.PDF#page=' + page;
}

export function sample(inquiry: MetalInquiry, day: string) {
  const selected = inquiry.filings.find(item => item.asOf === day);
  if (!selected) return;
  const filings = inquiry.filings.filter(item => item.asOf <= day);
  const sources = filings.map(f => f.period + ' ' + f.published + ' 巨潮 ' + f.id +
    ' PDF 第 ' + f.evidence.map(e => e.page).join('、') + ' 页');
  const citation = inquiry.issuer + ' · 外部原件 · 截至 ' + day + ' · ' + sources.join(' / ');
  return {
    day, filings, citation, inquiry,
    thesis: '待验证假设 · ' + inquiry.thesis + '\n' + selected.evidence[0].fact + selected.limit + '\n' + citation,
    contrary: inquiry.contrary,
    link: '/futures?contract=' + inquiry.code + '&date=' + day + '&span=ALL#commodity-inquiry',
    draft: '/research-desk?symbol=' + inquiry.symbol + '&question=' + inquiry.code + '&metalAsOf=' + day,
  };
}

// No consent, free text, URLs or arbitrary dates are accepted from the query string.
export function commodityDraft(symbol: string, params: URLSearchParams) {
  const inquiry = inquiryFor(params.get('question') ?? '');
  const fields = ['symbol', 'question', 'metalAsOf'];
  if (inquiry?.symbol !== symbol || params.get('symbol') !== symbol ||
      fields.some(key => params.getAll(key).length !== 1) ||
      Array.from(params.keys()).some(key => !fields.includes(key))) return;
  return sample(inquiry, params.get('metalAsOf')!);
}

export function commodityReference(symbol: string, text: string) {
  const inquiry = inquiries.find(item => item.symbol === symbol);
  if (!inquiry) return;
  return inquiry.filings.map(f => sample(inquiry, f.asOf)!).find(item => text.endsWith('\n' + item.citation));
}
