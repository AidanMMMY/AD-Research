import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import AuthPageChrome from '@/components/auth/AuthPageChrome';

export default function PasswordChanged() {
  const { state } = useLocation();
  const navigate = useNavigate();
  if (!state?.passwordChanged) return <Navigate to="/login" replace />;
  return <AuthPageChrome animated title="密码修改成功" subtitle="新密码已生效，所有设备上的旧登录会话已失效。">
    <div className="register-success" role="status">
      <div className="register-success-badge" aria-hidden="true">✓</div>
      <p className="register-success-text">请使用新密码重新登录。</p>
    </div>
    <button type="button" className="login-submit" onClick={() => navigate('/login', {replace:true})}>重新登录</button>
  </AuthPageChrome>;
}
