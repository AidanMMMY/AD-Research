import { returnPath } from '@/utils/returnPath';
import { useState, useEffect } from 'react';
import { Link, Navigate, useNavigate, useLocation } from 'react-router-dom';
import { message } from 'antd';
import { AxiosError } from 'axios';
import { UserOutlined, LockOutlined } from '@ant-design/icons';
import { useAuthStore } from '@/stores/auth';
import AuthPageChrome from '@/components/auth/AuthPageChrome';
import { getMarketClocks } from '@/utils/marketSessions';

// Shape of the public /health readiness payload (see app/main.py
// ``health_check``: db/redis are "ok" or "error: <detail>" strings and the
// endpoint always answers HTTP 200, even when a component is degraded).
interface HealthReport {
  db: string;
  redis: string;
  account_features?: { registration: boolean; password_reset: boolean };
}

export default function Login() {
  const navigate = useNavigate();
  const destination = returnPath(useLocation().state);
  const { login, isAuthenticated } = useAuthStore();
  const [loading, setLoading] = useState(false);
  const [form, setForm] = useState({ username: '', password: '' });
  const [health, setHealth] = useState<HealthReport | null>(null);
  // 晨昏线观测台时钟（2026-10-25）：纯前端 Intl 计算，30s 一跳。
  const [clock, setClock] = useState(() => new Date());
  useEffect(() => {
    const t = window.setInterval(() => setClock(new Date()), 30_000);
    return () => window.clearInterval(t);
  }, []);
  const markets = getMarketClocks(clock);

  const token = localStorage.getItem('token');

  // Fetch the public /health readiness probe once (no token — the login
  // page is pre-auth). On any failure we fall back to static brand copy
  // rather than pretending every data source is fine.
  useEffect(() => {
    let cancelled = false;
    fetch('/health')
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<HealthReport>;
      })
      .then((data) => {
        if (!cancelled) setHealth(data);
      })
      .catch(() => {
        if (!cancelled) setHealth(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSubmit = async () => {
    if (!form.username || !form.password) {
      message.error('请输入用户名或邮箱和密码');
      return;
    }
    setLoading(true);
    try {
      await login(form.username.trim(), form.password);
      message.success('登录成功');
      navigate(destination, { replace: true });
    } catch (err) {
      // Distinguish 401 (bad credentials) from 5xx (server fault).
      // Collapsing both into "用户名密码不正确" hid real bugs in the past
      // (e.g. 2026-07-01 UserResponse missing 'id' -> 500 -> user thought
      // password was wrong). See runbook 20260701 section 4-B.
      const status = (err as AxiosError)?.response?.status;
      const detail = (err as AxiosError<{ detail?: string }>)?.response?.data?.detail;
      // 未完成邮箱验证（自助注册 2026-10-25）：明确指出下一步，而不是笼统的
      // 「登录失败」，验证页里可以重发验证邮件。
      if (status === 403 && detail === 'opening credential unavailable') {
        message.warning('临时密码尚未生效或已过期，请联系管理员重新发送临时密码');
        return;
      }
      if (status === 403 && detail === 'email not verified') {
        message.info('这个账号还没完成邮箱验证，先去验证一下邮箱');
        navigate('/register/verify');
        return;
      }
      if (status === 401) {
        message.error('登录账号或密码错误');
      } else if (status && status >= 500) {
        message.error('服务器错误，请稍后再试');
      } else if (!status) {
        message.error('无法连接到服务器，请检查网络');
      } else {
        message.error(`登录失败（HTTP ${status}）`);
      }
    } finally {
      setLoading(false);
    }
  };

  // Already signed in — declarative redirect instead of calling navigate()
  // during render (render-phase side effect). Placed after all hooks so the
  // hook order stays stable across renders.
  if (isAuthenticated && token) {
    return <Navigate to={destination} replace />;
  }

  return (
    <AuthPageChrome
      animated
      title="欢迎回来"
      subtitle="登录你的投研工作台"
      marketClocks={
        <ul className="login-markets" aria-label="全球市场当地时间">
          {markets.map(m => (
            <li key={m.key}>
              <span>{m.name}</span>
              <time>{m.time}</time>
            </li>
          ))}
        </ul>
      }
      status={health && (
        <div className="login-source-status" aria-live="polite">
          <span>数据库 {health.db === 'ok' ? '正常' : '异常'}</span>
          <span>缓存 {health.redis === 'ok' ? '正常' : '异常'}</span>
        </div>
      )}
      hint={
        <>
          {health?.account_features?.password_reset
            ? <Link to="/forgot-password" className="register-link">忘记密码？</Link>
            : <span>获取账号或重置密码请联系管理员</span>}
          {health?.account_features?.registration && <Link to="/register" className="register-link register-link--accent">创建账号 →</Link>}
        </>
      }
    >
      <div className="login-input-wrapper">
        <UserOutlined className="login-input-icon" />
        {/* a11y: explicit aria-label since the visual placeholder
            is not a sufficient label for screen readers
            (review-a11y-mobile P0-1). */}
        <label htmlFor="login-username" className="ad-sr-only">
          用户名或邮箱
        </label>
        <input
          id="login-username"
          type="text"
          placeholder="用户名或邮箱"
          aria-label="用户名或邮箱"
          aria-required="true"
          value={form.username}
          onChange={(e) => setForm({ ...form, username: e.target.value })}
          onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
          className="login-input"
          // Disable browser + password-manager autofill highlight.
          // The yellow/blue tint is also suppressed in global.css via
          // `:-webkit-autofill`, but these attributes tell the manager
          // not to surface saved credentials here at all. The username
          // and password fields share the same suppress list because
          // saved credentials almost always come as a pair.
          autoComplete="off"
          spellCheck={false}
          autoCorrect="off"
          autoCapitalize="off"
          inputMode="text"
          data-form-type="other"
          data-1p-ignore
          data-bwignore
          data-kp-ignore
          data-lpignore="true"
          data-dashlane-ignore
          name="login-username-no-autofill"
          aria-autocomplete="none"
        />
      </div>

      <div className="login-input-wrapper">
        <LockOutlined className="login-input-icon" />
        {/* a11y: explicit aria-label since visual placeholder is not a
            sufficient label for screen readers
            (review-a11y-mobile P0-1). */}
        <label htmlFor="login-password" className="ad-sr-only">
          密码
        </label>
        <input
          id="login-password"
          type="password"
          placeholder="密码"
          aria-label="密码"
          aria-required="true"
          value={form.password}
          onChange={(e) => setForm({ ...form, password: e.target.value })}
          onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
          className="login-input"
          // `new-password` is the strongest standard signal Chrome 80+
          // honours — it tells the browser this is a brand-new credential
          // (not an existing one it should pre-fill). Combined with
          // `data-form-type="other"` (Dashlane), `data-1p-ignore`,
          // `data-bwignore`, `data-kp-ignore`, `data-lpignore` we cover
          // every major password manager. The autofill background tint
          // is suppressed in global.css regardless.
          autoComplete="new-password"
          spellCheck={false}
          autoCorrect="off"
          autoCapitalize="off"
          data-form-type="other"
          data-1p-ignore
          data-bwignore
          data-kp-ignore
          data-lpignore="true"
          data-dashlane-ignore
          name="login-password-no-autofill"
          aria-autocomplete="none"
        />
      </div>

      <button
        onClick={handleSubmit}
        disabled={loading}
        className={`login-submit${loading ? ' login-submit--loading' : ''}`}
      >
        {loading ? '登录中...' : '登 录'}
      </button>
    </AuthPageChrome>
  );
}
