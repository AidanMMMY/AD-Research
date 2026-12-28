import { useCallback, useEffect, useId, useRef, useState } from 'react';
import client from '@/api/client';
import { Link, useLocation } from 'react-router-dom';
import { releaseHistory, releaseNotes, type ReleaseEdition } from './releaseNotes';
import './release-updates.css';

function Entries({ edition, dismiss }: { edition: ReleaseEdition; dismiss: () => void }) {
  const { pathname } = useLocation();
  return <div className="release-updates__items">
    {edition.items.map(item => (
      <Link key={item.to} to={item.to}
        reloadDocument={pathname === item.to.split('?')[0] && item.to.includes('?')}
        onClick={dismiss}>
        <strong>{item.title}</strong>
        <span>{item.description}</span>
        <b>{item.action} →</b>
      </Link>
    ))}
  </div>;
}

function History({ dismiss, initial }: { dismiss: () => void; initial: boolean }) {
  const [expanded, setExpanded] = useState(initial);
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  return <div className="release-updates__history">
    <button type="button" ref={button} aria-expanded={expanded} aria-controls={id}
      onClick={() => {
        setExpanded(!expanded);
        if (!expanded) requestAnimationFrame(() => {
          const panel = button.current?.closest('.release-updates__panel');
          if (panel && button.current) {
            panel.scrollTop += button.current.getBoundingClientRect().top -
              panel.getBoundingClientRect().top - (panel.querySelector('div')?.offsetHeight ?? 48);
          }
        });
      }}>
      {expanded ? '收起历史更新' : '查看历史更新'} · {releaseHistory.length} 期
      <span aria-hidden="true">{expanded ? '↑' : '↓'}</span>
    </button>
    <ol id={id} hidden={!expanded}>
      {expanded && releaseHistory.map(edition => (
        <li key={edition.id}>
          <div className="release-updates__stamp">
            <time dateTime={edition.date}>{edition.date}</time>
            <span>第 {edition.id.split('.')[1]} 版</span>
          </div>
          <Entries edition={edition} dismiss={dismiss} />
        </li>
      ))}
    </ol>
  </div>;
}

const preferences = '/product-updates/preferences';

function WeeklyMail({ initial }: { initial: boolean }) {
  const [expanded, setExpanded] = useState(initial);
  const [enabled, setEnabled] = useState<boolean>();
  const [failed, setFailed] = useState(false);
  const [pending, setPending] = useState(initial);
  const [attempt, retry] = useState(0);
  const id = useId();

  useEffect(() => {
    if (!expanded) return;
    const controller = new AbortController();

    client.get(preferences, {signal:controller.signal}).then(({data}) => {
      if (typeof data?.enabled !== 'boolean') throw new Error('Missing subscription');
      if (!controller.signal.aborted) setEnabled(data.enabled);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    }).finally(() => {
      if (!controller.signal.aborted) setPending(false);
    });
    return () => controller.abort();
  }, [expanded, attempt]);

  async function toggle() {
    if (pending || enabled == null) return;
    setPending(true);
    try {
      const {data} = await client.put(preferences, {enabled: !enabled});
      if (data?.enabled !== !enabled) throw new Error('Preference not confirmed');
      setEnabled(data.enabled);
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  }

  return <div className="release-updates__mail">
    <button type="button" aria-expanded={expanded} aria-controls={id}
      disabled={pending} onClick={() => { setPending(!expanded); setFailed(false); setExpanded(!expanded); }}>功能周报 · 邮件偏好 {expanded ? '↑' : '↓'}</button>
    <div id={id} hidden={!expanded}>
      <span role="status">{pending ? '正在核对邮件偏好…' : failed ? '未能确认设置，请重新读取。'
        : enabled ? '已订阅。有新功能时，周五发送至账户邮箱。' : '已停收功能周报。账户安全邮件不受影响。'}</span>
      {!pending && (failed
        ? <button type="button" onClick={() => { setPending(true); setFailed(false); retry(n => n+1); }}>重新读取</button>
        : <button type="button" onClick={() => void toggle()}>{enabled ? '停收功能周报' : '恢复订阅'}</button>)}
    </div>
  </div>;
}

function hasRead(key: string) {
  try { return localStorage.getItem(key) === '1'; }
  catch { return false; }
}

export default function ReleaseUpdates({ accountId }: { accountId: number }) {
  const panel = useRef<HTMLElement>(null);
  const key = `alloy:updates:${accountId}:${releaseNotes.id}`;
  const [readKey, setReadKey] = useState(() => hasRead(key) ? key : null);
  const location = useLocation();
  // The tutorial landing page avoids the first-visit dashboard tour over email links.
  const [entry] = useState(() => location.pathname === '/learning'
    ? new URLSearchParams(location.search).get('updates') : null);
  const [open, setOpen] = useState(entry === 'email' || entry === 'all');
  const trigger = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const unread = readKey !== key && !open;

  useEffect(() => {
    const sync = () => setReadKey(hasRead(key) ? key : null);
    const changed = (e: StorageEvent) => {
      if (!e.key || e.key === key) sync();
    };
    sync();
    window.addEventListener('storage', changed);
    return () => window.removeEventListener('storage', changed);
  }, [key]);

  const close = useCallback(() => {
    setReadKey(key);
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }, [key]);

  function toggle() {
    if (open) return close();
    setOpen(true);
    setReadKey(key);
  }

  useEffect(() => {
    if (!open) return;
    try { localStorage.setItem(key, '1'); } catch { /* In-memory read state only. */ }
    if (panel.current) panel.current.scrollTop = 0;
    // WebKit may focus the enclosing <main> between pointerdown and click.
    // Keep a pressed link mounted until the browser dispatches its click.
    let pressingInside = false;
    const release = () => { pressingInside = false; };
    const dismiss = () => { setReadKey(key); setOpen(false); };
    const pointer = (event: PointerEvent) => {
      pressingInside = !!root.current?.contains(event.target as Node);
      if (!pressingInside) dismiss();
    };
    const outside = (event: FocusEvent) => {
      if (pressingInside) return;
      if (!root.current?.contains(event.target as Node)) dismiss();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    document.addEventListener('pointerdown', pointer);
    document.addEventListener('pointerup', release, true);
    document.addEventListener('pointercancel', release, true);
    document.addEventListener('focusin', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', pointer);
      document.removeEventListener('pointerup', release, true);
      document.removeEventListener('pointercancel', release, true);
      document.removeEventListener('focusin', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open, key, close]);

  return <div ref={root} className="release-updates">
    <button ref={trigger} type="button" onClick={toggle} className="release-updates__trigger"
      aria-label={unread ? '更新摘要，有未读' : '更新摘要'} aria-expanded={open} aria-controls={panelId}>
      {unread && <span className="release-updates__dot" aria-hidden="true" />}
      <span><span className="release-updates__prefix">更新</span>摘要</span>
    </button>
    <section ref={panel} hidden={!open} id={panelId} aria-label="本次更新" className="release-updates__panel">
      <div className="release-updates__heading">
        <strong>更新摘要</strong>
        <time dateTime={releaseNotes.date}>{releaseNotes.date}</time>
        <button type="button" onClick={close}>收起 ↑</button>
      </div>
      {open && entry === 'email' && <WeeklyMail key={accountId} initial />}
      <Entries edition={releaseNotes} dismiss={() => setOpen(false)} />
      {open && entry !== 'email' && <WeeklyMail key={accountId} initial={false} />}
      {open && releaseHistory.length > 0 && <History initial={entry === 'all'} dismiss={() => setOpen(false)} />}
    </section>
  </div>;
}
