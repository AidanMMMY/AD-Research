// Reviewed public exhibits only. Do not accept issuer, evidence or destinations from prose.
export const dates = ['2026-11-07', '2026-12-05'] as const;
export type Cutoff = typeof dates[number];
export const question = 'ai-transmission';
export const symbols = ['TER.US', 'WEC.US'] as const;
type SymbolCode = typeof symbols[number];

export const sources = {
  ter: {
    label: 'Teradyne · 10-Q · 10 月 30 日',
    url: 'https://investors.teradyne.com/sec-filings/all-sec-filings/content/0001193125-26-441091/ter-20260927.htm',
  },
  first: {
    label: '微软 · 6 月 23 日公告',
    url: 'https://news.microsoft.com/source/2026/06/23/microsoft-completes-construction-on-first-datacenter-facility-in-mount-pleasant-wisconsin/',
  },
  capex: {
    label: '微软 · 10 月 28 日财报会',
    url: 'https://www.microsoft.com/en-us/investor/events/fy-2027/earnings-fy-2027-q1',
  },
  november: {
    label: 'WEC · 11 月 6 日 · 第 12–13 页',
    url: 'https://www.sec.gov/Archives/edgar/data/783325/000078332526000109/a112026november.htm',
  },
  december: {
    label: 'WEC · 12 月 4 日 · 第 12–13 页',
    url: 'https://www.sec.gov/Archives/edgar/data/783325/000078332526000117/a122026decemberupdatedfi.htm',
  },
};

export function cutoff(raw: string | null) {
  return dates.find(day => day === raw);
}

export function trialPath(day: Cutoff, from?: unknown) {
  const fallback = '/intelligence?view=ai-chain';
  const base = typeof from === 'string' && from.startsWith('/intelligence?') ? from : fallback;
  const params = new URLSearchParams(base.split('#')[0].slice('/intelligence?'.length));
  params.set('view', 'ai-chain');
  params.set('aiAsOf', day);
  return '/intelligence?' + params + '#' + question;
}

function record(symbol: SymbolCode, day: Cutoff) {
  const updated = day === dates[1];
  const test = symbol === 'TER.US';
  const cite = test ? 'Teradyne 2026 三季度 10-Q · 10/30 · 分部收入表 · 0001193125-26-441091'
    : 'WEC 2026 投资者更新 · 11/06' + (updated ? '、12/04' : '') + ' · 附件 99.1 第 12–13 页';
  const citation = '外部原件 · 截至 ' + day + ' · ' + cite;
  const thesis = test
    ? '待验证假设 · AI 相关测试销售的增长也会体现在晶圆测试设备新增订单中。需核对 Teradyne 后续披露的同口径订单与取消量，目前仅有半导体测试分部收入依据。'
    : '待验证假设 · Port Washington 数据中心的供电需求会推动 Ozaukee 输电线路获批。'
      + (updated ? '申请材料已认定齐备，批准与并网仍待核实。' : '现有资料仅见园区施工，输电许可进展待核。');
  const contrary = test
    ? '若同口径新增订单下降或取消增加，核查是否仅为存量订单交付。没有分项披露时保留未知。'
    : '若监管驳回、项目取消或接入延期，修正预期。查监管决定、投运日与实际负荷，不用微软园区预测替代。';
  const originals = test ? [sources.ter]
    : updated ? [sources.november, sources.december] : [sources.november];
  return {day, citation, originals, thesis: thesis + '\n' + citation, contrary};
}

export function aiDraft(symbol: string, params: URLSearchParams) {
  const code = symbols.find(value => value === symbol);
  const day = cutoff(params.get('aiAsOf'));
  if (code && day && params.get('symbol')?.trim().toUpperCase() === code &&
    params.get('question') === question && !params.has('track') &&
    !params.has('report') && !params.has('case') &&
    ['symbol','question','aiAsOf'].every(key => params.getAll(key).length === 1)) {
    return record(code, day);
  }
}

export function aiReference(symbol: string, text: string) {
  const code = symbols.find(value => value === symbol);
  if (!code) return;
  return dates.map(day => record(code, day)).find(row => text.endsWith('\n' + row.citation));
}
