import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { axe } from 'jest-axe';
import Scenarios from '@/pages/Scenarios';
import { decimal, reverseDcf, stressTest } from '@/pages/Scenarios/calculate';

afterEach(cleanup);

const inputs = {
  date: '2026-09-30', marketCap: 900, netDebt: 100,
  fcff: 100, years: 5, wacc: 10, terminal: 0,
};

describe('reverse DCF', () => {
  it('matches the flat perpetuity and reconciles both present values', () => {
    const result = reverseDcf(inputs);
    expect(result.growth).toBeCloseTo(0, 9);
    expect(result.terminalValue).toBeCloseTo(1000);
    expect(result.terminalPV).toBeCloseTo(1000 / 1.1 ** 5);
    expect(result.total).toBeCloseTo(1000);
  });

  it('recovers a contraction with net cash and a growing terminal value', () => {
    // One year: FCFF1 = 90, TV1 = 90 * 1.02 / 0.08.
    const ev = (90 + 90 * 1.02 / 0.08) / 1.1;
    const result = reverseDcf({ ...inputs, years: 1, marketCap: ev + 50, netDebt: -50, terminal: 2 });
    expect(result.growth).toBeCloseTo(-10);
    expect(result.finalFcff).toBeCloseTo(90);
  });

  it('preserves growth rates at the search endpoints', () => {
    for (const [marketCap, growth] of [[10, -99], [3000, 200]]) {
      expect(reverseDcf({ ...inputs, years: 1, netDebt: 0, marketCap }).growth).toBeCloseTo(growth);
    }
  });

  it.each([
    { date: '2025-02-29' }, { marketCap: 0 }, { netDebt: -900 }, { fcff: 0 }, { fcff: -1 },
    { years: 0.5 }, { years: 31 }, { wacc: 0 }, { terminal: 10 }, { terminal: -100 },
    { wacc: NaN }, { marketCap: Infinity },
  ])('rejects an invalid assumption %j', patch => {
    expect(reverseDcf({ ...inputs, ...patch }).error).toBeTruthy();
  });

  it('reports unreachable prices instead of clamping the growth', () => {
    expect(reverseDcf({ ...inputs, marketCap: 1e12 }).error).toContain('无解');
    expect(reverseDcf({ ...inputs, marketCap: 0.1, netDebt: 0 }).error).toContain('无解');
  });

  it('does not coerce blanks or malformed decimals to zero', () => {
    for (const value of [' ', '10%', '0x10', '1e3', '-']) expect(decimal(value)).toBeNaN();
    expect(decimal(' -0.75 ')).toEqual(-0.75);
  });
});

describe('portfolio stress', () => {
  it('compounds FX, accounts for absent inputs once and never rescales known weights', () => {
    const result = stressTest([
      { weight: 40, shock: -20, fx: 10 }, { weight: 10, shock: 5 },
      { weight: 20, shock: null, fx: null }, { weight: 15, shock: -1, fx: null },
    ]);
    expect(result).toMatchObject({
      covered: 50, unknown: 50, missingShock: 20, missingFx: 15, unassigned: 15,
      contributions: [-4.8, 0.5, null, null],
    });
    expect(result.impact).toBeCloseTo(-4.3);
  });

  it('distinguishes no data from zero return', () => {
    expect(stressTest([{ weight: 100, shock: null }]).impact).toBeNull();
    expect(stressTest([{ weight: 100, shock: 0 }]).impact).toBe(0);
  });

  it('rejects leverage and invalid shocks or weights', () => {
    expect(stressTest([{ weight: 60, shock: -1 }, { weight: 41, shock: null }]).error).toContain('超过');
    for (const row of [{ weight: -1 }, { weight: NaN }, { shock: -101 }, { fx: NaN }])
      expect(stressTest([{ weight: 80, shock: -1, ...row }]).error).toBeTruthy();
  });
});

it('labels examples, handles bad inputs and resets just the active scenario', async () => {
  const page = render(<MemoryRouter initialEntries={['/scenarios?symbol=AAA%26B']}
    future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Scenarios /></MemoryRouter>);
  expect(screen.getByRole('link')).toHaveAttribute('href', '/research-desk?symbol=AAA%26B');
  expect(screen.getByText(/演示数据/)).toBeInTheDocument();
  expect((await axe(page.container)).violations).toEqual([]);
  fireEvent.change(screen.getByLabelText('基期 FCFF'), { target: { value: '-1' } });
  expect(screen.getByText(/零或负现金流/)).toBeInTheDocument();
  expect(screen.queryByRole('table')).toBeNull();
  fireEvent.click(screen.getByText('组合压力测试'));
  expect(screen.getByText('未覆盖 15.00%')).toBeInTheDocument();
  expect((await axe(page.container)).violations).toEqual([]);
  fireEvent.change(screen.getAllByLabelText('涨跌（%）')[0], { target: { value: '' } });
  expect(screen.getByText('未覆盖 60.00%')).toBeInTheDocument();
  fireEvent.click(screen.getByText('添加一项'));
  expect(screen.getAllByLabelText('持仓名称')).toHaveLength(4);
  fireEvent.click(screen.getByLabelText('删除第 4 项'));
  fireEvent.click(screen.getByText('重置示例'));
  expect(screen.getByText('未覆盖 15.00%')).toBeInTheDocument();
  fireEvent.click(screen.getByText('反向 DCF'));
  expect(screen.getByText(/零或负现金流/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('重置示例'));
  expect(screen.getByRole('table')).toBeInTheDocument();
});
