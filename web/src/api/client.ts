import axios, { type InternalAxiosRequestConfig } from 'axios';

const baseURL = import.meta.env.VITE_API_BASE_URL || '/api/v1';
const client = axios.create({
  baseURL,
  timeout: 30000,
  headers: { 'Content-Type': 'application/json' },
  paramsSerializer: { indexes: null },
});

type Request = InternalAxiosRequestConfig & { _retry?: boolean; _access?: string | null };
const access = () => localStorage.getItem('token');

// Capture the identity before logout clears storage, even for already queued requests.
client.interceptors.request.use((config: Request) => {
  config._access = access();
  if (config._access) config.headers.Authorization = `Bearer ${config._access}`;
  return config;
}, undefined, { synchronous: true });

let refreshing: { token: string; pending: Promise<string> } | undefined;
async function refresh(previous: string, refreshToken: string) {
  const { data } = await axios.post(`${baseURL}/auth/refresh`,
    { refresh_token: refreshToken }, { timeout: 30000 });
  const { useAuthStore } = await import('@/stores/auth');
  if (access() !== previous || localStorage.getItem('refresh_token') !== refreshToken) {
    throw new axios.CanceledError('Session changed');
  }
  if (!data.access_token) throw new Error('Missing access token');
  const next = data.refresh_token || refreshToken;
  localStorage.setItem('token', data.access_token);
  localStorage.setItem('refresh_token', next);
  useAuthStore.setState({ token: data.access_token, refreshToken: next });
  return data.access_token as string;
}

client.interceptors.response.use(
  (response) => response,
  async (error) => {
    const req = error.config as Request | undefined;
    if (!req || error.response?.status !== 401 || !req._access ||
        /\/auth\/(login|logout|refresh)$/.test(req.url || '')) throw error;
    const previous = req._access;
    if (access() !== previous) throw new axios.CanceledError('Session changed');
    const refreshToken = localStorage.getItem('refresh_token');
    if (refreshToken && !req._retry) {
      if (!refreshing || refreshing.token !== previous) {
        const pending = refresh(previous, refreshToken).finally(() => {
          if (refreshing?.token === previous) refreshing = undefined;
        });
        refreshing = { token: previous, pending };
      }
      try {
        const updated = await refreshing.pending;
        if (updated !== access()) throw new axios.CanceledError('Session changed');
        req._retry = true;
        return client(req);
      } catch (failure) {
        if (!axios.isAxiosError(failure) || ![401, 403].includes(failure.response?.status ?? 0)) throw failure;
      }
    }
    const { useAuthStore } = await import('@/stores/auth');
    if (access() === previous) useAuthStore.getState().clearSession();
    throw error;
  }
);

export default client;
