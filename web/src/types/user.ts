export interface UserAdminItem {
  id: number;
  username: string;
  role: 'admin' | 'user';
  is_active: boolean;
  must_change_password?: boolean;
  email?: string | null;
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
  role: 'admin' | 'user';
  is_active: boolean;
}

export interface UserUpdateRequest {
  role?: 'admin' | 'user';
  is_active?: boolean;
}

export interface PasswordResetRequest {
  /** Optional — omitted means the server generates a random password */
  new_password?: string;
}

export interface PasswordResetResponse {
  message: string;
  /** One-time plaintext password, only present in the reset response */
  initial_password?: string | null;
}
