import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import StrategyGuide from '@/components/workflow/StrategyGuide';

afterEach(cleanup);

it.each([
  ['library', '创建配置', '不会创建回测'],
  ['strategies', '两组对照', '保留原配置'],
  ['backtests', '第一次回测', '0.1%'],
  ['result', '是否稳健', '逐笔费用'],
  ['signals', '核实依据', '入库时间'],
  ['portfolio', '看模拟账户', '没有换汇'],
  ['paper', '第一笔模拟', '不会挂单等待'],
] as const)('reveals three read-only steps for %s without submitting', (topic, heading, detail) => {
  const submit = vi.fn();
  const { container } = render(<MemoryRouter>
    <form onSubmit={submit}><StrategyGuide topic={topic} /></form>
  </MemoryRouter>);
  const guide = container.querySelector('details')!;
  const summary = guide.querySelector('summary')!;
  expect(guide.open).toBe(false);
  expect(summary).toHaveTextContent(heading);
  fireEvent.click(summary);
  expect(guide.open).toBe(true);
  expect(screen.getAllByRole('listitem')).toHaveLength(3);
  expect(guide).toHaveTextContent(detail);
  expect(guide.querySelector('input, button, dialog')).toBeNull();
  fireEvent.click(summary);
  expect(guide.open).toBe(false);
  expect(submit).not.toHaveBeenCalled();
});

it('offers only navigation to the library or the simulated account', () => {
  render(<MemoryRouter>
    <StrategyGuide topic="backtests" />
    <StrategyGuide topic="signals" />
  </MemoryRouter>);
  fireEvent.click(screen.getByText(/第一次回测/));
  fireEvent.click(screen.getByText(/看到买卖信号/));
  expect(screen.getByRole('link', { name: '策略库' })).toHaveAttribute('href', '/strategy-library');
  expect(screen.getByRole('link', { name: '模拟交易' })).toHaveAttribute('href', '/paper-trading');
});
