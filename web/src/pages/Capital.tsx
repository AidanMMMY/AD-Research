import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';
import './capital.css';

export function sessionDate(raw: string | null) {
  return raw && dayjs(raw).format('YYYY-MM-DD') === raw ? raw : undefined;
}

export function capitalPath(target: 'fund-flow' | 'sector-rotation' | 'microstructure',
  date?: string, tab?: string, code?: string) {
  const params = new URLSearchParams();
  if (tab) params.set('tab',tab);
  if (date) params.set('date',date);
  if (code) params.set('code',code);
  return '/' + target + (params.size ? '?' + params : '');
}

export function CapitalHeader({title, children, actions}: {
  title: string; children?: ReactNode; actions?: ReactNode
}) {
  return <header className="capital-heading">
    <div><h1>{title}</h1>{children && <div className="capital-caption">{children}</div>}</div>
    <div className="capital-actions">{actions}</div>
  </header>;
}

export function CapitalLink({to,children}: {to:string; children:ReactNode}) {
  return <Link className="capital-link" to={to}>{children} <span aria-hidden>→</span></Link>;
}

export function CapitalSwitch({items,active,select,label}: {
  items: readonly (readonly [string,string])[]; active:string; select:(key:string)=>void; label:string
}) {
  return <div className="capital-switch" role="group" aria-label={label}>
    {items.map(([key,name]) => <button key={key} type="button" aria-pressed={active===key}
      onClick={() => select(key)}>{name}</button>)}
  </div>;
}
