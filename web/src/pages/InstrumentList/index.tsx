import MarketCapNote from './MarketCapNote';
import './styles.css';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Dropdown, Input, Pagination, Spin, message } from 'antd';
import {
  ArrowDownOutlined, ArrowUpOutlined, CheckOutlined, CloseOutlined, EllipsisOutlined,
  FilterOutlined, ReloadOutlined, SearchOutlined, StarFilled, StarOutlined,
} from '@ant-design/icons';
import { hasCompanyAtlas } from '@/api/atlas';
import { favoriteApi } from '@/api/favorite';
import { useInstrumentList, useInstrumentMarkets } from '@/hooks/useInstrumentList';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { analysisCodes } from '@/hooks/useAnalysisCodes';
import { InstrumentQuickSheet } from '@/components/BottomSheet';
import ExportButton from '@/components/ExportButton';
import Sparkline from '@/components/Sparkline';
import type { InstrumentInfo } from '@/types/instrument';
import Filters from './Filters';
import { exportInstrument, profileEvidence, sizeBasis } from './usProfile';
import { advanced, currencySortNote, isRowClick, labels, markets, parseLibrary, peerOf, percent, price, sizeLabel, sortLabels, types } from './library';

const from = { fromList: '/instruments' };
const title = (i: InstrumentInfo) => i.name_zh?.trim() || i.name || i.code;
const statuses: Record<string, string> = { active: '上市', suspended: '暂停', delisted: '退市' };
const headers = ['code','name','name_zh','market','instrument_type','status','quote_date','currency','close','change_pct','change_from','market_cap','us_security','us_profile_source','us_observed_at','us_quote_at','us_quote_price_usd','shares_outstanding','fund_size','category','sector','industry','board','listing_market','fund_manager','underlying_index'];

type Changes = Record<string, string | number | undefined>;

export default function InstrumentList() {
  const [url, replace] = useSearchParams();
  const navigate = useNavigate();
  const mobile = useIsMobile();
  const [quick, setQuick] = useState<InstrumentInfo | null>(null);
  const [draft, setDraft] = useState<URLSearchParams | null>(null);
  const params = parseLibrary(url);
  const { page = 1, page_size: limit = 50, sort, market, instrument_type: type, status } = params;
  const [input, setInput] = useState(url.get('q') || '');
  const [picking, setPicking] = useState(url.has('compare'));
  const chosen = analysisCodes(url.get('compare')).slice(0,10);
  const active = advanced.filter(k => url.has(k));
  const sortNote = currencySortNote(sort, type);
  const list = useInstrumentList(params);
  const options = useInstrumentMarkets();
  const items = list.data?.items ?? [];
  const total = list.data?.total;
  const codes = items.map(item => item.code);
  const client = useQueryClient();
  const saved = useQuery({
    queryKey: ['favorites', 'library', codes],
    queryFn: () => favoriteApi.selected(codes).then(r => r.data),
    enabled: !!codes.length,
    staleTime: 15_000,
  });
  const star = useMutation({
    mutationFn: ({code, adding}: {code: string; adding: boolean}) =>
      adding ? favoriteApi.add(code) : favoriteApi.remove(code),
    retry: false,
    onSuccess: async (_, {code, adding}) => {
      message.success({key:'library-star', content:adding ? '已加入自选' : '已移出自选', duration:1.5});
      await Promise.all([
        client.invalidateQueries({queryKey: ['favorites']}),
        client.invalidateQueries({queryKey: ['favorite-status', code]}),
      ]);
    },
    onError: () => {
      message.error('自选变更未确认，请核对后重试');
      void client.invalidateQueries({queryKey: ['favorites']});
    },
  });
  const resetTop = useRef(false);
  const root = useRef<HTMLElement>(null);
  const lastQuery = url.get('q') || '';
  const [previousQuery, setPreviousQuery] = useState(lastQuery);
  if (previousQuery !== lastQuery) { setPreviousQuery(lastQuery); setInput(lastQuery); }
  useEffect(() => {
    if (input.trim() === lastQuery) return;
    const timer = setTimeout(() => {
      const next = new URLSearchParams(url);
      if (input.trim()) next.set('q', input.trim());
      else next.delete('q');
      next.delete('page');
      resetTop.current = true;
      replace(next, { replace: true });
    }, 260);
    return () => clearTimeout(timer);
  }, [input, lastQuery, replace, url]);
  const returnKey = 'alloy:library:' + url.toString();
  const remember = (code: string) => {
    try { sessionStorage.setItem('alloy:library:last', JSON.stringify([returnKey,code])); } catch { /* optional */ }
  };
  useLayoutEffect(() => {
    if (!list.data) return;
    if (resetTop.current) {
      resetTop.current = false;
      const box = root.current?.closest('.app-layout__content-wrap');
      if (box) box.scrollTop = 0;
      window.scrollTo(0, 0);
      return;
    }
    try {
      const [key, code] = JSON.parse(sessionStorage.getItem('alloy:library:last') || '[]');
      if (key !== returnKey) return;
      sessionStorage.removeItem('alloy:library:last');
      const el = document.getElementById('lib-' + code);
      if (el) requestAnimationFrame(() => {
        el.scrollIntoView({block:'center', behavior:'instant'});
        el.querySelector<HTMLElement>('.lib-name')?.focus({preventScroll:true});
      });
    } catch { /* storage unavailable */ }
  }, [list.data, returnKey]);

  function change(values: Changes, keep = false, base = url) {
    const next = new URLSearchParams(base);
    if (!keep) {
      next.delete('page');
      resetTop.current = true;
      setDraft(null);
    }
    Object.entries(values).forEach(([k,v]) => {
      if (v === undefined || v === '') next.delete(k);
      else next.set(k, String(v));
    });
    replace(next, { replace: true });
  }
  function narrow(key: 'market' | 'type', value: string) {
    const next = new URLSearchParams(url);
    advanced.forEach(k => next.delete(k));
    if (key === 'market' && value && ((value === 'CRYPTO') !== (type === 'CRYPTO'))) next.delete('type');
    if (key === 'type' && value && ((value === 'CRYPTO') !== (market === 'CRYPTO'))) next.delete('market');
    change({ [key]: value }, false, next);
  }
  function clear() {
    setInput('');
    change({compare: chosen.join(','), limit: url.get('limit') || undefined}, false, new URLSearchParams());
  }
  function pick(code: string) {
    if (chosen.includes(code)) change({compare: chosen.filter(c => c !== code).join(',')}, true);
    else if (chosen.length < 10) change({compare: [...chosen, code].join(',')}, true);
    else message.info('收益对比最多选择 10 只');
  }
  function peers(item: InstrumentInfo) {
    const peer = peerOf(item);
    if (!peer) return;
    setInput('');
    change({ market: item.market, type: item.instrument_type, [peer.key]: peer.value,
      compare: chosen.join(','), status, sort }, false, new URLSearchParams());
  }
  function sortHead(key: string, label: string, cls: string) {
    const selected = sort?.replace(/^-/, '') === key;
    const desc = sort?.startsWith('-');
    const next = selected ? (desc ? key : '') : '-' + key;
    return <th scope="col" className={cls} aria-sort={!selected ? 'none' : desc ? 'descending' : 'ascending'}>
      <button type="button" onClick={() => change({sort:next})}>{label}
        {selected ? desc ? <ArrowDownOutlined /> : <ArrowUpOutlined /> : <span aria-hidden>↕</span>}
      </button>
    </th>;
  }
  function row(item: InstrumentInfo) {
    const {code, market: region = '', instrument_type: kind, change_pct: delta} = item;
    const detail = '/instruments/' + encodeURIComponent(code);
    const name = title(item);
    const favorite = saved.data?.includes(code);
    const checked = chosen.includes(code);
    const peer = peerOf(item);
    const classification = [item.industry || item.category, item.board || item.underlying_index || item.sector];
    const identity = <>
      <b>{name}</b>
      <small>{code}<span>{markets[region] || region}</span>
        {item.status && item.status !== 'active' && <em>{statuses[item.status] || item.status}</em>}
      </small>
    </>;
    const explanation = item.change_from ? '按 ' + item.change_from + ' 至 ' + item.quote_date + ' 两次未复权收盘价计算' : '日线涨跌幅';
    const summary = [item.name, item.name_zh, code, item.listing_market, item.exchange, item.fund_manager, ...classification].filter(Boolean).join(' · ');
    const date = item.quote_date;
    const asOf = date || '无日线';
    const atlas = hasCompanyAtlas(item);
    const actions = [
      {key: 'detail',label: '标的详情'},
      ...(atlas ? [{key: 'atlas', label: '公司百科'}] : []),
      {key: 'evidence',label: '研究与披露'},
      {key: 'peer',label: peer ? '同类 · ' + peer.value : '暂无同类分类',disabled:!peer},
      {key: 'compare',label: checked ? '移出对比' : '加入对比'},
      {key: 'track',label: '跟踪判断'},
    ];
    function act(key: string) {
      if (key === 'peer') return peers(item);
      if (key === 'compare') { setPicking(true); pick(code); return; }
      remember(code);
      if (key === 'track') navigate('/research-desk?symbol=' + encodeURIComponent(code));
      else navigate(detail + (key === 'evidence' || key === 'atlas' ? '?tab=' + key : ''), {state:from});
    }
    return <tr key={code} id={'lib-' + code} className={checked ? 'lib-picked' : undefined}
      onClick={event => {
        if (!isRowClick(event.currentTarget, event.target) || window.getSelection()?.toString()) return;
        if (picking) { pick(code); return; }
        if (mobile) { remember(code); setQuick(item); }
        else act('detail');
      }}>
      <td className="lib-flag">
        {picking
          ? <button type="button" aria-label={'选择对比 ' + name} aria-pressed={checked} onClick={() => pick(code)}>
              <i>{checked && <CheckOutlined />}</i></button>
          : <button type="button" aria-label={(favorite ? '移出自选 ' : '加入自选 ') + name}
              disabled={!saved.data || saved.isError || star.isPending} aria-pressed={!!favorite}
              onClick={() => star.mutate({code, adding:!favorite})}>
              {star.isPending && star.variables.code === code ? <Spin size="small" /> : favorite ? <StarFilled /> : <StarOutlined />}
            </button>}
      </td>
      <th scope="row" title={summary}>
        {mobile ? <button className="lib-name" onClick={() => {remember(code); setQuick(item);}}>{identity}</button>
          : <Link className="lib-name" onClick={() => remember(code)} state={from} to={detail}>{identity}</Link>}
      </th>
      <td className="lib-category" title={summary}>
        <span>{kind ? types[kind as keyof typeof types] || kind : '—'}{classification[0] ? ' · ' + classification[0] : ''}</span>
        <small>{classification[1] || item.fund_manager || item.exchange || '—'}</small>
      </td>
      <td className="lib-chart" title="最近最多 30 条日线收盘价">
        {item.trend && item.trend.length > 1 ? <Sparkline data={item.trend} width="100%" height={24} strokeWidth={1.6} /> : '—'}
      </td>
      <td className="lib-price">{price(item.close)}<small>{item.currency || '—'}</small></td>
      <td className="lib-delta" title={explanation}>
        <span className={delta == null || delta === 0 ? '' : delta > 0 ? 'lib-positive' : 'lib-negative'}>
          {percent(delta)}{item.change_from && <sup>*</sup>}
        </span>
        <small>{asOf}</small>
      </td>
      <td className="lib-size" title={profileEvidence(item) || (item.fund_size == null ? undefined : '原始数值 ' + item.fund_size + ' · 未换汇')}>
        {sizeLabel(item)}<small>{sizeBasis(item)}</small>
      </td>
      <td className="lib-date">{date || '—'}</td>
      <td className="lib-actions">
        {atlas && <Link className="lib-atlas" state={from} onClick={() => remember(code)}
          to={detail+'?tab=atlas'} aria-label={name+' 公司百科'}>百科</Link>}
        <Link state={from} onClick={() => remember(code)} to={detail+'?tab=evidence'} aria-label={name+' 研究与披露'}>研究</Link>
        <Dropdown menu={{items:actions,onClick:({key})=>act(key)}} trigger={['click']} placement="bottomRight">
          <button type="button" aria-label={name+' 更多操作'}><EllipsisOutlined /></button>
        </Dropdown>
      </td>
    </tr>;
  }

  const range = items.length ? ((page - 1) * limit + 1) + '–' + ((page - 1) * limit + items.length) : '0';
  const available = Array.from(new Set([...(options.data || []), ...(market ? [market] : [])]));
  const filtered = !!(lastQuery || market || type || status || active.length);
  const busy = list.isFetching || lastQuery !== input.trim();
  return <section ref={root} className="library" aria-labelledby="lib-title">
    <header className="lib-head">
      <h1 id="lib-title">标的库</h1>
      <span aria-live="polite">{total == null ? '—' : total.toLocaleString('en-US')} 只</span>
      <nav aria-label="市场筛选">
        {['', ...available].map(m =>
          <button type="button" key={m} aria-pressed={(market || '') === m} onClick={() => narrow('market', m)}>
            {markets[m] || m || '全部市场'}
          </button>)}
        {options.isError && <button type="button" onClick={() => options.refetch()}>重试市场</button>}
      </nav>
      <div className="lib-tools">
        <button type="button" aria-label="刷新标的列表" onClick={() => list.refetch()} disabled={busy}>
          <ReloadOutlined spin={list.isFetching} />
        </button>
        <span>当前页</span>
        <ExportButton rows={items.map(exportInstrument)} headers={headers} filename={'标的库-第'+page+'页'}
          successPrefix="已导出当前页" type="text" />
      </div>
    </header>
    <div className="lib-controls">
      <Input aria-label="搜索标的" prefix={<SearchOutlined />} placeholder="代码、中文名或英文名" allowClear
        value={input} onChange={e => setInput(e.target.value)} />
      <select aria-label="标的类型" value={type || ''} onChange={e => narrow('type', e.target.value)}>
        <option value="">全部类型</option>
        {Object.entries(types).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
      </select>
      <select aria-label="交易状态" value={status || ''} onChange={e => change({status:e.target.value})}>
        <option value="">全部状态</option>
        {Object.entries(statuses).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
      </select>
      <button className="lib-filter" type="button" aria-expanded={!!draft}
        onClick={() => setDraft(draft ? null : new URLSearchParams(url))}>
        <FilterOutlined />筛选{active.length || ''}
      </button>
      <select aria-label="全结果排序" aria-describedby={sortNote ? 'lib-currency-note' : undefined} value={sort || ''} onChange={e => change({sort:e.target.value})}>
        <option value="">默认排序</option>
        {Object.entries(sortLabels).flatMap(([k,v]) => [
          <option key={'-'+k} value={'-'+k}>{v} ↓</option>,<option key={k} value={k}>{v} ↑</option>,
        ])}
      </select>
      <button type="button" aria-pressed={picking} className="lib-pick" onClick={() => {
        setPicking(!picking); if (picking) change({compare:undefined},true);
      }}>{picking ? '退出对比' : '选股对比'}</button>
    </div>
    {sortNote && <div className="lib-currency-note" id="lib-currency-note" role="status">{sortNote}</div>}
    {draft && <Filters draft={draft} update={setDraft} apply={() => {
      const next = new URLSearchParams(url);
      advanced.forEach(k => { const v = draft.get(k); if (v) next.set(k,v); else next.delete(k); });
      change({},false,next);
    }} />}
    {!!active.length && <div className="lib-applied">
      {active.map(k => <button type="button" key={k} onClick={() => change({[k]:undefined})}>
        {labels[k]} · {k === 'is_qdii' ? url.get(k) === 'true' ? '是' : '否' : url.get(k)} <CloseOutlined />
      </button>)}
      <button type="button" onClick={clear}>清空全部条件</button>
    </div>}
    {picking && <div className="lib-selection">
      <strong>已选 {chosen.length} / 10</strong>
      {chosen.map(c => <button type="button" key={c} onClick={() => pick(c)}>{c} <CloseOutlined /></button>)}
      {chosen.length >= 2
        ? <Link to={'/comparison?' + new URLSearchParams({codes:chosen.join(',')})}>收益对比 →</Link>
        : <span>跨页选择至少 2 只</span>}
    </div>}
    {saved.isError && <div className="lib-notice" role="alert">自选状态暂不可用 <Button type="link" onClick={() => saved.refetch()}>重试自选</Button></div>}
    {list.isError && <div className="lib-notice" role="alert">
      {items.length ? '更新失败，保留上次结果' : '未能载入标的库，请检查连接或稍后再试'}
      <Button type="link" onClick={() => list.refetch()}>重新加载</Button>
    </div>}
    {list.isSuccess && <MarketCapNote items={items} params={params}/>}
    <div className="lib-meta">
      <span aria-live="polite">{busy ? '查询中…' : items.length ? '第 ' + range + ' 条' : '—'}
        {filtered && !active.length && <button type="button" onClick={clear}>重置</button>}
      </span>
      <span>日线收盘 · 原币计价{items.some(i => i.change_from) && ' · * 相邻收盘价变动'}</span>
    </div>
    <div className="lib-results" aria-busy={busy}>
      <table aria-label="标的查询结果">
        <thead><tr>
          <th scope="col" className="lib-flag">{picking ? '选择' : '自选'}</th>
          {sortHead('code', '名称 / 代码', 'lib-id')}
          <th scope="col" className="lib-category">类型与分类</th>
          <th scope="col" className="lib-chart">近 30 日</th>
          {sortHead('close','收盘价','lib-price')}
          {sortHead('change','涨跌幅','lib-delta')}
          {sortHead('size','规模 / 市值','lib-size')}
          {sortHead('date','交易日','lib-date')}
          <th scope="col" className="lib-actions">操作</th>
        </tr></thead>
        <tbody>{items.map(row)}</tbody>
      </table>
      {list.isLoading && <div className="lib-state"><Spin />正在读取标的与日线</div>}
      {!items.length && list.isSuccess && <div className="lib-state">
        <strong>{page > 1 ? '这一页已没有结果' : '没有匹配的标的'}</strong>
        <span>试试完整代码，或减少筛选条件。</span>
        {page > 1 && <Button onClick={() => change({page:1})}>回到第一页</Button>}
        <Button onClick={clear}>重置筛选</Button>
      </div>}
      {!!items.length && <div className="lib-pager">
        <span>共 {total?.toLocaleString('en-US')} 只</span>
        <Pagination current={page} pageSize={limit} total={total} showSizeChanger={false} showLessItems
          simple={mobile} onChange={p => change({page:p})} size="small" />
        <select aria-label="每页条数" value={limit} onChange={e => change({limit:e.target.value})}>
          {[25,50,100].map(n => <option key={n} value={n}>{n} 条 / 页</option>)}
        </select>
      </div>}
    </div>
    {!!items.length && <footer className="lib-foot">
      交易日依各市场数据而异。规模与市值未换汇，缺值显示 —。
      {items.some(i => i.us_profile) && ' 美股市值附采集月日（美东），来源为 Yahoo Finance 快照，可能与收盘价不同步。'}
      {items.some(i => i.change_from) && ' * 来源未给出日涨跌幅，按相邻两条未复权收盘价计算，可能跨停牌或除权。'}
      {items.some(i => sizeLabel(i) === '待核') && ' 部分基金规模原值过小，单位待核。'}
    </footer>}
    <InstrumentQuickSheet open={mobile && !!quick} onClose={() => setQuick(null)}
      code={quick?.code || null} name={quick?.name} nameZh={quick?.name_zh}
      price={quick?.close} changePct={quick?.change_pct} formatPrice={price}
      fromList="/instruments" withFundamentals={false}
      metrics={quick ? [
        {label:'交易日',value:quick.quote_date || '—'},
        {label:'分类',value:quick.industry || quick.category || '—'},
        {label:quick.instrument_type === 'STOCK' ? '市值' : '规模',
          value:sizeLabel(quick) + ' ' + (quick.us_profile ? sizeBasis(quick) : quick.currency || '')},
        {label:'市场',value:markets[quick.market] || quick.market},
      ] : []} />
  </section>;
}
