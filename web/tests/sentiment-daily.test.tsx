import { render } from '@testing-library/react';
import { expect, it } from 'vitest';
import DailySentiment from '@/pages/Sentiment/DailySentiment';

it('plots observed zeros, breaks on missing days and joins only adjacent scores', () => {
  const { container, getByRole } = render(<DailySentiment points={[
    ['2026-12-24', 0, 1], ['2026-12-25', null, 0],
    ['2026-12-26', -0.5, 3], ['2026-12-27', 0.8, 1],
  ]} />);
  const graph = getByRole('img');
  expect(graph.getAttribute('aria-label')).toContain('12-24 · 0.00');
  expect(graph.getAttribute('aria-label')).not.toContain('12-25');
  expect(container.querySelectorAll('circle')).toHaveLength(3);
  expect(container.querySelectorAll('g line')).toHaveLength(1);
});

it('never plots the legacy zero-padded trend without sample counts', () => {
  const { container } = render(<DailySentiment points={undefined} />);
  expect(container.textContent).toContain('无分日记录');
});
