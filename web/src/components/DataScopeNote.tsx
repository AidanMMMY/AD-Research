import type { ReactNode } from 'react';
import './data-scope-note.css';

// Keep the consequence visible. Only the method and next steps need disclosure.
export default function DataScopeNote({label, impact, caution = false, children}: {
  label: string;
  impact: string;
  caution?: boolean;
  children: ReactNode;
}) {
  return <details className="data-scope-note" data-caution={caution}>
    <summary>
      <strong>{label}</strong>{' '}{impact}
      <span>查看处理方式</span>
    </summary>
    <div>{children}</div>
  </details>;
}
