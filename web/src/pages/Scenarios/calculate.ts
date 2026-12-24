// All rates, portfolio weights and shocks are in percentage points.
export interface Assumptions {
  date: string;
  marketCap: number;
  netDebt: number;
  fcff: number;
  years: number;
  wacc: number;
  terminal: number;
}

export function decimal(value: string) {
  return /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(value.trim()) ? Number(value) : NaN;
}

export function reverseDcf({ date, marketCap, netDebt, fcff, years, wacc, terminal }: Assumptions) {
  const timestamp = Date.parse(date);
  if (!Number.isFinite(timestamp) || new Date(timestamp).toISOString().slice(0, 10) !== date)
    return { error: '请填写有效的估值基准日。' };
  if (![marketCap, netDebt, fcff, years, wacc, terminal].every(Number.isFinite))
    return { error: '请完整填写数字，净债务为零时请填 0。' };
  if (marketCap <= 0 || fcff <= 0)
    return { error: '市值与基期 FCFF 均须为正。零或负现金流不适用本模型。' };
  const ev = marketCap + netDebt;
  if (!Number.isFinite(ev) || ev <= 0)
    return { error: '市值加净债务须为正，请检查金额、单位和净现金符号。' };
  if (!Number.isInteger(years) || years < 1 || years > 30)
    return { error: '预测期须为 1 至 30 的整数年。' };
  if (wacc <= 0 || terminal <= -100 || terminal >= wacc)
    return { error: 'WACC 须为正，永续增长率须大于 -100% 且低于 WACC。' };

  const discount = 1 + wacc / 100;
  const multiple = (100 + terminal) / (wacc - terminal);
  function project(growth: number) {
    let finalFcff = fcff;
    let cashPV = 0;
    for (let year = 1; year <= years; year++) {
      finalFcff *= 1 + growth / 100;
      cashPV += finalFcff / discount ** year;
    }
    const terminalValue = finalFcff * multiple;
    const terminalPV = terminalValue / discount ** years;
    return { cashPV, finalFcff, terminalValue, terminalPV, total: cashPV + terminalPV };
  }

  // With positive cash flows the present value is monotone in growth.
  let low = -99;
  let high = 200;
  if (project(low).total / ev > 1 + 1e-12 || project(high).total / ev < 1 - 1e-12)
    return { error: '在年增长率 -99% 至 200% 内无解，请检查市值、现金流与折现假设。' };
  for (let i = 0; i < 64; i++) {
    const mid = (low + high) / 2;
    if (project(mid).total < ev) low = mid;
    else high = mid;
  }
  const growth = (low + high) / 2;
  const result = project(growth);
  if (!Number.isFinite(result.total) || Math.abs(result.total / ev - 1) > 1e-8)
    return { error: '数值超出计算精度，请检查金额和利率。' };
  return { ev, growth, ...result };
}

export interface Exposure {
  weight: number;
  shock: number | null;
  // Omitted for home currency. null means the FX shock is unknown.
  fx?: number | null;
}

export function stressTest(rows: Exposure[]) {
  const validShock = (n: number | null) => n === null || (Number.isFinite(n) && n >= -100);
  let allocated = 0;
  let covered = 0;
  let missingShock = 0;
  let missingFx = 0;
  let total = 0;
  const contributions: (number | null)[] = [];
  for (const [index, { weight, shock, fx = 0 }] of rows.entries()) {
    if (!Number.isFinite(weight) || weight <= 0 || weight > 100)
      return { error: `第 ${index + 1} 项权重须大于 0 且不超过 100%。` };
    if (!validShock(shock) || !validShock(fx))
      return { error: `第 ${index + 1} 项涨跌幅和汇率变动须为不低于 -100% 的数字，未知时留空。` };
    allocated += weight;
    if (shock === null || fx === null) {
      if (shock === null) missingShock += weight;
      else missingFx += weight;
      contributions.push(null);
      continue;
    }
    const contribution = weight * (shock + fx + shock * fx / 100) / 100;
    total += contribution;
    if (!Number.isFinite(total)) return { error: '变动幅度超出计算精度。' };
    contributions.push(contribution);
    covered += weight;
  }
  if (allocated > 100 + 1e-10) return { error: '权重合计超过 100%，请排除杠杆及重复计算。' };
  const unassigned = Math.max(0, 100 - allocated);
  return {
    contributions, covered, unassigned, missingShock, missingFx,
    unknown: unassigned + missingShock + missingFx,
    impact: covered > 0 ? total : null,
  };
}
