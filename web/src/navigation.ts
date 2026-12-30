import { validOrigin } from '@/utils/analysisJourney';
/** Stable routes stay in routes.tsx. This is the task hierarchy shared by the
 * sidebar, mobile dock, section links, breadcrumb and command palette. */
export interface WorkspaceTask {
  label: string;
  paths: string[];
}
export interface WorkspaceGroup {
  label: string;
  short: string;
  icon: string;
  tasks: WorkspaceTask[];
  auxiliary?: boolean;
}
export const primary: WorkspaceGroup[] = [
  {label: '工作台', short: '工作台', icon: 'DashboardOutlined', tasks: [
    {label:'今日', paths:['/dashboard']},
    {label:'我的自选', paths:['/favorites']},
    {label:'研究跟踪', paths:['/research-desk','/scenarios','/research']},
  ]},
  {label: '市场', short:'市场', icon:'CompassOutlined', tasks:[
    {label:'全球速览', paths:['/global','/macro','/futures','/crypto']},
    {label:'资金与板块', paths:['/fund-flow','/sector-rotation','/microstructure']},
    {label:'情报中心', paths:['/news','/intelligence','/deep-reading','/digest','/sentiment','/search-trends','/listing-preview']},
  ]},
  {label:'发现', short:'发现', icon:'FilterOutlined', tasks:[
    {label:'标的库', paths:['/instruments']},
    {label:'筛选与排名', paths:['/screen','/scores','/discovery-editions']},
    {label:'多标的分析', paths:['/comparison','/correlation','/holdings-overlap']},
  ]},
  {label:'研究', short:'研究', icon:'ReadOutlined', tasks:[
    {label:'公司披露', paths:['/cninfo-reports','/filing-changes','/sec-filings']},
    {label:'券商研报', paths:['/research-reports']},
    {label:'AI 圆桌', paths:['/agent-forum']},
    {label:'标的池', paths:['/pools','/reports']},
  ]},
];
export const auxiliary: WorkspaceGroup[] = [
  {label:'策略实验', short:'策略', icon:'ExperimentOutlined', auxiliary:true, tasks:[
    {label:'策略与回测', paths:['/strategy-library','/strategies','/backtests','/signals']},
    {label:'模拟账户', paths:['/portfolio','/paper-trading']},
  ]},
  {label:'学习与助手', short:'帮助', icon:'BookOutlined', auxiliary:true, tasks:[
    {label:'教程中心', paths:['/learning']},
    {label:'AI 助手', paths:['/chat']},
  ]},
  {label:'运维', short:'运维', icon:'ToolOutlined', auxiliary:true, tasks:[
    {label:'数据运行', paths:['/etl-status','/admin/etl-status','/news/health','/scanner']},
  ]},
  {label:'管理', short:'管理', icon:'SafetyCertificateOutlined', auxiliary:true, tasks:[
    {label:'平台管理', paths:['/admin/users','/admin/activity','/admin/data-usage','/admin/deployments']},
  ]},
];
export const workspaceGroups = [...primary, ...auxiliary];

export function taskFor(path: string) {
  path = path.replace(/\/+$/, '');
  if (path.startsWith('/etfs/')) path = '/instruments';
  // Exact matches take precedence over detail routes like /news/:id.
  for (const group of workspaceGroups) {
    for (const task of group.tasks) if (task.paths.includes(path)) return {group, task, path};
  }
  for (const group of workspaceGroups) {
    for (const task of group.tasks) {
      const base = task.paths.find(p => path.startsWith(p+'/'));
      if (base) return {group, task, path:base};
    }
  }
}

export const sectionTitles: Record<string,string> = {
  '/favorites':'我的自选', '/learning':'教程中心',
  '/screen':'条件筛选', '/scores':'评分排名', '/global':'全球行情', '/news':'最新资讯',
  '/research-desk':'跟踪清单', '/research':'研究笔记', '/strategies':'我的策略',
  '/portfolio':'账户概览', '/pools':'标的池', '/cninfo-reports':'A 股报告',
  '/filing-changes':'变化对比', '/holdings-overlap':'持仓重叠', '/sentiment':'市场情绪',
};

// The desk uses ?symbol= for a new draft. Existing cases travel with a
// distinct code and ID, never a thesis, private assumptions or a return URL.
export function deskSelection(id: number, code: string, view: string) {
  return new URLSearchParams({ view, case: String(id), case_code: code });
}

function researchPath(target: string, current: string, query: URLSearchParams) {
  const fromDesk = current === '/research-desk';
  const id = query.get(fromDesk ? 'case' : 'from_case');
  const code = query.get(fromDesk ? 'case_code' : 'symbol');
  const view = query.get(fromDesk ? 'view' : 'from_view');
  const carry = new URLSearchParams();
  const origin = id && /^[1-9]\d*$/.test(id) && Number.isSafeInteger(Number(id)) &&
    code && /^[A-Za-z0-9^][A-Za-z0-9._^-]{0,31}$/.test(code);
  if (origin) {
    const tab = view === 'archived' || view === 'pending' ? view : 'active';
    if (target === '/research-desk') return target + '?' + deskSelection(Number(id), code, tab);
    carry.set('symbol', code);
    carry.set('from_case', id);
    carry.set('from_view', tab);
  } else if (target !== '/research-desk' && query.get('symbol')) {
    carry.set('symbol', query.get('symbol')!);
  }
  return target + (carry.size ? '?' + carry : '');
}

export function relatedPath(target: string, current: string, query: URLSearchParams) {
  const carry = new URLSearchParams();
  const from = taskFor(current)?.task;
  if (!from?.paths.includes(target)) return target;
  if ((current === '/intelligence' && target === '/deep-reading') ||
      (current === '/deep-reading' && target === '/intelligence')) {
    // Repeated read IDs are intentional. Keep the search selection across sibling tabs.
    for (const [key,value] of query) {
      if (['event','read','manual','q','topic','difficulty'].includes(key)) carry.append(key,value);
    }
    return target + (carry.size ? '?' + carry : '');
  }
  if (from.paths.includes('/research-desk')) return researchPath(target, current, query);
  if (target === '/discovery-editions' || current === '/discovery-editions') {
    const value = query.get('market');
    if (value === 'US' || value === 'us') return target + '?market=' + (target === '/scores' ? 'us' : 'US');
    if (value === 'A股' || value === 'cn_a') return target + '?market=' + (target === '/scores' ? 'cn_a' : 'A股');
    return target;
  }
  if (from.paths.includes('/fund-flow')) {
    const date = query.get('date');
    const nonTrading = current === '/microstructure' && ['releases','hsgt'].includes(query.get('tab') || '');
    return !nonTrading && date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? target + '?date=' + date : target;
  }
  const keys = from.paths.includes('/comparison') ? ['codes']
    : from.paths.includes('/cninfo-reports') && target !== '/sec-filings' ? ['symbol','type']
    : from.paths.includes('/screen') ? ['market','template_id']
    : [];
  for (const key of keys) {
    const value = query.get(key);
    if (!value) continue;
    if (key === 'market') {
      const markets: Record<string, string> = target === '/scores'
        ? { 'A股': 'cn_a', US: 'us' } : { cn_a: 'A股', us: 'US' };
      if (Object.prototype.hasOwnProperty.call(markets, value)) carry.set(key, markets[value]);
    } else if (key !== 'type' || ['annual','semi','q1','q3'].includes(value)) carry.set(key, value);
  }
  const via = from.paths.includes('/comparison') && validOrigin(query.get('via'));
  if (via) carry.set('via', via);
  return target + (carry.size ? '?' + carry : '');
}

// Detail routes inherit their parent's canvas. Text measure belongs to inner columns.
export function workspaceProfile(path: string) {
  const root = taskFor(path)?.task.paths[0] ?? path;
  if (root === '/global') return 'markets';
  if (root === '/news') return 'wire';
  if (['/chat','/learning','/notifications','/notification-config'].includes(root)) return 'focused';
  if (['/dashboard','/favorites','/research-desk','/strategy-library'].includes(root)) return 'desk';
  if (['/fund-flow','/instruments','/comparison','/screen','/cninfo-reports','/research-reports',
    '/agent-forum','/etl-status','/admin/users'].includes(root)) return 'table';
  return 'standard';
}
