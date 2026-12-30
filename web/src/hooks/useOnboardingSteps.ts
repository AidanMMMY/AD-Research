import { createElement, useMemo, type ReactNode } from 'react';
import { SearchOutlined, ReadOutlined, StarOutlined } from '@ant-design/icons';

export interface OnboardingStep {
  key: string;
  title: string;
  description: string;
  path: string;
  action: string;
  icon: ReactNode;
  target: () => HTMLElement | null;
}

export function useOnboardingSteps(): OnboardingStep[] {
  return useMemo(() => [
    { key: 'find', title: '找到第一个研究对象', icon: createElement(SearchOutlined),
      description: '输入名称或代码查找标的。用 ⌘K 或 Ctrl+K 也能直接查找页面、标的和资讯。',
      action: '打开标的库', path: '/instruments', target: () => document.querySelector<HTMLElement>('.desk-header input') },
    { key: 'check', title: '核对数据和原文', icon: createElement(ReadOutlined),
      description: '先看评分的交易日和范围，再从资讯中核对公告时间、来源与原文。',
      action: '查看最新资讯', path: '/news', target: () => null },
    { key: 'save', title: '建立自己的自选清单', icon: createElement(StarOutlined),
      description: '在标的详情点击星标。下次回到工作台，就能查看自己关注的标的。',
      action: '查看自选', path: '/favorites', target: () => null },
  ], []);
}
