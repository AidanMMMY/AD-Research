import QueryFailure from '@/components/QueryFailure';
import { useMemo, useState } from 'react';
import { useAuthStore } from '@/stores/auth';
import { useInstrumentLink } from '@/hooks/useInstrumentLink';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Table,
  message,
  List,
  Popover,
  Button,
  Popconfirm,
  Tooltip,
  Space,
} from 'antd';
import {
  StarFilled,
  MoreOutlined,
  DeleteOutlined,
  ReloadOutlined,
  PlusOutlined,
  BulbOutlined,
} from '@ant-design/icons';
import { useQueryClient } from '@tanstack/react-query';
import { useFavorites } from '@/hooks/useFavorites';
import { useMarketStream, type MarketTick } from '@/hooks/useMarketStream';
import { favoriteApi } from '@/api/favorite';
import './styles.css';
import '../market-lens.css';
import QuoteMove from '@/components/QuoteMove';
import type { FavoriteItem } from '@/types/favorite';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import SectionHeading from '@/components/SectionHeading';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import ThemeTag from '@/components/ThemeTag';
import ReturnTagPct from '@/components/ReturnTagPct';
import { clickableRow } from '@/utils/a11y';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { formatDateTime, formatDateTimeCompact } from '@/utils/datetime';
import { NULL_PLACEHOLDER } from '@/utils/format';
import { getReturnColor } from '@/utils/color';

/**
 * 我的自选股页面
 *
 * 功能：
 *   1. 列表展示当前用户已收藏的标的（代码 / 名称 / 分类 / 市场 / 实时价 / 涨跌幅 / 添加时间 / 移除）
 *   2. 按市场、分类和涨跌筛选
 *   3. 实时价通过 useMarketStream 复用 SSE 连接
 *   4. 支持单条移除 + 批量移除
 *   5. 空状态引导：提示用户在标的详情页 / 列表页点星标即可加入自选
 *
 * 数据模型来自后端 ``app/models/favorite.py::UserFavorite``，
 * 业务逻辑 ``app/services/favorite_service.py``，
 * API 端点 ``/api/v1/favorites`` （需鉴权）。
 */
export default function Favorites() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const isMobile = useIsMobile();
  const location = useLocation();
  const defaults = {search:'', category:'', market:'', direction:'全部', sort:'最近加入', page:1};
  const userId = useAuthStore(s => s.user?.id);
  const filters: typeof defaults = {...defaults, ...(location.state?.watchUser === userId ? location.state?.watch : {})};
  const {search, category, market, direction, sort, page} = filters;
  const [picking, setPicking] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [bulkRemoving, setBulkRemoving] = useState(false);

  // 拉全量自选股（按加入时间倒序），上限 200 条
  const { favorites, count, isLoading, isError, refetch } = useFavorites(200);

  const detail = useInstrumentLink(!isLoading && !isError);

  // 实时价：复用全应用唯一的 SSE 连接
  const codes = useMemo(
    () => favorites.map((f: any) => f.etf_code).filter(Boolean),
    [favorites]
  );
  const { latest: liveLatest, isConnected, reconnect } = useMarketStream(codes);

  // SSE 返回的 code 会被后端归一化（如 510300.SH），而收藏记录里存的是
  // 用户原始 code（如 510300）。这里把两种 key 都映射到 base code，保证
  // 任意一种格式都能命中实时 tick。
  const liveTickByBaseCode = useMemo(() => {
    const map: Record<string, MarketTick> = {};
    for (const [key, tick] of Object.entries(liveLatest)) {
      if (!tick) continue;
      map[key] = tick;
      const base = key.replace(/\.(SH|SZ|BJ|SS)$/i, '');
      if (base !== key) {
        map[base] = tick;
      }
    }
    return map;
  }, [liveLatest]);

  const getLiveTick = (code: string): MarketTick | undefined =>
    liveTickByBaseCode[code] ?? liveTickByBaseCode[code.replace(/\.(SH|SZ|BJ|SS)$/i, '')];

  /**
   * 移除单条：调 DELETE /api/v1/favorites/{code}，然后让 React Query
   * 失效列表缓存，实现「删除即更新」。这里走 favoriteApi.remove() 而不是
   * hook 里的 toggle，避免 toggle 二次请求 status。
   */
  const handleRemove = async (code: string) => {
    setRemoving(code);
    try {
      await favoriteApi.remove(code).then((r) => r.data);
      queryClient.invalidateQueries({ queryKey: ['favorites'] });
      queryClient.invalidateQueries({ queryKey: ['favorite-status', code] });
    } catch {
      message.error('移除失败，请稍后重试');
    } finally {
      setRemoving(null);
    }
  };

  /**
   * 批量移除：用 Promise.all 并发删，逐条失效缓存。
   */
  const handleBulkRemove = async () => {
    if (selectedRowKeys.length === 0) return;
    setBulkRemoving(true);
    try {
      const results = await Promise.allSettled(selectedRowKeys.map(key => favoriteApi.remove(String(key))));
      const failed = selectedRowKeys.filter((_, i) => results[i].status === 'rejected');
      setSelectedRowKeys(failed);
      const summary = `已移除 ${results.length - failed.length} 项`;
      if (failed.length) message.warning(`${summary}，${failed.length} 项失败，已保留勾选`);
      else message.success(summary);
      queryClient.invalidateQueries({ queryKey: ['favorites'] });
      queryClient.invalidateQueries({ queryKey: ['favorite-status'] });
    } finally {
      setBulkRemoving(false);
    }
  };

  const move = (code: string) => getLiveTick(code)?.change_pct;
  const group = (code: string) => {
    const value = move(code);
    return value == null ? '待更新' : value > 0 ? '上涨' : value < 0 ? '下跌' : '平盘';
  };
  const scope = favorites.filter(f => (!market || f.market === market)
    && (!category || (f.category || '未分类') === category)
    && [f.etf_code, f.etf_name].some(field => field?.toLowerCase().includes(search.trim().toLowerCase())));
  const visible = scope.filter(f => direction === '全部' || group(f.etf_code) === direction);
  if (sort !== '最近加入') visible.sort((a,b) => {
    const x = move(a.etf_code), y = move(b.etf_code);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    return sort === '涨幅优先' ? y - x : sort === '跌幅优先' ? x - y : Math.abs(y) - Math.abs(x);
  });
  const counts = ['全部','上涨','平盘','下跌','待更新'].map(label => ({ label,
    value: label === '全部' ? scope.length : scope.filter(f => group(f.etf_code) === label).length,
  }));
  const leaders = visible.filter(f => move(f.etf_code) != null)
    .sort((a,b) => Math.abs(move(b.etf_code)!) - Math.abs(move(a.etf_code)!)).slice(0,4);
  function updateWatch(changes: Partial<typeof defaults>) {
    navigate({search:location.search}, {replace:true, state:{...location.state, watchUser:userId, watch:{...filters,...changes}}});
  }
  function narrow(changes: Partial<typeof defaults>) {
    setSelectedRowKeys([]);
    updateWatch({page:1, direction:'全部', ...changes});
  }
  const compare = selectedRowKeys.map(String);
  const compareLink = compare.length > 0 && compare.length <= 10
    ? <Link to={'/comparison?' + new URLSearchParams({codes:compare.join(',')})}>收益对比 ({compare.length})</Link>
    : compare.length > 10 ? <span>对比限 10 只</span> : null;

  /** 表格列定义（每行一个自选股） */
  const columns = [
    {
      title: '标的',
      key: 'code',
      width: 220,
      render: (_: unknown, record: any) => (
        <InstrumentCodeTag
          code={record.etf_code}
          name={record.etf_name}
        />
      ),
    },
    {
      title: '分类',
      dataIndex: 'category',
      width: 120,
      render: (v?: string) => (v ? <ThemeTag>{v}</ThemeTag> : <span className="ad-text-muted">{NULL_PLACEHOLDER}</span>),
    },
    {
      title: '市场',
      dataIndex: 'market',
      width: 90,
      render: (v?: string) => (
        <span className="tabular-nums font-mono ad-text-muted">{v || NULL_PLACEHOLDER}</span>
      ),
    },
    {
      title: '最近收盘价',
      key: 'price',
      width: 110,
      align: 'right' as const,
      render: (_: unknown, record: any) => {
        const tick = getLiveTick(record.etf_code);
        if (!tick) {
          return <span className="tabular-nums ad-text-muted">{NULL_PLACEHOLDER}</span>;
        }
        return (
          <span
            className="tabular-nums live-price-cell__price"
            style={{ color: getReturnColor(tick.change_pct) }}
          >
            {tick.price.toFixed(2)}
                  <small className="ad-text-muted"> {tick.ts ? formatDateTime(tick.ts, 'MM/DD') : '日期未知'}</small>
          </span>
        );
      },
    },
    {
      title: '涨跌幅',
      key: 'change',
      width: 100,
      align: 'right' as const,
      render: (_: unknown, record: any) => {
        const tick = getLiveTick(record.etf_code);
        if (!tick || tick.change_pct == null) {
          return <span className="ad-text-muted">{NULL_PLACEHOLDER}</span>;
        }
        return <ReturnTagPct value={tick.change_pct} />;
      },
    },
    {
      title: '添加时间',
      key: 'added',
      width: 170,
      render: (_: unknown, record: any) =>
        record.created_at ? (
          <Tooltip title={formatDateTime(record.created_at, 'YYYY-MM-DD HH:mm:ss')}>
            <span className="tabular-nums ad-text-muted">
              {formatDateTimeCompact(record.created_at)}
            </span>
          </Tooltip>
        ) : (
          <span className="ad-text-muted">{NULL_PLACEHOLDER}</span>
        ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 150,
      fixed: 'right' as const,
      render: (_: unknown, record: any) => (
        <Space size="small">
          <Link to={'/research-desk?symbol=' + encodeURIComponent(record.etf_code)}>跟踪</Link>
          <Tooltip title="查看详情">
            <Button
              size="small"
              type="link"
              onClick={() => detail.openInstrument(record.etf_code)}
            >
              详情
            </Button>
          </Tooltip>
          <Popconfirm
            title="确认移除自选？"
            description={`将从自选股中移除 ${record.etf_name || record.etf_code}`}
            okText="移除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => handleRemove(record.etf_code)}
          >
            <Button
              size="small"
              type="link"
              danger
              loading={removing === record.etf_code}
              icon={<DeleteOutlined />}
            >
              移除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const renderMobileRow = (record: FavoriteItem) => {
    const tick = getLiveTick(record.etf_code);
    const code = encodeURIComponent(record.etf_code);
    const name = record.etf_name || record.etf_code;
    return (
      <div className="quote-watch" key={record.etf_code}>
        <Link className="quote-line" to={detail.href(record.etf_code)} state={detail.state}
          data-row-key={record.etf_code} onClick={() => detail.remember(record.etf_code)}>
          <span className="quote-name">{name}<small>{[record.etf_code, record.market].filter(Boolean).join(' · ')}</small></span>
          <span>{tick ? tick.price.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 }) : '—'}
            <small>{tick?.ts ? formatDateTime(tick.ts, 'MM/DD') : tick ? '日期未知' : '待更新'}</small>
          </span>
          <QuoteMove value={tick?.change_pct} />
        </Link>
        {picking ? <Button type="text" aria-pressed={compare.includes(record.etf_code)} aria-label={'选择对比 ' + name}
          disabled={!compare.includes(record.etf_code) && compare.length >= 10}
          onClick={() => setSelectedRowKeys(compare.includes(record.etf_code)
            ? compare.filter(c => c !== record.etf_code) : [...compare,record.etf_code])}>
          {compare.includes(record.etf_code) ? '✓' : '＋'}
        </Button> : <Popover trigger="click" placement="bottomRight" title={name} content={<Space direction="vertical">
          <span>{record.category || '未分类'}{record.created_at && ' · 加入于 ' + formatDateTimeCompact(record.created_at)}</span>
          <Link className="quote-track" to={'/research-desk?symbol=' + code}>建立跟踪 ↗</Link>
          <Popconfirm title={'确认移除 ' + name + '？'} okText="移除" cancelText="取消"
            okButtonProps={{ danger: true }} onConfirm={() => handleRemove(record.etf_code)}>
            <Button danger loading={removing === record.etf_code}>移除自选</Button>
          </Popconfirm>
        </Space>}>
          <Button type="text" aria-label={name + ' 更多操作'} icon={<MoreOutlined />} />
        </Popover>}
      </div>
    );
  };

  if (isError) return <PageShell><QueryFailure subject="自选股" retry={refetch} /></PageShell>;

  if (isLoading) {
    return (
      <PageShell maxWidth="wide">
        <PageHeader
          eyebrow="研究工具"
          title="我的自选"
          description="跟踪关注标的的行情、收益和新闻。要记录判断与反例，请用「研究跟踪」。"
        />
        <Panel variant="default" padding="lg">
          <LoadingBlock size="lg" label="正在加载自选股…" />
        </Panel>
      </PageShell>
    );
  }

  // ─────────────────────────────────────────────────────────────
  // 空状态：引导用户如何添加
  // ─────────────────────────────────────────────────────────────
  if (count === 0) {
    return (
      <PageShell maxWidth="wide">
        <PageHeader
          eyebrow="研究工具"
          title="我的自选"
          description="跟踪关注标的的行情、收益和新闻。要记录判断与反例，请用「研究跟踪」。"
        />
        <Panel variant="default" padding="lg">
          <EmptyState
            icon={<StarFilled className="ad-icon-accent fav-empty-icon" />}
            title="还没有自选标的"
            description="在标的库或详情页加入自选后，可在这里查看行情、比较收益或打开自选资讯。"
            action={
              <Space size="middle" wrap>
                <Button
                  type="primary"
                  icon={<PlusOutlined />}
                  onClick={() => navigate('/instruments')}
                >
                  去标的列表添加
                </Button>
                <Button
                  icon={<BulbOutlined />}
                  onClick={() => navigate('/screen')}
                >
                  用筛选器发现
                </Button>
                <Button onClick={() => navigate('/scores')}>
                  查看评分榜单
                </Button>
              </Space>
            }
          />
        </Panel>
      </PageShell>
    );
  }

  // ─────────────────────────────────────────────────────────────
  // 正常列表
  // ─────────────────────────────────────────────────────────────
  return (
    <PageShell maxWidth="wide" className="quote-page">
      <PageHeader
        eyebrow="WATCHLIST  /  个人观察"
        title="我的自选"
        description={`共 ${count} 只 · ${isConnected ? '行情已连接' : '日线快照'} · 价格以各标的最近交易日为准`}
        extra={
          <Space>
            {!isMobile && selectedRowKeys.length > 0 && (
              <Popconfirm
                title={`确认移除选中的 ${selectedRowKeys.length} 只标的？`}
                okText="批量移除"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                onConfirm={handleBulkRemove}
              >
                <Button
                  danger
                  icon={<DeleteOutlined />}
                  loading={bulkRemoving}
                >
                  批量移除 ({selectedRowKeys.length})
                </Button>
              </Popconfirm>
            )}
            <Button
              icon={<ReloadOutlined />}
              onClick={() => { void refetch(); reconnect?.(); }}
            >
              刷新
            </Button>
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => navigate('/instruments')}
            >
              {isMobile ? '添加' : '添加更多'}
            </Button>
          </Space>
        }
      />

      <section className="lens" aria-label="自选股行情分布">
        <div className="lens-intro">{isMobile ? <span>{isConnected ? '行情已连接' : '日线快照'} · 共 {count} 只</span> : <div><small>WATCHLIST / 当前范围</small>
          <h2>自选动态 <strong>{scope.length}</strong></h2>
          <p>按最近日涨跌幅统计，待更新的标的不计入平盘。</p></div>}
          <Space wrap>
            <Link className="lens-jump" to="/news?watchlist=1">全部自选资讯 ↗</Link>
            <Link className="lens-jump" to="/research-desk">研究跟踪 ↗</Link>
          </Space>
        </div>
        <div className="lens-bar">{counts.slice(1).map(({ label,value }) => <i key={label} style={{flex: value}} />)}</div>
        <div className="lens-switch lens-counts">{counts.map(({label,value}) =>
          <button key={label} aria-pressed={direction === label} onClick={() => narrow({direction:label})}>{label} {value}</button>)}</div>
        {!isMobile && !!leaders.length && <><p>当前筛选 · 按变动幅度</p><div className="lens-heat lens-leaders">{leaders.map(f => {
          const tick = getLiveTick(f.etf_code)!;
          const change = tick.change_pct!;
          return <Link key={f.etf_code} to={detail.href(f.etf_code)} state={detail.state} onClick={() => detail.remember(f.etf_code)}
            className={change > 0 ? 'advance' : change < 0 ? 'decline' : ''}>
            <b>{f.etf_name || f.etf_code}</b><strong>{change > 0 ? '+' : ''}{change.toFixed(2)}%</strong>
            <small>{f.etf_code} · {tick.ts ? formatDateTime(tick.ts, 'MM/DD') : '日期未知'}</small></Link>;
        })}</div></>}
      </section>
      <div className="lens-filter quote-search">
        <input aria-label="搜索自选股" type="search" placeholder="名称或代码" value={search} onChange={e => narrow({search:e.target.value})} />
        <select aria-label="市场筛选" value={market} onChange={e => narrow({market:e.target.value})}>
          <option value="">全部市场</option>
          {[...new Set(favorites.map(f => f.market).filter(Boolean))].map(m => <option key={m}>{m}</option>)}
        </select>
        <select aria-label="分类筛选" value={category} onChange={e => narrow({category:e.target.value})}>
          <option value="">全部分类</option>
          {[...new Set(favorites.map(f => f.category || '未分类'))].map(c => <option key={c}>{c}</option>)}
        </select>
        <select aria-label="排序方式" value={sort} onChange={e => updateWatch({page:1,sort:e.target.value})}>
          {['最近加入','涨幅优先','跌幅优先','变动幅度'].map(s => <option key={s}>{s}</option>)}
        </select>
        <button onClick={() => narrow(defaults)}>重置</button>
      </div>
      <SectionHeading title={'自选行情 · ' + visible.length} action={<Space size="middle">
        {compareLink}
        {isMobile && <Button type="text" onClick={() => {setPicking(!picking); setSelectedRowKeys([]);}}>
          {picking ? '取消' : '选股对比'}
        </Button>}
        {!picking && <Link to="/pools">标的池 ↗</Link>}
      </Space>} />
      {isMobile ? (
        <div className="quote-list">
          <div className="quote-watch">
            <div className="quote-line quote-legend"><span>名称 / 代码</span><span>最新价</span><span>日涨跌</span></div>
          </div>

          <List
            rowKey="etf_code"
            locale={{ emptyText: '当前筛选没有匹配的自选股' }}
            dataSource={visible}
            renderItem={renderMobileRow}
            pagination={{
              pageSize: 20, current:page, onChange:p => updateWatch({page:p}),
              hideOnSinglePage: true,
              showSizeChanger: false,
              className: 'mobile-list-pagination',
            }}
          />
        </div>
      ) : (
        <Panel variant="default" padding="none">
          <Table
            dataSource={visible}
            columns={columns}
            rowKey="etf_code"
            size="middle"
            pagination={{ pageSize: 20, current:page, onChange:p => updateWatch({page:p}), showSizeChanger: false }}
            scroll={{ x: 720 }}
            rowSelection={{
              selectedRowKeys,
              onChange: (keys) => setSelectedRowKeys(keys),
              preserveSelectedRowKeys: true,
            }}
            onRow={(record: any) => ({
              ...clickableRow((e) => {
                // 选中复选框 / 操作列时不要跳转
                const target = e.target as HTMLElement;
                if (
                  target.closest('.ant-checkbox-wrapper') ||
                  target.closest('button') ||
                  target.closest('a')
                ) {
                  return;
                }
                detail.openInstrument(record.etf_code);
              }),
              style: { cursor: 'pointer' },
            })}
          />
        </Panel>
      )}

    </PageShell>
  );
}
