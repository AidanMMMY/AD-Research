import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, Space, Tour, type TourProps } from 'antd';
import { useOnboardingStore } from '@/stores/onboarding';
import { useSettingsStore } from '@/stores/settings';
import { useOnboardingSteps } from '@/hooks/useOnboardingSteps';
import { useFocusRestore } from '@/hooks/useFocusRestore';

// Keep the existing per-account acknowledgement. Browsing never opens a tour.
export function FirstVisitHint({accountId}: {accountId:number}) {
  const key = `ad:onboarding:${accountId}:shown`;
  const [visible] = useState(() => {
    try { return localStorage.getItem(key) !== '1'; }
    catch { return false; }
  });
  useEffect(() => {
    if (visible) {
      try { localStorage.setItem(key, '1'); } catch { /* Storage may be disabled. */ }
    }
  }, [key, visible]);
  return visible ? <p className="ad-text-small ad-mb-3" style={{color:'var(--text-secondary)'}}>
    初次使用？搜索你关注的公司名称或代码，打开标的详情看行情。
  </p> : null;
}

export default function OnboardingTour() {
  const navigate = useNavigate();
  const { reopen, setCompleted, triggerReopen, clearReopen } =
    useOnboardingStore();
  const { mode, setMode } = useSettingsStore();
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState(0);
  const STEPS = useOnboardingSteps();

  useFocusRestore(open);

  useEffect(() => {
    if (!reopen) return;
    setCurrent(0);
    setOpen(true);
    clearReopen();
  }, [reopen, clearReopen]);

  const close = useCallback(() => {
    setOpen(false);
    setCompleted(true);
  }, [setCompleted]);

  const tourSteps: TourProps['steps'] = useMemo(
    () =>
      STEPS.map((s, idx) => ({
        title: (
          <Space style={{ width: '100%', justifyContent: 'space-between' }}>
            <Space>
              <span className="onboarding-tour__step-icon">{s.icon}</span>
              <span>{`第 ${idx + 1} 步 / 共 ${STEPS.length} 步`}</span>
            </Space>
            {/* WCAG 2.4.1 (Bypass Blocks): "Skip Tour" link gives users a
                one-click exit at every step, not just the last. Visually
                unobtrusive (link, not button) so it doesn't compete with
                the primary "Next / Finish" CTA. */}
            <Button
              type="link"
              size="small"
              className="onboarding-tour__skip"
              onClick={close}
            >
              跳过引导
            </Button>
          </Space>
        ),
        description: (
          <div>
            <div className="onboarding-tour__title">{s.title}</div>
            <div className="onboarding-tour__desc">{s.description}</div>
            <Button type="link" size="small" className="onboarding-tour__go"
              onClick={() => { close(); navigate(s.path); }}>
              {s.action} →
            </Button>
          </div>
        ),
        target: open ? s.target() : null,
        style: { maxWidth: "calc(100vw - 24px)" },
      })),
    [STEPS, close, navigate, open]
  );

  return (
    <>
      <Tour
        open={open}
        onClose={close}
        onFinish={close}
        current={current}
        onChange={setCurrent}
        steps={tourSteps}
        indicatorsRender={(currentStep, total) => (
          <span className="onboarding-tour__indicator">
            {currentStep + 1} / {total}
          </span>
        )}
      />

      {/* Hidden helper: re-open the tour from the user menu — called via
          window.dispatchEvent('ad-research:reopen-onboarding'). This avoids
          wiring extra props through AppLayout. */}
      <ReopenListener triggerReopen={triggerReopen} />

      {/* Hidden helper: switch mode from any component via custom event. */}
      <ModeListener mode={mode} setMode={setMode} />
    </>
  );
}

/**
 * Listen for a global "reopen onboarding" event so AppLayout can dispatch
 * without prop-drilling the trigger function through the React tree.
 */
function ReopenListener({ triggerReopen }: { triggerReopen: () => void }) {
  useEffect(() => {
    const handler = () => triggerReopen();
    window.addEventListener('ad-research:reopen-onboarding', handler);
    return () => window.removeEventListener('ad-research:reopen-onboarding', handler);
  }, [triggerReopen]);
  return null;
}

function ModeListener({
  mode,
  setMode,
}: {
  mode: 'novice' | 'pro';
  setMode: (m: 'novice' | 'pro') => void;
}) {
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent<{ mode: 'novice' | 'pro' }>).detail;
      if (detail?.mode) setMode(detail.mode);
    };
    window.addEventListener('ad-research:set-help-mode', handler);
    return () => window.removeEventListener('ad-research:set-help-mode', handler);
  }, [setMode]);
  // Keep mode in a data attribute for any CSS hooks; harmless.
  useEffect(() => {
    document.documentElement.dataset.helpMode = mode;
  }, [mode]);
  return null;
}