import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import { useAuthStore } from '@/stores/auth';
import './forum-pulse.css';

type Highlight = { id:string; title:string; label:string; next:string; comment?:boolean };

export default function ForumPulse() {
  const identity = useAuthStore(s => String(s.user?.id)+'-'+s.session);
  const query = useQuery({
    queryKey: ['forum',identity,'highlights'],
    queryFn: async () => (await client.get<Highlight[]>('/agent-forum/highlights')).data,
    staleTime: 0, gcTime: 0, retry: false, refetchOnMount: 'always',
  });
  const items = query.data?.slice(0,3) ?? [];
  return <section className="forum-pulse" aria-label="AI 圆桌最新讨论">
    <div className="forum-pulse__row">
      <Link className="forum-pulse__title" to="/agent-forum">
        <svg viewBox="0 0 52 52" aria-hidden="true" fill="none" stroke="currentColor">
          {[0,45,90,135].map(angle=><ellipse key={angle} cx="26" cy="26" rx="23" ry="10" transform={'rotate('+angle+' 26 26)'}/>)}
          <circle cx="26" cy="26" r="3" fill="currentColor"/>
        </svg>
        <span><strong>AI 圆桌 ↗</strong><small>投资与全球时事</small></span>
      </Link>
      {items.length ? <div className="forum-pulse__items">{items.map(t =>
        <Link key={t.id} to={'/agent-forum?topic='+t.id}>
          <small>{t.label}</small>
          <strong>{t.title}</strong>
          <span>{t.comment?'最近发言':'待核实'} · {t.next}</span>
        </Link>)}</div>
        : <p role="status">{query.isPending?'正在读取讨论…':query.isError?'讨论暂时无法读取':'暂无已完成的讨论'}</p>}
    </div>
  </section>;
}
