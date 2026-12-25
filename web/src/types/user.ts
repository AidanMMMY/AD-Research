export interface UserAdminItem {
  id: number;
  username: string;
  nickname?: string | null;
  role: 'admin' | 'user';
  is_active: boolean;
  must_change_password?: boolean;
  email?: string | null;
  mail_tester?: boolean;
  reset_notice?: boolean;
  delivery?: 'pending' | 'sending' | 'sent' | 'failed' | 'completed' | null;
  opening_version?: number | null;
  opening_attempted_at?: string | null;
  opening_expires_at?: string | null;
  resend_after?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface UserCreateRequest {
  email: string;
  username: string;
  nickname?: string | null;
  role: 'admin' | 'user';
  is_active: boolean;
}

export interface UserUpdateRequest {
  username?: string;
  nickname?: string | null;
  email?: string;
  expected_updated_at?: string;
  role?: 'admin' | 'user';
  is_active?: boolean;
}

export interface PasswordResetRequest {
  username: string;
  email: string;
  version: number;
}

export type PasswordResetResponse = UserAdminItem;
