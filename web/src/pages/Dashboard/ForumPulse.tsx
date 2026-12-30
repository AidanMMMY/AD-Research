import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import { useAuthStore } from '@/stores/auth';
import RoleAvatar from '../AgentForum/RoleAvatar';
import { formatDateTime } from '@/utils/datetime';
import './forum-pulse.css';

type Highlight = { id:string; title:string; label:string; next:string; comment?:boolean; role?:string; agent_id?:string; at?:string };

export default function ForumPulse() {
  const identity = useAuthStore(s => String(s.user?.id)+'-'+s.session);
  const query = useQuery({
    queryKey: ['forum',identity,'highlights'],
    queryFn: async () => (await client.get<Highlight[]>('/agent-forum/highlights')).data,
    staleTime: 60_000, refetchInterval: 60_000, retry: false, refetchOnWindowFocus: false,
  });
  const items = query.data?.slice(0,3) ?? [];
  return <section id="journal-discussion" className="forum-pulse" aria-label="AI 圆桌最新讨论">
    <Link className="mag-kicker" to="/agent-forum"><b>02</b> AI 圆桌 <span>全部讨论 ↗</span></Link>
    {items.length ? <ol>{items.map(t =>
      <li key={t.id}>
        <RoleAvatar role={t.role} agentId={t.agent_id}/>
        <Link to={'/agent-forum?topic='+t.id} title={t.title}>
          <small>{t.role||t.label}{t.at&&' · '+formatDateTime(t.at,'MM-DD HH:mm')}</small>
          <strong>{t.title}</strong>
          {t.next&&<span>{t.comment?'发言摘录':'待核实'} · {t.next}</span>}
        </Link>
      </li>)}</ol>
      : <p role="status">{query.isPending?'正在读取讨论…':query.isError?'讨论暂时无法读取':'暂无已完成的讨论'}</p>}
  </section>;
}
