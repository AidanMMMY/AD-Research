import { useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useAuthStore } from '@/stores/auth';

export function usePasswordCompletion() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const session = useAuthStore(s => s.session);
  return useCallback(() => {
    const auth = useAuthStore.getState();
    if (auth.session !== session || auth.token !== localStorage.getItem('token')) return;
    // SessionRoot remounts BrowserRouter on logout. Replace the history entry
    // first so neither a reset proof nor the protected form can be restored.
    navigate('/change-password/success', { replace:true, state:{ passwordChanged:true } });
    auth.clearSession();
    client.clear();
  }, [client, navigate, session]);
}
