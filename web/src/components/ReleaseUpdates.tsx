import { useEffect, useId, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { releaseNotes } from './releaseNotes';
import './release-updates.css';

function hasRead(key: string) {
  try { return localStorage.getItem(key) === '1'; }
  catch { return false; }
}

export default function ReleaseUpdates({ accountId }: { accountId: number }) {
  const { pathname } = useLocation();
  const key = `alloy:updates:${accountId}:${releaseNotes.id}`;
  const [readKey, setReadKey] = useState(() => hasRead(key) ? key : null);
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const unread = readKey !== key;

  useEffect(() => {
    const sync = () => setReadKey(hasRead(key) ? key : null);
    const changed = (e: StorageEvent) => {
      if (!e.key || e.key === key) sync();
    };
    sync();
    window.addEventListener('storage', changed);
    return () => window.removeEventListener('storage', changed);
  }, [key]);

  function close() {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }

  function toggle() {
    if (open) return close();
    setOpen(true);
    if (!unread) return;
    setReadKey(key);
    try { localStorage.setItem(key, '1'); }
    catch { /* The current view still works without persistence. */ }
  }

  useEffect(() => {
    if (!open) return;
    const outside = (event: Event) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  return <div ref={root} className="release-updates">
    <button ref={trigger} type="button" onClick={toggle} className="release-updates__trigger"
      aria-label={unread ? '最近更新，有未读' : '最近更新'} aria-expanded={open} aria-controls={panelId}>
      {unread && <span className="release-updates__dot" aria-hidden="true" />}
      <span><span className="release-updates__prefix">最近</span>更新</span>
    </button>
    <section hidden={!open} id={panelId} aria-label="本次更新" className="release-updates__panel">
      <div className="release-updates__heading">
        <strong>最近更新</strong>
        <time dateTime={releaseNotes.date}>{releaseNotes.date}</time>
        <button type="button" onClick={close}>收起 ↑</button>
      </div>
      <div className="release-updates__items">
        {releaseNotes.items.map(item => (
          // The news feed initializes its filters from the URL on mount.
          <Link key={item.to} to={item.to} reloadDocument={pathname === '/news' && item.to.startsWith('/news?')}
            onClick={() => setOpen(false)}>
            <strong>{item.title}</strong>
            <span>{item.description}</span>
            <b>{item.action} →</b>
          </Link>
        ))}
      </div>
    </section>
  </div>;
}
