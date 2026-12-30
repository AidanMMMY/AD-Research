import { etfUnits } from '@/pages/FundFlow/etfNumbers';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import MarketCapNote from '@/pages/InstrumentList/MarketCapNote';
import EtfFlowNote from '@/pages/FundFlow/EtfFlowNote';

afterEach(cleanup);

const us = {market:'US', instrument_type:'STOCK', code:'TEST.US', name:'Test'};
const etf = {...us, instrument_type:'ETF'};
const full = {shares:10, estimates:10, premiums:0};

it('counts only the current page of US stocks and retires when coverage recovers',()=>{
  const {container, rerender}=render(<MarketCapNote params={{}} items={[
    us,{...us,market_cap:1},etf,{...us,market:'A股'},
  ]}/>);
  const summary = screen.getByText(/本页 2 只美股中有 1 只/);
  fireEvent.click(summary);
  expect(container.querySelector('details')).toHaveAttribute('open');
  expect(screen.getByText(/分批核对/)).toBeVisible();
  rerender(<MarketCapNote params={{}} items={[{...us,market_cap:1}, etf]}/>);
  expect(container).toBeEmptyDOMElement();
});

it('explains exclusions even if a size filter has hidden all US results',()=>{
  const {container,rerender}=render(<MarketCapNote params={{market:'US',min_fund_size:0}} items={[]}/>);
  expect(screen.getByText(/清除规模条件/)).toBeVisible();
  rerender(<MarketCapNote params={{market:'US',instrument_type:'ETF',max_fund_size:1}} items={[]}/>);
  expect(container).toBeEmptyDOMElement();
});

it('keeps day coverage separate from the page and withheld values separate from missing shares',()=>{
  const {rerender}=render(<EtfFlowNote total={10} pageMissing
    coverage={{...full,estimates:8,withheld_estimates:1}}/>);
  expect(screen.getByText(/10 条记录中有 8 条.*本页暂无估算.*已撤下 1 条/)).toBeVisible();
  expect(screen.queryByText(/08:45/)).toBeNull();
  rerender(<EtfFlowNote total={10} pageMissing coverage={{shares:0, estimates:0, premiums:8}}/>);
  expect(screen.getByText(/未取得份额.*不代表零/)).toBeVisible();
  fireEvent.click(screen.getByText(/未取得份额/));
  expect(screen.getByText(/计划在交易日.*补查前一交易日.*溢价优先/)).toBeVisible();
});

it('does not extrapolate from a page or warn for empty and healthy data',()=>{
  const {container, rerender}=render(<EtfFlowNote pageMissing total={500}/>);
  expect(screen.getByText(/本页暂无净流入/)).toBeVisible();
  expect(container.textContent).not.toContain('500');
  rerender(<EtfFlowNote total={0} coverage={{estimates:0,shares:0,premiums:0}} pageMissing={false}/>);
  expect(container).toBeEmptyDOMElement();
  rerender(<EtfFlowNote total={10} coverage={full} pageMissing={false}/>);
  expect(container).toBeEmptyDOMElement();
});

it('distinguishes unavailable, true zero and small nonzero ETF observations',()=>{
  for (const key of ['shares_change','turnover'] as const) {
    expect(etfUnits(null,key)).toBe('—');
    expect(etfUnits(0,key)).toBe('0');
  }
  expect(etfUnits(-1,'shares_change')).toBe('-0.0001');
  expect(etfUnits(4500,'shares_change')).toBe('0.45');
  expect(etfUnits(1234.567,'turnover')).toBe('1,234.567');
  render(<EtfFlowNote total={10} coverage={full} pageMissing={false} missingTurnover={2}/>);
  expect(screen.getByText(/本页 2 条缺成交额/)).toBeVisible();
  expect(screen.queryByText(/本页暂无净流入估算/)).toBeNull();
});
