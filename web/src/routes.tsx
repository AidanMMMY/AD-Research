import { lazy, Suspense } from 'react';
import { Navigate, useParams, useSearchParams } from 'react-router-dom';

const Login = lazy(() => import('./pages/Login'));
// 自助注册（2026-10-25）：公开区路由，挂在登录页同级，不进 RequireAuth
const Register = lazy(() => import('./pages/Register'));
const RegisterVerify = lazy(() => import('./pages/RegisterVerify'));
// 找回密码（2026-10-25）：同款公开区路由；/reset-password 支持邮件链接
// 回跳（?token=…&email=… / ?error=expired|invalid）与验证码两种模式
const ForgotPassword = lazy(() => import('./pages/ForgotPassword'));
const ResetPassword = lazy(() => import('./pages/ResetPassword'));
const PasswordChanged = lazy(() => import('./pages/PasswordChanged'));
const ChangePassword = lazy(() => import('./pages/ChangePassword'));
const Dashboard = lazy(() => import('./pages/Dashboard'));
const DiscoveryEditions = lazy(() => import('./pages/DiscoveryEditions'));
const InstrumentList = lazy(() => import('./pages/InstrumentList'));
const InstrumentDetail = lazy(() => import('./pages/InstrumentDetail'));
// 2026-07-23: /stocks 永久重定向到 /instruments；保留文件但路由不再挂载。
const Screen = lazy(() => import('./pages/Screen'));
const PoolList = lazy(() => import('./pages/PoolList'));
const PoolDetail = lazy(() => import('./pages/PoolDetail'));
const ScoreRanking = lazy(() => import('./pages/ScoreRanking'));
const ReportBrowser = lazy(() => import('./pages/ReportBrowser'));
const CorrelationAnalysis = lazy(() => import('./pages/CorrelationAnalysis'));
const AgentForum = lazy(() => import('./pages/AgentForum'));
const ResearchDesk = lazy(() => import('./pages/ResearchDesk'));
const FilingChanges = lazy(() => import('./pages/FilingChanges'));
const Scenarios = lazy(() => import('./pages/Scenarios'));
const HoldingsOverlap = lazy(() => import('./pages/HoldingsOverlap'));
const ReturnComparison = lazy(() => import('./pages/ReturnComparison'));
const SectorRotation = lazy(() => import('./pages/SectorRotation'));
const Macro = lazy(() => import('./pages/Macro'));
const MarketScanner = lazy(() => import('./pages/MarketScanner'));
const NotificationConfig = lazy(() => import('./pages/NotificationConfig'));
const StrategyList = lazy(() => import('./pages/StrategyList'));
const StrategyLibrary = lazy(() => import('./pages/StrategyLibrary'));
const BacktestList = lazy(() => import('./pages/BacktestList'));
const BacktestDetail = lazy(() => import('./pages/BacktestDetail'));
const SignalDashboard = lazy(() => import('./pages/SignalDashboard'));
const AdminDataUsage = lazy(() => import('./pages/AdminDataUsage'));
const UserActivity = lazy(() => import('./pages/UserActivity'));
const AdminUsers = lazy(() => import('./pages/AdminUsers'));
const AdminDeployments = lazy(() => import('./pages/AdminDeployments'));
const ResearchNotes = lazy(() => import('./pages/ResearchNotes'));
const AIChat = lazy(() => import('./pages/AIChat'));
const CryptoList = lazy(() => import('./pages/CryptoList'));
const ETLStatus = lazy(() => import('./pages/ETLStatus'));
const ETLOpsDashboard = lazy(() => import('./pages/ETLOpsDashboard'));
const NotificationLogs = lazy(() => import('./pages/NotificationLogs'));
const PaperTrading = lazy(() => import('./pages/PaperTrading'));
const TradingPanel = lazy(() => import('./pages/TradingPanel'));
const Portfolio = lazy(() => import('./pages/Portfolio'));
const DeepReading = lazy(() => import('./pages/News/DeepReading'));
const Intelligence = lazy(() => import('./pages/News/Intelligence'));
const NewsFeed = lazy(() => import('./pages/News'));
const NewsDetail = lazy(() => import('./pages/News/detail'));
const NewsHealth = lazy(() => import('./pages/NewsHealth'));
const Digest = lazy(() => import('./pages/Digest'));
const SentimentOverview = lazy(() => import('./pages/Sentiment'));
const ListingPreview = lazy(() => import('./pages/ListingPreview'));
const SECFilings = lazy(() => import('./pages/SECFilings'));
const Microstructure = lazy(() => import('./pages/Microstructure'));
const SearchTrends = lazy(() => import('./pages/SearchTrends'));
const ResearchReports = lazy(() => import('./pages/ResearchReports'));
const Futures = lazy(() => import('./pages/Futures'));
const CninfoReports = lazy(() => import('./pages/CninfoReports'));
const GlobalMarkets = lazy(() => import('./pages/GlobalMarkets'));
const GlobalIndexDetail = lazy(() => import('./pages/GlobalIndexDetail'));
const Learning = lazy(() => import('./pages/Learning'));
const Favorites = lazy(() => import('./pages/Favorites'));
const EtfHoldingsHistory = lazy(() => import('./pages/EtfHoldingsHistory'));
const FundFlow = lazy(() => import('./pages/FundFlow'));
const NotFound = lazy(() => import('./pages/NotFound'));

export type SidebarGroupKey =
  | 'home'
  | 'market'
  | 'screen'
  | 'research'
  | 'macro'
  | 'quant'
  | 'trade'
  | 'learn'
  | 'ops'
  | 'admin';

export interface RouteConfig {
  path: string;
  element: React.ReactNode;
  auth?: boolean;
  /** Admin-only route: wrapped in AdminRouteGuard and hidden from non-admin menus */
  admin?: boolean;
  menu?: {
    name: string;
    icon?: string;
    /** Optional label override (defaults to menu.name) */
    label?: string;
    /** Logical sidebar group used to render 1-level + 2-level collapsible UI */
    group?: SidebarGroupKey;
  };
}

const wrap = (Component: React.ComponentType) => (
  <Suspense fallback={<div className="route-suspense">加载中...</div>}>
    <Component />
  </Suspense>
);

const LegacyEtfRedirect = () => {
  const { code } = useParams<{ code: string }>();
  return <Navigate to={`/instruments/${code}`} replace />;
};

// 2026-08-02 IA 调整（审计 P1-5）：单标情绪看板并入 /sentiment 页内 Tab，
// 旧深链 301 到 /sentiment?tab=instrument，保留 code 参数预填
const InstrumentSentimentRedirect = () => {
  const [searchParams] = useSearchParams();
  const code = searchParams.get('code');
  const target = code
    ? `/sentiment?tab=instrument&code=${encodeURIComponent(code)}`
    : '/sentiment?tab=instrument';
  return <Navigate to={target} replace />;
};

// 2026-08-02 IA 合并（审计 P0-3）：加密详情页并入统一标的详情页 /instruments/:code
//（交易信号 tab 已移植为 CRYPTO TypeAwareModule），旧路由 301 重定向
const LegacyCryptoRedirect = () => {
  const { code } = useParams<{ code: string }>();
  return <Navigate to={`/instruments/${code}`} replace />;
};

export const routes: RouteConfig[] = [
  { path: '/login', element: wrap(Login), auth: false },
  // 自助注册两步（2026-10-25）：auth:false ⇒ App.tsx 将其渲染为独立公开路由
  //（AppLayout/RequireAuth 之外），与 /login 同级；verify 页支持魔法链接回跳
  // ?verified=1&email= / ?verified=0&reason=
  { path: '/register', element: wrap(Register), auth: false },
  { path: '/register/verify', element: wrap(RegisterVerify), auth: false },
  // 找回密码两步（2026-10-25）：公开区，与注册路由同级
  { path: '/forgot-password', element: wrap(ForgotPassword), auth: false },
  { path: '/reset-password', element: wrap(ResetPassword), auth: false },
  // 强制改密页（2026-10-24）：must_change_password=true 时 RequireAuth 会
  // 把所有路由弹回这里；无菜单，不出现在侧边栏
  { path: '/change-password/success', element: wrap(PasswordChanged), auth: false },
  { path: '/change-password', element: wrap(ChangePassword), auth: true },
  // === 首页 ===
  { path: '/dashboard', element: wrap(Dashboard), auth: true, menu: { name: '首页看板', icon: 'HomeOutlined', group: 'home' } },
  { path: '/global', element: wrap(GlobalMarkets), auth: true, menu: { name: '全球速览', label: '全球速览', icon: 'CompassOutlined', group: 'home' } },
  // 全球速览指数详情（Batch C/D, 2026-08-01）：无菜单，从速览页行点击进入
  { path: '/global/:code', element: wrap(GlobalIndexDetail), auth: true },
  // 自选股（K-watchlist, 2026-07-08）：轻量级关注清单，集中管理入口
  { path: '/favorites', element: wrap(Favorites), auth: true, menu: { name: '我的自选股', label: '我的自选股', icon: 'StarOutlined', group: 'home' } },
  { path: '/instruments', element: wrap(InstrumentList), auth: true, menu: { name: '标的库', icon: 'OrderedListOutlined', group: 'market' } },
  { path: '/instruments/:code', element: wrap(InstrumentDetail), auth: true },
  // Backward-compatible redirects
  { path: '/etfs', element: <Navigate to="/instruments" replace />, auth: true },
  { path: '/etfs/:code', element: <LegacyEtfRedirect />, auth: true },
  // ETF 持仓历史（AlloyResearch, 2026-07-08）：季度披露的 top-10 持仓 + diff
  // 2026-07-27：独立「ETF 持仓」菜单合并进标的详情页持仓模块；本路由仅作深链保留，
  // 无 code 的 picker 版 (/etfs/holdings-history) 已随菜单一并移除。
  { path: '/etfs/:code/holdings-history', element: wrap(EtfHoldingsHistory), auth: true },
  // ---- 个股（合并到标的列表，通过 instrument_type=STOCK 筛选） ----
  // 2026-07-23: 永久重定向到 /instruments，保留 :code 形态
  { path: '/stocks', element: <Navigate to="/instruments?type=STOCK" replace />, auth: true },
  { path: '/stocks/:code', element: <LegacyEtfRedirect />, auth: true },
  // === 行情与市场 ===
  // 2026-08-02 IA 调整：加密货币自「交易」组移入（行情品类而非交易动作）
  { path: '/crypto', element: wrap(CryptoList), auth: true, menu: { name: '加密货币', icon: 'GoldOutlined', group: 'market' } },
  // 2026-08-02 IA 合并（审计 P0-3）：详情统一到 /instruments/:code，本路由仅作深链重定向
  { path: '/crypto/:code', element: <LegacyCryptoRedirect />, auth: true },
  { path: '/sector-rotation', element: wrap(SectorRotation), auth: true, menu: { name: '板块轮动', icon: 'BarChartOutlined', group: 'market' } },
  // 资金流监控（fund-flow, 2026-07-14）：大盘 / 个股 / 板块 / ETF + 综合信号
  { path: '/fund-flow', element: wrap(FundFlow), auth: true, menu: { name: '资金流', label: '资金流', icon: 'ExperimentOutlined', group: 'market' } },
  // 2026-08-02 IA 调整：微结构数据（龙虎榜/北向/两融/解禁）自 learn 组移入，紧邻资金流
  { path: '/microstructure', element: wrap(Microstructure), auth: true, menu: { name: '微结构数据', icon: 'FundOutlined', group: 'market' } },
  { path: '/futures', element: wrap(Futures), auth: true, menu: { name: '商品期货', icon: 'BlockOutlined', group: 'market' } },
  // === 选股与分析（原「选股工具」，2026-08-02 改名；相关性/收益对比自行情组并入） ===
  { path: '/screen', element: wrap(Screen), auth: true, menu: { name: '全市场筛选器', icon: 'FilterOutlined', group: 'screen' } },
  { path: '/discovery-editions', element: wrap(DiscoveryEditions), auth: true, menu: { name: '选股专题', icon: 'ReadOutlined', group: 'screen' } },
  { path: '/scores', element: wrap(ScoreRanking), auth: true, menu: { name: '评分排名', icon: 'TrophyOutlined', group: 'screen' } },
  { path: '/correlation', element: wrap(CorrelationAnalysis), auth: true, menu: { name: '相关性分析', icon: 'ApartmentOutlined', group: 'screen' } },
  { path: '/holdings-overlap', element: wrap(HoldingsOverlap), auth: true, menu: { name: '持仓重叠体检', icon: 'ExperimentOutlined', group: 'screen' } },
  { path: '/comparison', element: wrap(ReturnComparison), auth: true, menu: { name: '收益对比', icon: 'LineChartOutlined', group: 'screen' } },
  { path: '/pools', element: wrap(PoolList), auth: true, menu: { name: '标的池管理', icon: 'AppstoreOutlined', group: 'screen' } },
  { path: '/pools/:id', element: wrap(PoolDetail), auth: true },
  // === 资讯与研究 ===
  { path: '/agent-forum', element: wrap(AgentForum), auth: true, menu: { name: 'AI 圆桌', icon: 'CommentOutlined', group: 'research' } },
  { path: '/research-desk', element: wrap(ResearchDesk), auth: true, menu: { name: '研究跟踪', icon: 'ExperimentOutlined', group: 'home' } },
  { path: '/filing-changes', element: wrap(FilingChanges), auth: true, menu: { name: '报告变化对比', icon: 'FileTextOutlined', group: 'research' } },
  { path: '/scenarios', element: wrap(Scenarios), auth: true, menu: { name: '情景分析', icon: 'FundOutlined', group: 'research' } },
  { path: '/news', element: wrap(NewsFeed), auth: true, menu: { name: '资讯', icon: 'ReadOutlined', group: 'research' } },
  { path: '/deep-reading', element: wrap(DeepReading), auth: true, menu: { name: '深度阅读', icon: 'BookOutlined', group: 'research' } },
  { path: '/intelligence', element: wrap(Intelligence), auth: true, menu: { name: 'AI 速读', icon: 'ReadOutlined', group: 'research' } },
  { path: '/news/:id', element: wrap(NewsDetail), auth: true },
  // 每日夜间 AI 综合研报（B6, 2026-08-02）：晨读主入口，支持 ?date=YYYY-MM-DD 直达
  { path: '/digest', element: wrap(Digest), auth: true, menu: { name: '研究简报', icon: 'ReadOutlined', group: 'research' } },
  { path: '/research', element: wrap(ResearchNotes), auth: true, menu: { name: 'AI 研究笔记', label: 'AI 研究笔记', icon: 'BulbOutlined', group: 'research' } },
  { path: '/reports', element: wrap(ReportBrowser), auth: true, menu: { name: '组合报告', icon: 'FileTextOutlined', group: 'trade' } },
  { path: '/research-reports', element: wrap(ResearchReports), auth: true, menu: { name: '券商研报', icon: 'FilePdfOutlined', group: 'research' } },
  { path: '/cninfo-reports', element: wrap(CninfoReports), auth: true, menu: { name: 'A 股定期报告', icon: 'FileTextOutlined', group: 'research' } },
  { path: '/sec-filings', element: wrap(SECFilings), auth: true, menu: { name: 'SEC 公告', icon: 'BankOutlined', group: 'research' } },
  { path: '/listing-preview', element: wrap(ListingPreview), auth: true, menu: { name: '上市预告', icon: 'CalendarOutlined', group: 'research' } },
  // === 宏观与情绪 ===
  { path: '/macro', element: wrap(Macro), auth: true, menu: { name: '宏观经济', icon: 'FundProjectionScreenOutlined', group: 'macro' } },
  { path: '/sentiment', element: wrap(SentimentOverview), auth: true, menu: { name: '市场情绪', icon: 'HeartOutlined', group: 'macro' } },
  // 2026-08-02 IA 调整（审计 P1-5）：单标情绪并入 /sentiment 页内 Tab，本路由仅作深链重定向，不再上菜单
  { path: '/instrument-sentiment', element: <InstrumentSentimentRedirect />, auth: true },
  { path: '/search-trends', element: wrap(SearchTrends), auth: true, menu: { name: '关注热度', icon: 'FireOutlined', group: 'macro' } },
  // === 量化与回测 ===
  { path: '/strategies', element: wrap(StrategyList), auth: true, menu: { name: '策略管理', icon: 'SettingOutlined', group: 'quant' } },
  { path: '/strategy-library', element: wrap(StrategyLibrary), auth: true, menu: { name: '策略库', icon: 'BookOutlined', group: 'quant' } },
  { path: '/backtests', element: wrap(BacktestList), auth: true, menu: { name: '回测管理', icon: 'ExperimentOutlined', group: 'quant' } },
  { path: '/backtests/:id', element: wrap(BacktestDetail), auth: true },
  { path: '/signals', element: wrap(SignalDashboard), auth: true, menu: { name: '交易信号', icon: 'ThunderboltOutlined', group: 'quant' } },
  // === 交易 ===
  // Simulated fills use multiple quote sources and one unconverted ledger.
  { path: '/paper-trading', element: wrap(PaperTrading), auth: true, menu: { name: '模拟交易', label: '模拟交易', icon: 'DollarOutlined', group: 'trade' } },
  { path: '/live-trading', element: wrap(TradingPanel), auth: true, admin: true },
  // Portfolio Center (P1) — aggregation page reachable from the Dashboard
  // "组合中心" chip row AND from the sidebar (trade group).
  { path: '/portfolio', element: wrap(Portfolio), auth: true, menu: { name: '我的组合', icon: 'WalletOutlined', group: 'trade' } },
  // === 学习与助手（原「学习 & 另类数据」，2026-08-02 改名；微结构数据移入行情组） ===
  { path: '/learning', element: wrap(Learning), auth: true, menu: { name: '教程中心', label: '教程中心', icon: 'BookOutlined', group: 'learn' } },
  { path: '/chat', element: wrap(AIChat), auth: true, menu: { name: 'AI 助手', label: 'AI 助手', icon: 'RobotOutlined', group: 'learn' } },
  // === 通知 ===
  { path: '/notifications', element: wrap(NotificationConfig), auth: true },
  { path: '/notification-logs', element: wrap(NotificationLogs), auth: true },
  // === 运维 ===
  { path: '/etl-status', element: wrap(ETLStatus), auth: true, menu: { name: 'ETL 状态', label: 'ETL 状态', icon: 'ClockCircleOutlined', group: 'ops' } },
  { path: '/admin/etl-status', element: wrap(ETLOpsDashboard), auth: true, admin: true, menu: { name: 'ETL 运维看板', icon: 'MonitorOutlined', group: 'ops' } },
  { path: '/news/health', element: wrap(NewsHealth), auth: true, menu: { name: '资讯健康度', icon: 'MonitorOutlined', group: 'ops' } },
  // 2026-08-02 IA 调整：原「全市场扫描」（选股组）改名「标的库同步」移入运维组——
  // 其实质是 akshare vs DB 标的库对账运维页，非选股工具
  { path: '/scanner', element: wrap(MarketScanner), auth: true, admin: true, menu: { name: '标的库同步', icon: 'ScanOutlined', group: 'ops' } },
  // === 管理 ===
  { path: '/admin/users', element: wrap(AdminUsers), auth: true, admin: true, menu: { name: '用户管理', icon: 'TeamOutlined', group: 'admin' } },
  { path: '/admin/activity', element: wrap(UserActivity), auth: true, admin: true, menu: { name: '用户活跃与日志', icon: 'BarChartOutlined', group: 'admin' } },
  { path: '/admin/data-usage', element: wrap(AdminDataUsage), auth: true, admin: true, menu: { name: '数据通道用量', icon: 'ApiOutlined', group: 'admin' } },
  { path: '/admin/deployments', element: wrap(AdminDeployments), auth: true, admin: true, menu: { name: '部署管理', icon: 'CloudServerOutlined', group: 'admin' } },
  { path: '/', element: <Navigate to="/dashboard" replace />, auth: true },
  // Catch-all 404 (must stay last)
  { path: '*', element: wrap(NotFound), auth: true },
];

export const menuRoutes = routes.filter((r) => r.menu);

/**
 * Group order + display metadata used by the sidebar's 1-level + 2-level
 * collapsible UI. Defined here (single source of truth) so routes.tsx and
 * AppLayout share the same canonical group ordering.
 */
export interface SidebarGroup {
  key: SidebarGroupKey;
  label: string;
  icon: string;
}

export const sidebarGroups: SidebarGroup[] = [
  { key: 'home',     label: '工作台',             icon: 'HomeOutlined' },
  { key: 'market',   label: '行情与市场',       icon: 'LineChartOutlined' },
  { key: 'screen',   label: '选股与分析',       icon: 'FilterOutlined' },
  { key: 'research', label: '资讯与研究',       icon: 'ReadOutlined' },
  { key: 'macro',    label: '宏观与情绪',       icon: 'FundProjectionScreenOutlined' },
  { key: 'quant',    label: '量化与回测',       icon: 'ExperimentOutlined' },
  { key: 'trade',    label: '组合',             icon: 'DollarOutlined' },
  { key: 'learn',    label: '学习与助手',       icon: 'BookOutlined' },
  { key: 'ops',      label: '运维',             icon: 'ToolOutlined' },
  { key: 'admin',    label: '管理',             icon: 'SafetyCertificateOutlined' },
];
