import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { marketApi } from '@/api';
import InstrumentDetail from '@/pages/InstrumentDetail';
import KLineChart from '@/components/KLineChart';

vi.mock('@/hooks/useAIHelp',()=>({useAIHelp:()=>({open:vi.fn()})}));
vi.mock('@/hooks/useScores',()=>({useScoreTemplates:()=>({}), useInstrumentScore:()=>({})}));
vi.mock('@/hooks/useFavorites',()=>({useFavoriteStatus:()=>({})}));
vi.mock('@/hooks/useInstrumentList',()=>({
  useInstrumentDetail:(code:string)=>({data:{code,market:code==='BTC'?'CRYPTO':'A股',name:'隔离行情'}}),
}));
vi.mock('@/components/TypeAwareModules',()=>({default:()=>null}));
vi.mock('@/api',()=>({marketApi:{history:vi.fn(),indicators:vi.fn(async()=>({data:null}))}}));

const charts = vi.hoisted(()=>vi.fn());
vi.mock('lightweight-charts',()=>({createChart:charts,ColorType:{},CrosshairMode:{},LineStyle:{}}));
function series() { return {setData:vi.fn()}; }
function chart(container:HTMLElement) {
  const el=document.createElement('div');
  container.appendChild(el);
  const time={
    subscribeVisibleLogicalRangeChange:vi.fn(),unsubscribeVisibleLogicalRangeChange:vi.fn(),
    subscribeSizeChange:vi.fn(),unsubscribeSizeChange:vi.fn(),
    getVisibleLogicalRange:()=>null, setVisibleLogicalRange:vi.fn(),fitContent:vi.fn(),
  };
  return {timeScale:()=>time,chartElement:()=>el,remove:()=>el.remove(),
    addCandlestickSeries:vi.fn(series),addHistogramSeries:vi.fn(series),addLineSeries:vi.fn(series),
    subscribeCrosshairMove:vi.fn(),applyOptions:vi.fn()};
}
const data=Array.from({length:18},(_,n)=>({
  trade_date:'2026-12-'+String(n+1).padStart(2,'0'),open:90,low:88,high:103,
  close:100+n%2,volume:n===3?NaN:77000,adj_factor:n===0?1:2,
}));
const error={isAxiosError:true,response:{status:422,data:{detail:{code:'adjustment_discontinuity',start:'2025-01-01',end:'2025-01-02'}}}};
function mount(code='600519.SH') {
  const cache = new QueryClient({defaultOptions:{queries:{retryDelay:1}}});
  cache.setQueryData(['instrument-history',code,120,true],{items:data});
  render(<QueryClientProvider client={cache}>
    <MemoryRouter initialEntries={['/instruments/'+code]} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      <Routes><Route path="/instruments/:code" element={<InstrumentDetail/>}/></Routes>
    </MemoryRouter>
  </QueryClientProvider>);
}
beforeEach(()=>{
  charts.mockImplementation(chart);
  vi.stubGlobal('ResizeObserver',class { observe(){} disconnect(){} unobserve(){} });
  vi.stubGlobal('matchMedia',()=>({matches:false,addListener:vi.fn(),removeListener:vi.fn(),addEventListener:vi.fn(),removeEventListener:vi.fn()}));
});
afterEach(()=>{cleanup();vi.clearAllMocks();vi.unstubAllGlobals();});

it('invalidates a stale adjusted quote on specific 422 and switches to raw only by request',async()=>{
  vi.mocked(marketApi.history).mockRejectedValueOnce(error).mockResolvedValue({data:{items:data}});
  mount();
  const button=await screen.findByRole('button',{name:'切换到不复权'});
  expect(screen.getByText('前复权基准待核')).toBeVisible();
  expect(screen.getByText(/2025-01-01 至 2025-01-02 的复权因子衔接待核/)).toBeVisible();
  expect(document.querySelector('.kline-chart')).toBeNull();
  expect(marketApi.history).toHaveBeenCalledTimes(1);
  expect(marketApi.history).toHaveBeenCalledWith('600519.SH',{limit:120,adjusted:true});
  fireEvent.click(button);
  await screen.findByText('2026-12-18 · 不复权收盘');
  expect(marketApi.history).toHaveBeenLastCalledWith('600519.SH',{limit:120,adjusted:false});
  const price=charts.mock.results.at(-3)!.value;
  expect(price.addCandlestickSeries.mock.results[0].value.setData.mock.calls[0][0][0].close).toBe(100);
});

it('does not diagnose adjustment failure for a generic 422',async()=>{
  vi.mocked(marketApi.history).mockRejectedValue({isAxiosError:true,response:{status:422,data:{detail:[]}}});
  mount();
  await screen.findByText('行情读取失败',{selector:'.ant-alert-message'});
  expect(screen.queryByText('切换到不复权')).toBeNull();
});

it('does not offer raw for crypto',async()=>{
  vi.mocked(marketApi.history).mockRejectedValue(error);
  mount('BTC');
  await screen.findByText('行情读取失败',{selector:'.ant-alert-message'});
  expect(marketApi.history).toHaveBeenCalledWith('BTC',{limit:120,adjusted:false});
  expect(screen.queryByText('切换到不复权')).toBeNull();
});

it('keeps separate plot scales, dates and source values through adjustment and zoom',async()=>{
  render(<KLineChart adjusted data={data} overlays={{rsi:true,macd:true}}/>);
  await waitFor(()=>expect(charts).toHaveBeenCalledTimes(4));
  const [price,volume,rsi,macd]=charts.mock.results.map(c=>c.value);
  const candle=price.addCandlestickSeries.mock.results[0].value.setData.mock.calls[0][0];
  const bars=volume.addHistogramSeries.mock.results[0].value.setData.mock.calls[0][0];
  expect(candle[0].close).toBe(50);
  expect(candle[17].close).toBe(101);
  expect(data[0].close).toBe(100);
  expect(bars[0].value).toBe(77000);
  expect(bars[3]).toEqual({time:data[3].trade_date});
  const axis=rsi.addLineSeries.mock.calls[0][0].autoscaleInfoProvider;
  expect(axis().priceRange).toEqual({minValue:0,maxValue:100});
  const points=rsi.addLineSeries.mock.results[0].value.setData.mock.calls[0][0];
  expect(points).toHaveLength(18);
  expect(points[0]).toEqual({time:data[0].trade_date});
  expect(points[14].value).toBeGreaterThan(0);
  const scale=price.addCandlestickSeries.mock.calls[0][0].autoscaleInfoProvider;
  const min=(v:number)=>scale(()=>({priceRange:{minValue:v,maxValue:2500}})).priceRange.minValue;
  expect(min(2)).toBe(0);
  expect(min(-21)).toBeLessThanOrEqual(-21);
  const window={from:1,to:15};
  for (const [listener] of price.timeScale().subscribeVisibleLogicalRangeChange.mock.calls) listener(window);
  for(const pane of [volume,rsi,macd]) expect(pane.timeScale().setVisibleLogicalRange).toHaveBeenCalledWith(window);
});

it('keeps the date axis on the price chart if lower panes have no observations',()=>{
  render(<KLineChart data={data.slice(0,10).map(d=>({...d,volume:NaN}))}/>);
  expect(charts).toHaveBeenCalledTimes(1);
  expect(charts.mock.calls[0][1].timeScale.visible).toBe(true);
  expect(screen.getByText('暂无成交量')).toBeVisible();
  expect(screen.getByText('样本不足，暂无 RSI')).toBeVisible();
});
