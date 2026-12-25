import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button, Checkbox, Pagination, Segmented, Select, Table, Alert, Spin } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import client from '@/api/client';
import { useAuthStore } from '@/stores/auth';
import './styles.css';

interface Totals { views:number; actions:number }
interface Person extends Totals {
  id:number; username:string; name:string; role:string; enabled:boolean;
  days:number; minutes:number; logins:number; failures:number; last:string|null;
}
interface Count extends Totals { label:string; users:number }
interface Summary {
  as_of:string; first:string|null; today:number; week:number; month:number;
  active:number; returning:number; enabled:number;
  people:Person[]; areas:(Count & {minutes:number})[]; trend:Count[];
}
interface Entries {
  total:number; page_size:number;
  items:{id:number; at:string; username:string; event:string; area:string; status:string}[];
}

const labels:Record<string,string> = {
  view:'浏览页面', engaged:'有效互动', favorite_add:'加入自选', favorite_remove:'移出自选',
  note_generated:'生成研究笔记', note_deleted:'删除研究笔记', login:'登录成功',
  signup:'注册账号', login_failed:'登录失败', login_blocked:'登录受阻',
  logout:'退出登录', password_reset:'重设密码', password_changed:'修改密码',
};
const stamp = (date:string|null) => date ? new Date(date).toLocaleString('zh-CN', {
  timeZone:'Asia/Shanghai', month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,
}) : '—';
const kinds = ['全部活动','登录与安全','研究操作','页面互动','管理审计'].map((label,i) =>
  ({label,value:['all','auth','actions','views','audit'][i]}));

function Trend({data}:{data:Summary}) {
  const [date,pick] = useState('');
  const peak = Math.max(0,...data.trend.map(d => d.users));
  const first = data.first && new Date(Date.parse(data.first)+8*3600000).toISOString().slice(0,10);
  const selected = data.trend.find(d => d.label === date) ?? data.trend[data.trend.length-1];
  const desc = (d:Count) => d.label.slice(5)+' · '+(!first || d.label < first ? '暂无记录' :
    d.users+' 人活跃 · '+d.views+' 浏览 · '+d.actions+' 操作');
  return <div className="ua-split">
    <section>
      <div className="ua-line"><h2>每日活跃</h2><small>{desc(selected)}</small></div>
      <div className="ua-bars" aria-label="每日活跃人数">
        {data.trend.map(d => <button type="button" key={d.label} aria-label={desc(d)}
          aria-pressed={d === selected} onFocus={() => pick(d.label)} onClick={() => pick(d.label)}
          onMouseEnter={() => pick(d.label)}>
          {first && d.label >= first && <span style={{height:(100*d.users/Math.max(1,peak))+'%'}} />}
        </button>)}
      </div>
      <div className="ua-line"><small>{data.trend[0].label}</small><small>峰值 {peak} 人</small><small>{data.trend[data.trend.length-1].label}</small></div>
    </section>
    <section>
      <h2>模块使用</h2>
      <div className="ua-areas">
        <small>模块</small><small>活跃人数</small><small>互动分钟</small><small>浏览</small><small>操作</small>
        {[...data.areas].sort((a,b) => b.users-a.users || b.minutes-a.minutes).map(a =>
          <div key={a.label}><span>{a.label}</span><b>{a.users}</b><span>{a.minutes}</span><span>{a.views}</span><span>{a.actions}</span></div>)}
      </div>
      {!data.areas.length && <p>暂无浏览和互动记录</p>}
    </section>
  </div>;
}

export default function UserActivity() {
  const session = useAuthStore(s => s.session);
  const actor = useAuthStore(s => s.user?.id);
  const [days,setDays] = useState(30);
  const [admins,setAdmins] = useState(false);
  const [kind,setKind] = useState('all');
  const [target,setTarget] = useState<number>();
  const [page,setPage] = useState(1);
  const section = useRef<HTMLElement>(null);
  const params = {days,include_admin:admins};
  const key = ['admin-activity',actor,session,params];
  const summary = useQuery({
    queryKey:key, gcTime:0, retry: false,
    queryFn:async ({signal}) => (await client.get<Summary>('/admin/activity',{params,signal})).data,
  });
  const logs = useQuery({
    queryKey:[...key,kind,target,page], gcTime:0, retry:false,
    queryFn:async ({signal}) => (await client.get<Entries>('/admin/activity/logs',{
      params:{...params,kind,page,user_id:target},signal,
    })).data,
  });
  const data = summary.data;
  const filter = (id?:number) => { setTarget(id); setPage(1); };
  const audit = kind === 'audit';
  const numeric = (name:keyof Pick<Person,'days'|'minutes'|'views'|'actions'|'logins'|'failures'>,title:string) =>
    ({title,dataIndex:name,width:98,align:'right' as const,sorter:(a:Person,b:Person) => a[name]-b[name]});
  return <div className="ua">
    <header className="ua-line">
      <div><h1>用户活跃与日志</h1><small>北京时间 · {data ? stamp(data.as_of)+' 更新' : '按自然日统计'}</small></div>
      <div className="ua-controls">
        <Checkbox checked={admins} onChange={e => {setAdmins(e.target.checked);filter();}}>含管理员</Checkbox>
        <Segmented value={days} options={[7,30,90].map(value => ({label:value+' 天',value}))}
          onChange={v => {setDays(Number(v)); setPage(1);}} />
        <Button aria-label="刷新数据" icon={<ReloadOutlined />} loading={summary.isFetching || logs.isFetching}
          onClick={() => {void summary.refetch(); void logs.refetch();}} />
      </div>
    </header>
    {summary.isPending && <Spin />}
    {summary.isError && <Alert type="error" message="活跃统计读取失败，请刷新重试" />}
    {data && <>
      <div className="ua-metrics">
        {([['今日活跃',data.today],['近 7 天活跃',data.week],['近 30 天活跃',data.month],
          ['期间研究操作',data.people.reduce((n,p) => n+p.actions,0)],['期间回访',data.returning],['当前启用账号',data.enabled]] as const)
          .map(([label,n]) => <div key={label}><small>{label}</small><strong>{n}</strong></div>)}
      </div>
      <p>{data.first ? '最早可见活动 '+stamp(data.first)+'，仅统计已记录的样本。' : '当前范围尚无活动记录。'}
      活跃按互动或研究操作去重，单纯登录和浏览不计入。回访指期间至少两天活跃。</p>
      {data.trend.length > 0 && <Trend data={data} />}
      <section>
        <div className="ua-line"><h2>账号明细 <small>近 {days} 天 · {data.active} 人活跃</small></h2><small>点选账号查看日志</small></div>
        <Table<Person> size="small" rowKey="id" scroll={{x:940}} pagination={data.people.length > 15 ? {pageSize:15,showSizeChanger:false} : false}
          dataSource={data.people} locale={{emptyText:'当前范围没有账号'}} columns={[
            {title:'用户',fixed:'left',width:146,render:(_,p) => <button type="button" className="ua-person"
              onClick={() => {filter(p.id);section.current?.scrollIntoView({block:'start'});}}>
              {p.name}{p.enabled ? '' : ' · 停用'}{p.name !== p.username && <small>{p.username}</small>}</button>},
            numeric('days','活跃天'), numeric('minutes','互动分钟'), numeric('views','浏览'),
            numeric('actions','操作'), numeric('logins','登录'),numeric('failures','失败/拒绝'),
            {title:'最后活跃',dataIndex:'last',render:stamp,defaultSortOrder:'descend',
              sorter:(a,b) => (a.last || '').localeCompare(b.last || '')},
          ]} />
        <p>互动分钟指有前台操作的采样分钟，非在线时长。浏览按模块每 10 秒去重。研究操作含自选增删和研究笔记生成、删除。</p>
      </section>
    </>}
    <section ref={section}>
      <div className="ua-line">
        <h2>事件日志 <small>{logs.data ? logs.data.total+' 条' : ''}</small></h2>
        <div className="ua-controls">
          <Select aria-label="事件类别" value={kind} options={kinds} onChange={v => {setKind(v);setPage(1);}} />
          <Select aria-label="筛选账号" showSearch optionFilterProp="label" allowClear placeholder={audit ? '全部目标账号' : '全部账号'}
            value={target} onChange={filter} options={data?.people.map(p => ({value:p.id,label:p.username}))} />
        </div>
      </div>
      <p>{audit ? '审计按被操作账号筛选，保留管理员身份。邮件提交不代表送达。' :
        '活动记录保留 90 天。未识别账号不记录输入的登录名。管理审计单独查看。'}</p>
      {logs.isError ? <Alert type="error" message="日志读取失败，请刷新重试" /> :
        logs.isPending ? <Spin /> :
        !logs.data?.items.length ? <p>未找到符合条件的记录</p> :
        <div className="ua-history">
          <div className="ua-legend"><span>时间</span><span>{audit ? '操作人' : '账号'}</span><span>事件</span><span>{audit ? '目标账号' : '模块'}</span></div>
          {logs.data.items.map(item => <div key={item.id}>
            <time dateTime={item.at}>{stamp(item.at)}</time>
            <span>{item.username}</span>
            <span>{labels[item.event] || item.event}{item.status && <small> · {item.status}</small>}</span>
            <span>{audit && '→ '}{item.area}</span>
          </div>)}
        </div>}
      {logs.data && <Pagination size="small" hideOnSinglePage current={page} total={logs.data.total}
        pageSize={logs.data.page_size} showSizeChanger={false} onChange={setPage} />}
    </section>
  </div>;
}
