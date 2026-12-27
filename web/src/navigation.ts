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
    {label:'资讯', paths:['/news','/digest','/sentiment','/search-trends','/listing-preview']},
  ]},
  {label:'发现', short:'发现', icon:'FilterOutlined', tasks:[
    {label:'标的库', paths:['/instruments']},
    {label:'筛选与排名', paths:['/screen','/scores']},
    {label:'多标的分析', paths:['/comparison','/correlation','/holdings-overlap']},
  ]},
  {label:'研究', short:'研究', icon:'ReadOutlined', tasks:[
    {label:'公司披露', paths:['/cninfo-reports','/filing-changes','/sec-filings']},
    {label:'研报与讨论', paths:['/research-reports','/agent-forum']},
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
  '/screen':'条件筛选', '/scores':'评分排名', '/global':'全球行情', '/news':'最新资讯',
  '/research-desk':'跟踪清单', '/research':'研究笔记', '/strategies':'我的策略',
  '/portfolio':'账户概览', '/pools':'标的池', '/cninfo-reports':'A 股报告',
  '/filing-changes':'变化对比', '/holdings-overlap':'持仓重叠', '/sentiment':'市场情绪',
};

export function relatedPath(target: string, current: string, query: URLSearchParams) {
  const carry = new URLSearchParams();
  const from = taskFor(current)?.task;
  if (!from?.paths.includes(target)) return target;
  if (from.paths.includes('/fund-flow')) {
    const date = query.get('date');
    const nonTrading = current === '/microstructure' && ['releases','hsgt'].includes(query.get('tab') || '');
    return !nonTrading && date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? target + '?date=' + date : target;
  }
  const keys = from.paths.includes('/comparison') ? ['codes']
    : from.paths.includes('/cninfo-reports') && target !== '/sec-filings' ? ['symbol','type']
    : from.paths.includes('/screen') ? ['market','template_id']
    : from.paths.includes('/research-desk') && target !== '/research-desk' ? ['symbol']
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
  return target + (carry.size ? '?' + carry : '');
}

/** The route owns the outer canvas. Reading measures belong inside it. */
export function workspaceProfile(path: string) {
  const base = taskFor(path)?.path ?? path;
  if (base === '/digest') return 'edition';
  if (base === '/news') return path === base ? 'wire' : 'article';
  if (base === '/global' && path === base) return 'markets';
  if (base === '/instruments' && path !== base) return 'detail';
  if (['/chat', '/learning', '/notifications', '/notification-config'].includes(base)) return 'focused';
  if (['/dashboard','/favorites','/research-desk','/sector-rotation','/macro',
    '/sentiment','/search-trends','/strategy-library','/global'].includes(base)) return 'desk';
  if (['/fund-flow','/instruments','/comparison','/correlation','/holdings-overlap','/screen','/scores',
    '/cninfo-reports','/filing-changes','/sec-filings','/research-reports','/listing-preview',
    '/crypto','/futures','/microstructure','/etl-status','/news/health','/scanner'].includes(base)
    || base.startsWith('/admin/')) return 'table';
  return 'standard';
}
