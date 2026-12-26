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
