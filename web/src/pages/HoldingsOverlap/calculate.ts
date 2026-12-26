export type Holding = { holding_code: string; holding_name?: string | null; weight: number | null };
type Basket = { fund: string; holdings: Holding[]; allocation: number };

export function commonPeriods(periods: string[][]) {
  return [...new Set(periods[0] || [])].filter(date => date && periods.every(list => list.includes(date))).sort().reverse();
}

// Inputs are fractions of fund NAV. Missing disclosure never increases estimated overlap.
export function analyzeHoldings(baskets: Basket[]) {
  const total = baskets.reduce((sum, b) => sum + b.allocation, 0);
  if (baskets.length < 2 || new Set(baskets.map(b => b.fund)).size !== baskets.length ||
      !Number.isFinite(total) || baskets.some(b => !(b.allocation > 0))) return null;
  // Preserve explicit venue identity whenever a six-digit code is ambiguous.
  const venues = new Map<string, Set<string>>();
  for (const { holdings } of baskets) {
    for (const row of holdings) {
      const match = /^(\d{6})\.(SH|SS|SZ|BJ)$/.exec(row.holding_code.trim().toUpperCase());
      if (!match) continue;
      const seen = venues.get(match[1]) ?? new Set<string>();
      seen.add(match[2] === 'SS' ? 'SH' : match[2]);
      venues.set(match[1], seen);
    }
  }
  const names = new Map<string, string>();
  const funds = baskets.map(({ fund, allocation, holdings }) => {
    const weights = new Map<string, number>();
    let skipped = 0;
    for (const row of holdings) {
      // Only normalize explicit mainland codes. Never collapse US class suffixes.
      const raw = row.holding_code.trim().toUpperCase().replace(/^(\d{6})\.SS$/, '$1.SH');
      const bare = raw.replace(/^(\d{6})\.(SH|SZ|BJ)$/, '$1');
      const id = (venues.get(bare)?.size ?? 0) > 1 ? raw : bare;
      const weight = row.weight;
      if (!id || !weight || !Number.isFinite(weight) || weight < 0 || weight > 1) {
        skipped++;
        continue;
      }
      if (weights.has(id)) skipped++;
      if ((weights.get(id) ?? 0) >= weight) continue;
      weights.set(id, weight);
      if (row.holding_name) names.set(id, row.holding_name);
    }
    const coverage = Array.from(weights.values()).reduce((a, b) => a + b, 0);
    return { fund, fraction: allocation / total, weights, coverage, skipped };
  });
  if (funds.some(f => !f.weights.size || f.coverage > 1 + 1e-8)) return null;
  const codes = new Set(funds.flatMap(f => [...f.weights.keys()]));
  const stocks = [...codes].map(code => {
    const contributions = funds.filter(f => f.weights.has(code)).map(f => ({
      fund: f.fund, weighted: f.weights.get(code)! * f.fraction,
    }));
    return { code, name: names.get(code), contributions, exposure: contributions.reduce((n, c) => n + c.weighted, 0) };
  }).sort((a, b) => b.exposure - a.exposure);
  const pairs = funds.flatMap((a, i) => funds.slice(i + 1).map(b => {
    const common = [...a.weights.keys()].filter(code => b.weights.has(code));
    const overlap = common.reduce((n, code) => n + Math.min(a.weights.get(code)!, b.weights.get(code)!), 0);
    return { a: a.fund, b: b.fund, overlap, count: common.length };
  })).sort((a, b) => b.overlap - a.overlap);
  const coverage = Math.min(1, funds.reduce((n, f) => n + f.coverage * f.fraction, 0));
  return { funds, stocks, pairs, coverage };
}
