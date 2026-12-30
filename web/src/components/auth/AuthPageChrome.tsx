import { BRAND_SLOGAN } from '../../brand';
import LoginTide from './LoginTide';
import type { ReactNode } from 'react';
import AlloyMark from '../AlloyMark';
import AlloyOrbit from '../AlloyOrbit';

interface AuthPageChromeProps {
  animated?: boolean;
  title: string;
  subtitle: ReactNode;
  children: ReactNode;
  hint?: ReactNode;
  marketClocks?: ReactNode;
  status?: ReactNode;
}

export default function AuthPageChrome({
  animated, title, subtitle, children, hint, marketClocks, status,
}: AuthPageChromeProps) {
  return (
    <main className={animated ? 'login-page login-animated' : 'login-page'}>
      {animated && <LoginTide />}
      <div className="login-spread">
        <div className="login-brand-panel">
          <div className="login-brand-logo"><AlloyMark />AlloyResearch</div>
          <div className="login-cover">
            <AlloyOrbit entrance={animated ? 'auth' : undefined} />
            <p>{BRAND_SLOGAN[0]}<span>{BRAND_SLOGAN[1]}</span></p>
          </div>
          {marketClocks ?? <span>多市场行情 · 策略回测 · AI 研报</span>}
        </div>
        <section className="login-form-panel">
          <h1 className="login-form-title">{title}</h1>
          <div className="login-form-subtitle">{subtitle}</div>
          <div className="login-form">{children}</div>
          {hint && <div className="login-form-hint">{hint}</div>}
          {status}
        </section>
      </div>
      <footer className="login-disclaimer">
        本平台所有数据、信号、AI 输出仅供参考，不构成投资建议。使用即表示同意。
      </footer>
    </main>
  );
}
