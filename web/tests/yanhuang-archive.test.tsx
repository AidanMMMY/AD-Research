import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it } from 'vitest';
import YanhuangArchive from '@/pages/News/YanhuangArchive';

afterEach(cleanup);

function openYear(year: number) {
  render(<MemoryRouter initialEntries={['/deep-reading?view=yanhuang&year=' + year]}>
    <YanhuangArchive/>
  </MemoryRouter>);
  return screen.getByRole('searchbox');
}

it('limits 2016 to seven available issues, searching both printed and contents titles', () => {
  const input = openYear(2016);
  expect(screen.getByText('144 条')).toBeTruthy();
  expect(screen.getByLabelText('限定期号').querySelectorAll('option')).toHaveLength(8);
  expect(document.querySelectorAll('.issue-shelf li')).toHaveLength(7);
  for (const term of ['八十年代关于', '八十年前关于', '智效民']) {
    fireEvent.change(input, {target: {value: term}});
    expect(screen.getByText(/八十年前关于/).closest('a')?.href).toContain('2016-07.pdf#page=45');
  }
  fireEvent.change(input, {target: {value: '八十年代关于'}});
  expect(screen.getByText('核对目录').closest('a')?.href).toContain('2016-07.pdf#page=2');
  fireEvent.change(screen.getByLabelText('限定期号'), {target: {value: '6'}});
  expect(screen.getByText('0 条')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('刊年'), {target: {value: '2013'}});
  expect(screen.getByText('249 条')).toBeTruthy();
  expect(document.querySelectorAll('.issue-record a[href*="2013-12.pdf#page=9"]:last-child')).toHaveLength(249);
});

it('keeps unmatched titles at issue level, preserving links to the annual bibliography', () => {
  const input = openYear(2015);
  expect(screen.getByText('291 条')).toBeTruthy();
  expect(document.querySelectorAll('.issue-record a:first-of-type[href*="#page="]')).toHaveLength(290);
  fireEvent.change(input, {target: {value: '再接再厉，勇往直前'}});
  expect(screen.getByText(/年度索引原标第 1 期/).closest('a')?.href).toContain('2015-05.pdf#page=3');
  fireEvent.change(input, {target: {value: '我认识的贪官王守'}});
  expect(screen.getByText(/打开整期/).closest('a')?.href).toMatch(/2015-01\.pdf$/);
  expect(screen.getByText('核对总目').closest('a')?.href).toContain('2015-12.pdf#page=');
});
