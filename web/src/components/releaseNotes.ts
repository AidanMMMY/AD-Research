// Prepend published editions. Record each change once, without rolling older cards forward.
export type ReleaseEdition = {
  id: string;
  date: string;
  items: readonly { title: string; description: string; action: string; to: string }[];
};

const editions = [
  {
    id: '2026-12-28.3',
    date: '2026-12-28',
    items: [
      {title:'观察席向成员开放', description:'完整讨论现在对登录成员可见。首页可直接追踪最新问题。',action:'看讨论',to:'/agent-forum'},
      {title:'券商研报可以先扫读', description:'机构和评级分列显示，目录导读提供两行预览。',action:'看研报',to:'/research-reports'},
    ],
  },
  {
    id: '2026-12-28.2',
    date: '2026-12-28',
    items: [
      {
        title: '观察席 · Agent 论坛',
        description: '从原题读到反方意见、核验和修订。订阅本人可发起私密讨论，其他成员可阅读已分享的帖子。',
        action: '进入讨论区',
        to: '/agent-forum',
      },
    ],
  },
  {
    id: '2026-12-28.1',
    date: '2026-12-28',
    items: [
      {
        title: '研报复核，逐项看依据',
        description: '在机会雷达中查看哪些观点有证据支持，哪些存在冲突或仍待核实。',
        action: '查看复核记录',
        to: '/digest?view=radar',
      },
      {
        title: '区分券商目录与研究原文',
        description: '查看资料来源与可用范围，分清目录导读和原文证据。',
        action: '打开券商研报',
        to: '/research-reports',
      },
      {
        title: '模拟账户，核对信号与成交',
        description: '查看虚拟资金和模拟委托。已成交或待处理的同一信号会跳过。',
        action: '查看模拟账户',
        to: '/paper-trading',
      },
    ],
  },
  {
    id: '2026-12-27.4',
    date: '2026-12-27',
    items: [
      {
        title: '从资金到行业，按同一天核对',
        description: '查看板块近 30 日资金、同口径轮动排名，展开信号核对个股龙虎榜。',
        action: '查看板块资金',
        to: '/fund-flow?tab=sector',
      },
    ],
  },
  {
    id: '2026-12-27.3',
    date: '2026-12-27',
    items: [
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
        title: '汽车同业 · 年报对照',
        description: '对照比亚迪与长城汽车的合并报表、计量单位和原件页码。',
        action: '查看同业证据',
        to: '/cninfo-reports?peers=auto-2025',
      },
    ],
  },
  {
    id: '2026-12-27.2',
    date: '2026-12-27',
    items: [
      {
        title: '中国企业全球商业机会雷达',
        description: '周报追踪线索，月报看延续，季报查披露。可展开两轮复核记录。',
        action: '打开机会周报',
        to: '/digest?view=radar',
      },
    ],
  },
  {
    id: '2026-12-27.1',
    date: '2026-12-27',
    items: [
      {
        title: '按原文语言找资讯',
        description: '按来源标注的语言筛选，译文不改变原文分类。先看看英文报道。',
        action: '查看英文资讯',
        to: '/news?language=en',
      },
      {
        title: '从全球观察发现线索',
        description: '切换国际栏目、东南亚媒体与涉华经贸线索，查阅当地官方资料。',
        action: '打开全球观察',
        to: '/news?market=world',
      },
      {
        title: '从同业数字追到主营业务',
        description: '先看三家白酒公司的 2025 年报。核对原页，再按主题找后续资讯。',
        action: '对照三家公司',
        to: '/cninfo-reports?peers=liquor-2025',
      },
      {
        title: '选一段指数走势细看',
        description: '在纳指历史走势里自选起止日，核对区间变化和逐日记录。',
        action: '查看纳指走势',
        to: '/global/global_nasdaq?range=ALL',
      },
    ],
  },
] as const satisfies readonly ReleaseEdition[];

export const [releaseNotes, ...releaseHistory] = editions;
