// A new reader-facing edition needs a new id. Keep destinations in this build.
export const releaseNotes = {
  id: '2026-12-27.4',
  date: '2026-12-27',
  items: [
    {
      title: '从资金到行业，按同一天核对',
      description: '查看板块近 30 日资金、同口径轮动排名，展开信号核对个股龙虎榜。',
      action: '查看板块资金',
      to: '/fund-flow?tab=sector',
    },
    {
      title: '观察手记与新话题',
      description: '跟踪消费、医美、宠物、养老等领域。核对原题，了解哪些情况会改变判断。',
      action: '打开观察手记',
      to: '/digest?view=experts',
    },
    {
      title: '全球观察新增地区与行业栏目',
      description: '查看各地媒体和专业刊物的收录情况，或单独阅读 Medium 作者观点。',
      action: '看作者观点',
      to: '/news?market=opinion',
    },
    {
      title: '中国企业全球商业机会雷达',
      description: '周报追踪线索，月报看延续，季报查披露。可展开两轮复核记录。',
      action: '打开机会周报',
      to: '/digest?view=radar',
    },
    {
      title: '汽车同业 · 年报对照',
      description: '对照比亚迪与长城汽车的合并报表、计量单位和原件页码。',
      action: '查看同业证据',
      to: '/cninfo-reports?peers=auto-2025',
    },
  ],
} as const;
