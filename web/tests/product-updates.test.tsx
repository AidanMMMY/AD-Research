import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import ReleaseUpdates from '@/components/ReleaseUpdates';
import client from '@/api/client';

vi.mock('@/api/client', () => ({default: {get: vi.fn(), put: vi.fn()}}));
afterEach(() => { cleanup(); vi.clearAllMocks(); localStorage.clear(); });

it('requires a click to stop weekly mail and verifies the response', async () => {
  vi.mocked(client.get).mockResolvedValue({data:{enabled:true}});
  vi.mocked(client.put).mockResolvedValue({data:{enabled:false}});
  render(<MemoryRouter initialEntries={['/learning?updates=email']}><ReleaseUpdates accountId={9} /></MemoryRouter>);
  const stop = await screen.findByRole('button',{name:'停收功能周报'});
  expect(client.put).not.toHaveBeenCalled();
  fireEvent.click(stop);
  expect(await screen.findByRole('button',{name:'恢复订阅'})).toBeVisible();
  expect(client.put).toHaveBeenCalledWith('/product-updates/preferences', {enabled:false});
});

it('does not present missing preferences as a successful opt-out', async () => {
  vi.mocked(client.get).mockRejectedValueOnce(new Error()).mockResolvedValueOnce({data:{enabled:true}});
  render(<MemoryRouter><ReleaseUpdates accountId={9} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button',{name:/更新摘要/}));
  expect(client.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:/邮件偏好/}));
  fireEvent.click(await screen.findByRole('button',{name:'重新读取'}));
  expect(await screen.findByRole('button',{name:'停收功能周报'})).toBeVisible();
});
