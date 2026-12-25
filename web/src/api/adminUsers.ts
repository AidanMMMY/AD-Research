import client from './client';
import type {
  UserAdminItem,
  UserCreateRequest,
  UserUpdateRequest,
  PasswordResetRequest,
  PasswordResetResponse,
} from '@/types/user';

export const adminUsersApi = {
  preview: (kind: string) =>
    client.get<{ subject: string; html: string; text: string }>(
      `/admin/users/mail/preview/${kind}`,
    ),
  sendSample: (kind: string, user_id: number, email: string) =>
    client.post<{ accepted: boolean }>(
      `/admin/users/mail/sample/${kind}`,
      { user_id, email },
      { timeout: 90000 },
    ),
  list: () => client.get<UserAdminItem[]>('/admin/users'),
  create: (data: UserCreateRequest) =>
    client.post<UserAdminItem>('/admin/users', data, { timeout: 90000 }),
  resendOpening: (id: number, version: number) =>
    client.post<UserAdminItem>(
      `/admin/users/${id}/resend-opening`,
      { version },
      { timeout: 90000 },
    ),
  update: (id: number, data: UserUpdateRequest) =>
    client.put<UserAdminItem>(`/admin/users/${id}`, data),
  delete: (id: number) => client.delete(`/admin/users/${id}`),
  resetPassword: (id: number, data: PasswordResetRequest) =>
    client.post<PasswordResetResponse>(`/admin/users/${id}/reset-password`, data, {
      timeout: 90000,
    }),
};
