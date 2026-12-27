import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';
import type { FlowSignal } from '@/api/fundFlow';
import type { LhbRecord } from '@/api/microstructure';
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

const comparisons = {
  no_disclosure: '站内缺同日披露',
  no_daily_amount: '缺单日金额',
  conflicting_daily: '单日披露冲突',
  same_amount: '单日金额相符',
  different_amount: '与单日金额不符',
};

export function SignalEvidence({row}: {row: Pick<FlowSignal, 'lhb_net_buy' | 'lhb_evidence'>}) {
  if (row.lhb_net_buy == null) return null;
  const status = row.lhb_evidence;
  return <span className="capital-evidence" data-caution={status !== 'same_amount'}>
    {status ? comparisons[status] : '尚未核对'}
  </span>;
}

export function DisclosureEvidence({row}: {row: Pick<LhbRecord, 'net_buy_pct' | 'net_amount_check'>}) {
  const pct = row.net_buy_pct;
  const check = row.net_amount_check;
  return <>
    {pct != null && Number.isFinite(pct) && <span className="capital-evidence tabular-nums">
      占成交 {pct !== 0 && Math.abs(pct) < 0.01 ? pct.toFixed(4) : pct.toFixed(2)}%
    </span>}
    {check && check !== 'matched' && <span className="capital-evidence" data-caution="true">
      {check === 'mismatch' ? '买卖差额不符' : '买卖分项待核'}
    </span>}
  </>;
}
