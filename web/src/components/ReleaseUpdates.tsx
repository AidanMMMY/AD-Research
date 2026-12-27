import { useEffect, useId, useRef, useState } from 'react';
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

function History({ dismiss }: { dismiss: () => void }) {
  const [expanded, setExpanded] = useState(false);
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

function hasRead(key: string) {
  try { return localStorage.getItem(key) === '1'; }
  catch { return false; }
}

export default function ReleaseUpdates({ accountId }: { accountId: number }) {
  const panel = useRef<HTMLElement>(null);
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
    if (panel.current) panel.current.scrollTop = 0;
    // WebKit may focus the enclosing <main> between pointerdown and click.
    // Keep a pressed link mounted until the browser dispatches its click.
    let pressingInside = false;
    const release = () => { pressingInside = false; };
    const pointer = (event: PointerEvent) => {
      pressingInside = !!root.current?.contains(event.target as Node);
      if (!pressingInside) setOpen(false);
    };
    const outside = (event: FocusEvent) => {
      if (pressingInside) return;
      if (!root.current?.contains(event.target as Node)) setOpen(false);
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
  }, [open]);

  return <div ref={root} className="release-updates">
    <button ref={trigger} type="button" onClick={toggle} className="release-updates__trigger"
      aria-label={unread ? '最近更新，有未读' : '最近更新'} aria-expanded={open} aria-controls={panelId}>
      {unread && <span className="release-updates__dot" aria-hidden="true" />}
      <span><span className="release-updates__prefix">最近</span>更新</span>
    </button>
    <section ref={panel} hidden={!open} id={panelId} aria-label="本次更新" className="release-updates__panel">
      <div className="release-updates__heading">
        <strong>最近更新</strong>
        <time dateTime={releaseNotes.date}>{releaseNotes.date}</time>
        <button type="button" onClick={close}>收起 ↑</button>
      </div>
      <Entries edition={releaseNotes} dismiss={() => setOpen(false)} />
      {open && releaseHistory.length > 0 && <History dismiss={() => setOpen(false)} />}
    </section>
  </div>;
}
