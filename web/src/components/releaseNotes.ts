// A new reader-facing edition needs a new id. Keep destinations in this build.
export const releaseNotes = {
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
      description: '一起浏览国际新闻、宏观来源和政策事件，也能看到尚未评级的稿件。',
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
} as const;
