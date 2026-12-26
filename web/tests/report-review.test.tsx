import {cleanup, render, screen} from '@testing-library/react';
import {afterEach, expect, it} from 'vitest';
import {parsePeriod, ReviewTrail} from '@/pages/Digest/OpportunityRadar';

afterEach(cleanup);
it('keeps legacy editions unbadged and pending or contested work visible',()=>{
  const {rerender}=render(<ReviewTrail/>);
  expect(screen.queryByRole('group')).toBeNull();
  rerender(<ReviewTrail review={{status:'held',total:1,checks:[{key:'T1',status:'conflict',quote:'证据',finding:'原单位',reason:'币种不一致'}]}}/>);
  expect(screen.getByText(/存在争议/)).toBeVisible();
  expect(screen.getByText(/币种不一致/)).toBeInTheDocument();
  rerender(<ReviewTrail review={{status:'pending'}}/>);
  expect(screen.getByText(/复核未完成/)).toBeVisible();
  expect(parsePeriod('year')).toBe('week');
  expect(parsePeriod('quarter')).toBe('quarter');
});

it('shows safe failure stage and does not reflect arbitrary diagnostic text', () => {
  const view = render(<ReviewTrail review={{ status: 'pending', stage: 'evidence', reason: 'quote' }} />);
  expect(view.getByText(/提取证据阶段 · 引文未能与原始材料逐字对应/)).toBeInTheDocument();
  view.rerender(<ReviewTrail review={{ status: 'pending', stage: 'review', reason: 'untrusted-debug-text' }} />);
  expect(view.queryByText(/untrusted-debug-text/)).toBeNull();
  expect(view.getByText(/复核稿件阶段 · 尚未取得完整复核结果/)).toBeInTheDocument();
});

it('distinguishes provider length truncation from quota and from a conflicting claim', () => {
  render(<ReviewTrail review={{ status: 'pending', stage: 'evidence', reason: 'output_truncated', total: 7 }} />);
  expect(screen.getByText(/提取证据阶段 · 模型输出达到长度上限，未采纳截断结果/)).toBeInTheDocument();
  expect(screen.queryByText(/两轮复核通过/)).toBeNull();
});
