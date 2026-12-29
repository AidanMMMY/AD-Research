import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import AdminUsers from '@/pages/AdminUsers';
import { useAuthStore } from '@/stores/auth';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  resendOpening: vi.fn(),
  update: vi.fn(),
  delete: vi.fn(),
  resetPassword: vi.fn(),
}));

vi.mock('@/api', () => ({
  adminUsersApi: api,
  authApi: {
    login: vi.fn(),
    logout: vi.fn(),
    me: vi.fn(),
  },
}));

if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

if (!window.ResizeObserver) {
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function renderAdminUsers() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <AdminUsers />
    </QueryClientProvider>,
  );
  return { queryClient, ...result };
}

async function openCreateModal(username = 'newuser') {
  fireEvent.click(screen.getByRole('button', { name: /新\s*增\s*用\s*户/ }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByPlaceholderText('用户名'), {
    target: { value: username },
  });
  return dialog;
}

function modalOkButton(dialog: HTMLElement) {
  return within(dialog).getByRole('button', { name: /确\s*定|OK|创建账号|重置并发送邮件/ });
}

function expectPlaintextAbsentFromMutationCache(queryClient: QueryClient, plaintext: string) {
  for (const mutation of queryClient.getMutationCache().getAll()) {
    expect(JSON.stringify(mutation.state.data ?? '')).not.toContain(plaintext);
  }
}

describe('AdminUsers 自动密码流程', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'admin', role: 'admin' },
    });
    api.list.mockResolvedValue({
      data: [
        {
          id: 2,
          username: 'target',
          email: 'target@example.org',
          role: 'user',
          is_active: true,
          created_at: '2026-10-24T00:00:00Z',
        },
      ],
    });
  });

  afterEach(cleanup);

  it('开户只提交绑定邮箱，管理员看不到初始密码', async () => {
    api.create.mockResolvedValue({ data: { username: 'newuser', delivery: 'sent' } });
    renderAdminUsers();
    const dialog = await openCreateModal();
    expect(dialog.querySelector('input[type="password"]')).toBeNull();
    fireEvent.change(within(dialog).getByPlaceholderText('friend@example.com'), {
      target: { value: 'Reader@EXAMPLE.com' },
    });
    fireEvent.click(modalOkButton(dialog));
    await waitFor(() => expect(api.create).toHaveBeenCalledTimes(1));
    expect(api.create.mock.calls[0][0]).toEqual({
      username: 'newuser',
      email: 'reader@example.com',
      is_active: true,
      role: 'user',
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByText(/初始密码/)).not.toBeInTheDocument();
  });

  it('缺少或错误的邮箱不会提交', async () => {
    renderAdminUsers();
    const dialog = await openCreateModal();
    for (const value of ['', 'incorrect-format']) {
      fireEvent.change(within(dialog).getByPlaceholderText('friend@example.com'), {
        target: { value },
      });
      fireEvent.click(modalOkButton(dialog));
      await within(dialog).findByText('请输入有效的邮箱地址');
      expect(api.create).not.toHaveBeenCalled();
    }
  });

  it('创建请求进行中禁用重复提交并保留弹窗', async () => {
    const pending = deferred<unknown>();
    api.create.mockReturnValue(pending.promise);
    renderAdminUsers();
    const dialog = await openCreateModal();
    fireEvent.change(within(dialog).getByPlaceholderText('friend@example.com'), {
      target: { value: 'reader@example.com' },
    });
    fireEvent.click(modalOkButton(dialog));
    await waitFor(() => expect(api.create).toHaveBeenCalledTimes(1));
    fireEvent.click(modalOkButton(dialog));
    expect(api.create).toHaveBeenCalledTimes(1);
    fireEvent.click(within(dialog).getByRole('button', { name: /^(取\s*消|Cancel)$/ }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    pending.resolve({ data: { delivery: 'failed' } });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('在已有账号下核对收件人并重发，只传用户 ID 与版本', async () => {
    api.list.mockResolvedValue({
      data: [
        {
          id: 8,
          username: 'demo',
          email: 'reader@example.com',
          role: 'user',
          is_active: true,
          must_change_password: true,
          delivery: 'failed',
          opening_version: 2,
        },
      ],
    });
    api.resendOpening.mockResolvedValue({ data: { delivery: 'sent' } });
    renderAdminUsers();
    expect(await screen.findByText(/提交未确认 · 待重发/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '重置密码' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '重发开户信' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('reader@example.com')).toBeInTheDocument();
    expect(dialog.querySelector('input')).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: '确认发送' }));
    await waitFor(() => expect(api.resendOpening).toHaveBeenCalledWith(8, 2));
    expect(api.create).not.toHaveBeenCalled();
    expect(api.resetPassword).not.toHaveBeenCalled();
  });

  it('禁用开户时明确告知不会发送，收件邮箱仍须填写', async () => {
    api.create.mockResolvedValue({ data: { delivery: 'pending' } });
    renderAdminUsers();
    const dialog = await openCreateModal('deferred_user');
    fireEvent.click(within(dialog).getByRole('switch'));
    const create = await within(dialog).findByRole('button', { name: '创建禁用账号' });
    expect(within(dialog).getByText(/暂不发送开户信/)).toBeInTheDocument();
    fireEvent.click(create);
    await within(dialog).findByText('请输入有效的邮箱地址');
    expect(api.create).not.toHaveBeenCalled();
    fireEvent.change(within(dialog).getByPlaceholderText('friend@example.com'), {
      target: { value: 'deferred@example.org' },
    });
    fireEvent.click(create);
    await waitFor(() =>
      expect(api.create).toHaveBeenCalledWith({
        username: 'deferred_user',
        email: 'deferred@example.org',
        is_active: false,
        role: 'user',
      }),
    );
    expect(api.resendOpening).not.toHaveBeenCalled();
  });

  it('提交中的邮件不能重复发送，已过期的临时密码可重发，已完成的账号无重发入口', async () => {
    const base = { is_active: true, role: 'user', email: 'one@example.org', opening_version: 1 };
    api.list.mockResolvedValue({
      data: [
        {
          ...base,
          id: 2,
          username: 'queued',
          delivery: 'sending',
          resend_after: new Date(Date.now() + 240000).toISOString(),
        },
        {
          ...base,
          id: 3,
          username: 'expired',
          email: 'two@example.org',
          delivery: 'sent',
          opening_expires_at: new Date(0).toISOString(),
        },
        { ...base, id: 4, username: 'verified', email: 'three@example.org', delivery: 'completed' },
      ],
    });
    renderAdminUsers();
    expect(await screen.findByText('提交中…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /秒后可重发/ })).toBeDisabled();
    expect(screen.getByText('临时密码已过期')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重发开户信' })).toBeEnabled();
    expect(screen.getByText('已完成首登改密')).toBeInTheDocument();
    expect(api.resendOpening).not.toHaveBeenCalled();
  });

  it('编辑账号可同时修改昵称、用户名、邮箱', async () => {
    api.update.mockResolvedValue({ data: { id: 2, username: 'reader' } });
    renderAdminUsers();
    fireEvent.click(await screen.findByRole('button', { name: /编\s*辑/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByPlaceholderText('用户名'), {
      target: { value: 'reader' },
    });
    fireEvent.change(within(dialog).getByPlaceholderText('friend@example.com'), {
      target: { value: 'Friend@Example.com' },
    });
    fireEvent.change(within(dialog).getByPlaceholderText('留空时显示用户名'), {
      target: { value: '星河' },
    });
    fireEvent.click(modalOkButton(dialog));
    await waitFor(() =>
      expect(api.update).toHaveBeenCalledWith(
        2,
        expect.objectContaining({
          nickname: '星河',
          email: 'friend@example.com',
          username: 'reader',
        }),
      ),
    );
  });

  it('明确区分重置邮件的提交与实际送达，不把回执当作入箱', async () => {
    api.list.mockResolvedValue({data:[{
      id: 2, username:'reader', email:'reader@example.org', is_active:true, role:'user',
      opening_version:1, delivery:'sent', reset_notice:true,
      opening_attempted_at:'2026-12-26T11:49:53Z',
      opening_expires_at:new Date(Date.now()+3600000).toISOString(),
    }]});
    renderAdminUsers();
    expect(await screen.findByText('服务器已接收')).toBeInTheDocument();
    expect(screen.getByText('重置信')).toBeInTheDocument();
    expect(screen.getByText('重置待改')).toBeInTheDocument();
    expect(screen.getByText('19:49')).toBeInTheDocument();
    expect(screen.getByText(/服务器接收不代表送达/)).toHaveTextContent('北京时间');
    expect(api.resetPassword).not.toHaveBeenCalled();
    expect(api.resendOpening).not.toHaveBeenCalled();
  });

  it('本人受保护，已改密不展示旧有效期，无邮箱和禁用状态不会产生可发送入口', async () => {
    const base = { role: 'user', is_active: true };
    api.list.mockResolvedValue({ data: [
      { ...base, id: 1, username: 'admin', email: 'me@example.org', role: 'admin',
        delivery: 'completed', reset_notice: true, opening_expires_at: '2035-11-18T06:30:00Z' },
      { ...base, id: 4, username: 'legacy' },
      { ...base, id: 5, username: 'paused', email: 'paused@example.org',
        delivery: 'pending', is_active: false },
    ] });
    renderAdminUsers();
    expect(await screen.findByText('已完成重置改密')).toBeInTheDocument();
    expect(screen.queryByText(/2035/)).toBeNull();
    expect(screen.getByText('无回执')).toBeInTheDocument();
    expect(screen.getByText('未绑定邮箱')).toBeInTheDocument();
    expect(screen.getByText('待发送')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '编辑资料' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /删除用户 admin|发送开户信|重置密码/ })).toBeNull();
  });

  it('重置密码不展示明文并防止重复请求', async () => {
    const pending = deferred<unknown>();
    api.resetPassword.mockReturnValue(pending.promise);
    const { queryClient } = renderAdminUsers();

    fireEvent.click(await screen.findByRole('button', { name: '重置密码' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(modalOkButton(dialog));
    await waitFor(() => expect(api.resetPassword).toHaveBeenCalledTimes(1));
    fireEvent.click(modalOkButton(dialog));
    expect(api.resetPassword).toHaveBeenCalledTimes(1);

    expect(dialog.querySelector('input')).toBeNull();
    expect(api.resetPassword).toHaveBeenCalledWith(2, {
      username: 'target',
      email: 'target@example.org',
      version: 0,
    });
    pending.resolve({
      data: { delivery: 'sent', reset_notice: true },
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.queryByText('ResetOneTime123')).toBeNull();
    await waitFor(() => {
      expectPlaintextAbsentFromMutationCache(queryClient, 'ResetOneTime123');
    });
  });
});
