import { describe, expect, it } from 'vitest';
import { currencySortNote, isRowClick, parseLibrary, peerOf, percent, price, sizeLabel } from '@/pages/InstrumentList/library';

const read = (query:string) => parseLibrary(new URLSearchParams(query));
const stock = {code:'AAPL.US',name:'Apple',market:'US',instrument_type:'STOCK',industry:'Consumer electronics',sector:'Tech'};

describe('标的库', () => {
  it('更多菜单、内嵌链接和自选操作不会再次触发行导航', () => {
    const row = document.createElement('tr');
    row.innerHTML = '<td><a><b>研究</b></a></td><td><button>自选</button></td><td>报价</td>';
    expect(isRowClick(row, document.createElement('span'))).toBe(false);
    expect(isRowClick(row, row.querySelector('b')!)).toBe(false);
    expect(isRowClick(row, row.querySelector('button')!)).toBe(false);
    expect(isRowClick(row, row.cells[2])).toBe(true);
  });
  it('旧链接与跨页排序能恢复', () => {
    expect(read('q=苹果&type=stock&page=3&limit=25&sort=-change')).toMatchObject({
      search:'苹果',instrument_type:'STOCK',page:3,page_size:25,sort:'-change',with_quotes:true,
    });
  });
  it('忽略无效页码、排序与金额', () => {
    expect(read('page=-3&limit=500&min_fund_size=NaN&sort=constructor')).toMatchObject({
      page:1,page_size:50,min_fund_size:undefined,sort:undefined,
    });
  });
  it('保留零和否，缺失值不转为零', () => {
    expect(read('is_qdii=false&min_fund_size=0')).toMatchObject({is_qdii:false,min_fund_size:0});
    expect([percent(0),percent(null),price(0.0123),price(undefined)]).toEqual(['0.00%','—','0.0123','—']);
  });
  it('同类优先采用行业或跟踪指数', () => {
    expect(peerOf(stock)).toEqual({key:'industry',value:'Consumer electronics'});
    expect(peerOf({...stock,instrument_type:'ETF',underlying_index:'沪深300'})).toEqual({key:'underlying_index',value:'沪深300'});
    expect(peerOf({code:'C',name:'C',market:'US'})).toBeNull();
  });
  it('不把可疑的基金规模显示成零亿', () => {
    expect(sizeLabel({...stock,instrument_type:'ETF',fund_size:2.9})).toBe('待核');
    expect(sizeLabel({...stock,market_cap:110000000})).toBe('1.10亿');
  });
});


it('解释原币数值排序，仅在跨类型规模排序时提醒混排', () => {
  for (const key of ['close','-close','size','-size']) {
    expect(currencySortNote(key)).toContain('未换汇');
  }
  expect(currencySortNote('-size')).toContain('混排');
  expect(currencySortNote('size', 'ETF')).not.toContain('混排');
  expect(currencySortNote('change')).toBe('');
  expect(currencySortNote()).toBe('');
});
