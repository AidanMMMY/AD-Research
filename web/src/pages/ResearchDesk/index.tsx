import { useLayoutEffect, useState, useRef } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Checkbox, Input, Modal, Segmented, Tag, message } from 'antd';
import { PlusOutlined, CalendarOutlined, LockOutlined, ArrowRightOutlined } from '@ant-design/icons';
import axios from 'axios';
import { deskSelection, relatedPath } from '@/navigation';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { ComputeUpdates } from '@/components/AITransmission/Updates';
import LiquorUpdates from '../CninfoReports/LiquorUpdates';
import { aiDraft, aiReference, trialPath } from '@/components/AITransmission/evidence';
import { commodityDraft, commodityReference, original } from '@/components/commodityEvidence';
import { deskKey, fetchDesk, saveDesk, type Invitation, type Selection, type ResearchCase, type Verdict } from '@/api/researchDesk';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import LoadingBlock from '@/components/LoadingBlock';
import QueryFailure from '@/components/QueryFailure';
import { useAuthStore } from '@/stores/auth';
import { AttachedExcerpt, RecordLinks, RecordText } from './RecordLinks';
import { readExcerpt } from '../FilingChanges/draft';
import { cashReference, cashQuestionPath, questionSource } from '../CninfoReports/liquorEvidence';
import Targets, { Excerpt, outcomes } from './Targets';
import './styles.css';

const verdicts: Record<Verdict, string> = {
  keep: '维持判断', revise: '修正判断', uncertain: '证据不足', close: '结束跟踪',
};
const cashFlowQuestion = {
  thesis: '下一份定期报告中，若营业收入同比增长，经营活动产生的现金流量净额也会同比增加。',
  contrary: '同一报告期、同一合并口径下，营业收入同比增长，经营现金流量净额却持平或减少。',
};
const liquorQuestion = {
  thesis: '白酒三家 · 截至 2026-12-26 的 2025 合并年报对照。待验证假设：该公司销售收现下降可能与回款放慢有关。下一份可比报告若营收稳定、销售收现同比下降且应收增加，将支持这一解释。',
  contrary: '若同口径销售收现恢复、应收未增，而经营付现增加，优先核查采购和税费。核对合同负债和季节性，记录披露日与页码。仅有媒体转述则证据不足。',
};
type Dialog = { kind: 'new'; starter?: typeof cashFlowQuestion; excerpt?: string } | { kind: 'mail' | 'bind' | 'unbind' } | { kind: 'verify'; address: string } | { kind: 'review' | 'invite'; item: ResearchCase; excerpt?:string }
  | { kind: 'reply'; invite: Invitation } | { kind: 'revoke'; id: number };
const title = { bind:'验证提醒邮箱', verify:'输入邮件验证码', unbind:'移除提醒邮箱？', new: '记录一条判断', review: '核对证据', invite: '请好友独立判断',
  reply: '写下你的独立判断', revoke: '结束这次讨论？', mail: '邮件提醒' };

function plusDays(day: string, offset: number) {
  const date = new Date(day + 'T00:00:00Z');
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

function CaseCard({item, view, open}: {item: ResearchCase; view: string; open: (next: Dialog) => void}) {
  const report = item.filing;
  const symbol = encodeURIComponent(item.symbol);
  const latest = item.reviews[0];
  const metal = commodityReference(item.symbol, item.thesis);
  const follow = !item.target && !item.archived;
  const context = deskSelection(item.id, item.symbol, view);
  return <article className="rd-card">
    <header>
      <Link state={{fromList:'/research-desk?case='+item.id}} to={'/instruments/' + symbol + '?tab=evidence'}>{item.symbol}</Link>
      {item.changed && <Tag color="blue">报告更新</Tag>}
      {item.due && <Tag color="gold">到期核对</Tag>}
      <span><CalendarOutlined /> {item.archived ? '已归档' : item.due_on + ' 核对'}</span>
    </header>
    <div className="rd-body" data-archived={item.archived && !latest}>
      <div>
        <small>原始判断 · {item.created_on}</small>
        <RecordText heading symbol={item.symbol} text={metal ? item.thesis.slice(0, -metal.citation.length).trimEnd() : item.thesis} />
        {metal && <small>{metal.citation}</small>}
        {item.target && <Excerpt source={item.target} label="经营目标" />}
        <div className="rd-contrary"><small>什么会改变我的判断</small><p>{item.contrary}</p></div>
        <RecordLinks symbol={item.symbol} text={item.thesis} />
        {metal && <div className="rd-record-links rd-actions">
          {metal.filings.flatMap(f => f.evidence.map(e =>
            <a key={f.id + '/' + e.page} href={original(f, e.page)} target="_blank" rel="noreferrer">
              {f.period} · {e.topic} 第 {e.page} 页 ↗
            </a>))}
          <Link to={metal.link}>回看当期商品研究 →</Link>
        </div>}
      </div>
      {(!item.archived || latest) && <aside>
        {latest ? <div className="rd-last">
          <small>最近核对 · {latest.day} · {verdicts[latest.verdict]}</small>
          {latest.outcome && <Tag color="blue">目标进展 · {outcomes[latest.outcome]}</Tag>}
          <RecordText symbol={item.symbol} text={latest.evidence} />
          {latest.report_title && <small>所引报告 · {latest.report_title}</small>}
          <RecordLinks symbol={item.symbol} text={latest.evidence} />
        </div> : <p>还没有追加核对记录。可记下支持或反驳原判断的证据，资料不足时保留未知。</p>}
        {!item.archived && <>
          <small>{item.target ? '目标披露后的最新报告' : '库内最新定期报告'} · {item.changed ? '待查' : '仅供查阅'}</small>
          {report ? <>
            <strong>{report.title}</strong><small>{report.date} 披露 · {report.date <= item.created_on ?
              '未晚于判断记录日，不能当作事后验证' : '晚于判断记录日，是否可比待核实'}</small>
            <Link to={'/filing-changes?symbol=' + symbol + '&type=' + report.kind + '&current=' + report.id +
              (follow ? '&from_case='+item.id : '')}>核对两期原文 <ArrowRightOutlined /></Link>
          </> : <p>暂无匹配的定期报告，可按自定日期核对。</p>}
          <Link to={relatedPath('/research', '/research-desk', context)}>查研究笔记 <ArrowRightOutlined /></Link>
          <Link to={relatedPath('/scenarios', '/research-desk', context)}>推算隐含预期 <ArrowRightOutlined /></Link>
        </>}
      </aside>}
    </div>
    {follow && cashReference(item.symbol, item.thesis) &&
      <LiquorUpdates item={item} onReview={excerpt => open({kind:'review', item, excerpt})} />}
    {follow && aiReference(item.symbol, item.thesis) &&
      <ComputeUpdates item={item} onReview={excerpt => open({kind:'review', item, excerpt})} />}
    {item.reviews.length > 0 && <details>
      <summary>核对记录 · {item.reviews.length}</summary>
      {item.reviews.map((r,i) => <section key={i}>
        <small>{r.day} · {verdicts[r.verdict]} · 原计划 {r.original_due}</small>
        {r.outcome && <Tag>目标进展 · {outcomes[r.outcome]}</Tag>}
        <RecordText symbol={item.symbol} text={r.evidence} />{i > 0 && <RecordLinks symbol={item.symbol} text={r.evidence} />}{r.citation ? <Excerpt source={r.citation} label="核对原文" /> : r.report_title && <small>依据 · {r.report_title}</small>}
      </section>)}
    </details>}
    {item.shared.map(x => <section key={x.id} className="rd-response">
      <small>与 {x.username} 的讨论 · {x.question}</small><p>{x.answer || '等对方写下独立判断'}</p>
      <Button size="small" onClick={() => open({kind:'revoke',id:x.id})}>撤回分享</Button>
    </section>)}
    {!item.archived && <footer>
      <Button type="primary" onClick={() => open({kind:'review',item})}>核对证据</Button>
      <Button onClick={() => open({kind:'invite',item})}>请好友判断</Button>
      <small><LockOutlined /> {item.shared.length ? '仅分享原始判断' : '仅自己可见'}</small>
    </footer>}
  </article>;
}

function DuePicker({today, review = false}: {today: string; review?: boolean}) {
  const [due, setDue] = useState(plusDays(today, 30));
  return <div className="rd-picker">
    <label htmlFor="rd-due_on">{review ? '下次核对日期' : '核对日期 · 上海时间'}
      <Input type="date" required id="rd-due_on" name="due_on" min={review ? plusDays(today, 1) : today}
        value={due} onChange={e => setDue(e.target.value)} />
    </label>
    <div className="rd-actions">{[7, 30, 90].map(n =>
      <Button key={n} size="small" aria-pressed={due === plusDays(today, n)}
        onClick={() => setDue(plusDays(today, n))}>{n} 天后</Button>)}</div>
  </div>;
}

export default function ResearchDesk() {
  const [params] = useSearchParams();
  const owner = useAuthStore(s => [s.user?.id,s.session].join('/'));
  return <DeskWorkspace owner={owner} key={[owner,params.get('symbol'), params.get('report'), params.get('track'), params.get('question'), params.getAll('aiAsOf'), params.has('metalAsOf') ? params.toString() : ''].join(':')} />;
}

function DeskWorkspace({owner}:{owner:string}) {
  const [params, setParams] = useSearchParams();
  const focused = params.get('case');
  const symbol = focused ? '' : params.get('symbol')?.trim().toUpperCase() ?? '';
  const [search, setSearch] = useState('');
  const [browsing, setBrowsing] = useState(false);
  const detail = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const setTab = (value: string) => {
    setSearch('');
    setParams(value === 'active' ? {} : {view:value}, {replace:true});
  };
  const fromLiquor = params.get('question') === 'liquor-2025' && params.get('track') !== '1'
    ? questionSource(symbol) : undefined;
  const {state} = useLocation();
  const navigate = useNavigate();
  const fromAI = aiDraft(symbol, params);
  const fromMetal = commodityDraft(symbol, params);
  const aiOrigin = fromAI && trialPath(fromAI.day, state?.aiFrom);
  const fixedIssuer = !!fromLiquor || !!fromAI || !!fromMetal;
  const [excerpt] = useState(()=>fixedIssuer || params.get('track') === '1' ? undefined :
    readExcerpt(focused ? params.get('case_code') || '' : symbol, focused, state));
  const [dialog, setDialog] = useState<Dialog | null | undefined>(() => symbol
    ? {kind:'new', excerpt, starter:fromLiquor
      ? {...liquorQuestion,thesis:liquorQuestion.thesis+'\n'+fromLiquor} : fromAI ?? fromMetal} : (focused && excerpt ? undefined : null));
  const [ticker, setTicker] = useState(symbol);
  const [tracking, setTracking] = useState(params.get('track') === '1');
  const [selection, select] = useState<Selection | null>(null);
  const [initialReport, setInitialReport] = useState(Number(params.get('report')) || undefined);
  const [verdict, setVerdict] = useState<Verdict>('uncertain');
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey:[...deskKey,'all',owner], queryFn:fetchDesk, staleTime:0, gcTime:0,
    retry:false, refetchInterval: dialog ? false : 45_000, refetchOnWindowFocus:'always' });
  // Resolve legacy case-only links from this account's own results. A case
  // can leave the pending view or be archived while the user is away.
  const target = query.data?.cases.find(c => String(c.id) === focused);
  // Pin the reviewed case and its version once. A later poll must not silently
  // rebase the user's pending review on a different revision or a matching ticker.
  if (dialog === undefined && query.data) {
    setDialog(target && !target.archived && !target.target && target.symbol === params.get('case_code')
      ? {kind:'review', item:target, excerpt} : null);
  }
  const view = params.get('view');
  const tab = target?.archived ? 'archived'
    : target ? view === 'pending' && (target.changed || target.due) ? 'pending' : 'active'
    : view === 'inbox' || view === 'archived' || view === 'pending' ? view : 'active';
  useLayoutEffect(() => {
    if (target && (params.get('case_code') !== target.symbol || view !== tab || params.has('symbol'))) {
      setParams(deskSelection(target.id, target.symbol, tab), {replace:true});
    }
  }, [target, params, view, tab, setParams]);
  // Reveal a deep-linked item inside the queue, without scrolling the outer page.
  useLayoutEffect(() => {
    const root = list.current;
    const row = root?.querySelector<HTMLElement>('[aria-pressed=true]');
    if (!root || !row) return;
    const top = row.getBoundingClientRect().top - root.getBoundingClientRect().top;
    if (top < 0 || top + row.offsetHeight > root.clientHeight) root.scrollTop += top;
  }, [focused, query.data, search]);
  const close = () => {
    setDialog(null);
    const origin = aiOrigin ?? fromMetal?.link;
    if (origin && dialog?.kind === 'new') {
      navigate(origin, {replace:true});
      return;
    }
    if (symbol) setParams({}, {replace:true});
  };
  const mutation = useMutation({mutationFn:saveDesk, onSuccess: async (result, action) => {
    if (action.path === '/mail/code') {
      setDialog({kind:'verify',address:String(action.body?.email)});
      return;
    }
    if (action.path === '/mail/verify') {
      await queryClient.invalidateQueries({queryKey:deskKey});
      setDialog({kind:'mail'});
      message.success('验证完成，请勾选并保存以开启提醒');
      return;
    }
    await queryClient.invalidateQueries({queryKey:deskKey});
    if (action.path === '/cases') {
      setDialog(null);
      setSearch('');
      setBrowsing(false);
      setParams(result.data?.id ? {case:String(result.data.id)} : {}, {replace:true});
    } else {
      close();
    }
    message.success(action.method === 'delete' ? '已结束讨论' : '已保存');
  }});
  const open = (next:Dialog, withTarget = false) => {
    setTicker('');
    setInitialReport(undefined);
    setTracking(withTarget);
    select(null);
    mutation.reset();
    setVerdict(next.kind === 'review' && (cashReference(next.item.symbol, next.item.thesis) ||
      aiReference(next.item.symbol, next.item.thesis) ||
      commodityReference(next.item.symbol, next.item.thesis)) ? 'uncertain' : 'keep');
    setDialog(next);
  };
  if (query.isError) return <PageShell className="rf-work"><QueryFailure subject="研究跟踪" retry={query.refetch} /></PageShell>;
  const data = query.data;
  if (!data) return <LoadingBlock label="正在读取研究记录" />;
  const active = data.cases.filter(c => !c.archived);
  const pending = active.filter(c => c.changed || c.due);
  const archived = data.cases.filter(c => c.archived);
  const cards = tab === 'pending' ? pending : tab === 'archived' ? archived : active;
  const needle = search.trim().toLowerCase();
  const matches = cards.filter(c => [c.symbol, c.thesis, c.contrary].some(t => t.toLowerCase().includes(needle)));
  if (tab !== 'archived') {
    matches.sort((a,b) => Number(b.changed || b.due) - Number(a.changed || a.due)
      || a.due_on.localeCompare(b.due_on) || b.id - a.id);
  }
  const selected = matches.find(c => String(c.id) === focused) ?? matches[0];
  const choose = (item: ResearchCase) => {
    setBrowsing(false);
    setParams(deskSelection(item.id, item.symbol, tab), {replace:true});
    if ((list.current?.parentElement?.clientWidth ?? Infinity) <= 830) {
      requestAnimationFrame(() => {
        detail.current?.focus({preventScroll:true});
        detail.current?.scrollIntoView?.({block:'start'});
      });
    }
  };
  const unanswered = data.incoming.filter(i => !i.answer).length;
  const current = dialog && 'item' in dialog ? dialog.item : null;
  const serverError = axios.isAxiosError(mutation.error) ? mutation.error.response?.data?.detail : null;
  const submit = (form: HTMLFormElement) => {
    if (mutation.isPending || !dialog) return;
    const values = Object.fromEntries(new FormData(form));
    if ((dialog.kind === 'new' || dialog.kind === 'review') && dialog.excerpt) {
      const key = dialog.kind === 'new' ? 'thesis' : 'evidence';
      const writing = String(values[key] ?? '').trim();
      if (!writing) {
        message.warning('请先写下自己的判断，再附上摘录。');
        form.querySelector<HTMLTextAreaElement>('[name=' + key + ']')?.focus();
        return;
      }
      values[key] = writing + '\n\n' + dialog.excerpt;
    }
    switch(dialog.kind) {
      case 'new':
        if (tracking && !selection) return;
        mutation.mutate({path:'/cases',body:tracking ? {...values, target:selection} : values});
        break;
      case 'review': mutation.mutate({path:'/cases/' + dialog.item.id + '/reviews',
        body:{version:dialog.item.version, verdict, evidence:values.evidence, due_on:values.due_on || null,
          ...(dialog.item.target && {outcome:values.outcome,
            acknowledge_id:values.acknowledge ? dialog.item.filing?.id : null, citation:selection ?
            {report_id:selection.report_id, quote:selection.quote} : null}),
          report_id:values.checked ? dialog.item.filing?.id : null}}); break;
      case 'invite': mutation.mutate({path:'/cases/' + dialog.item.id + '/exchanges',body:values}); break;
      case 'reply': mutation.mutate({path:'/exchanges/' + dialog.invite.id + '/reply',body:values}); break;
      case 'revoke': mutation.mutate({path:'/exchanges/' + dialog.id,method:'delete'}); break;
      case 'bind': mutation.mutate({path:'/mail/code',body:values}); break;
      case 'verify': mutation.mutate({path:'/mail/verify',body:{email:dialog.address, code:values.code}}); break;
      case 'unbind': mutation.mutate({path:'/mail/address',method:'delete'}); break;
      case 'mail': mutation.mutate({path:'/mail',method:'put',body:{enabled:!!values.enabled}}); break;
    }
  };
  const emailAllowed = data.email_available || data.email_enabled;
  return <PageShell className="rf-work rd-page" maxWidth="wide">
    <PageHeader title="研究跟踪" description={tab === 'inbox' ? '先独立回答，再对照好友的原始判断。' :
      active.length ? '新披露 ' + active.filter(c=>c.changed).length + ' · 到期 ' + active.filter(c=>c.due).length + ' · 同一判断只列一次，待核对项优先。' : '记录判断，约定核对日期，跟踪新披露。'}
      extra={<div className="rd-actions">
        <Button onClick={() => open({kind:'mail'})}>邮件提醒 · {data.email_enabled ? '开' : '关'}</Button>
        <Button onClick={() => open({kind:'new'}, true)}>跟踪经营目标</Button>
        {(active.length > 0 || tab !== 'active' || search.trim()) &&
          <Button type={pending.length && tab === 'active' ? 'default' : 'primary'}
            icon={<PlusOutlined />} onClick={() => open({kind:'new'})}>记录判断</Button>}
        {tab === 'active' && pending.length > 0 &&
          <Button type="primary" onClick={() => setTab('pending')}>核对待办 · {pending.length}</Button>}
      </div>} />
    <div className="rd-tabs" role="group" aria-label="研究记录">
      <Segmented options={[
        {label:'跟踪中 ' + active.length, value:'active'},
        {label:'待核对 ' + pending.length, value:'pending'},
        {label:'已归档 ' + archived.length, value:'archived'},
        {label:'好友讨论' + (unanswered ? ' · ' + unanswered : ''), value:'inbox'},
      ]} value={tab} onChange={setTab} />
      {tab !== 'inbox' && <Input placeholder="搜索代码、判断或反证" aria-label="搜索研究记录" allowClear
        value={search} onChange={e => {
          setSearch(e.target.value);
          setBrowsing(true);
        }} />}
    </div>
    {focused && !target && <Alert type="info" message="该记录不存在或无权查看，当前展示你的研究清单。" />}
    {tab === 'inbox' ? (data.incoming.length ? data.incoming.map(invite => <article key={invite.id} className="rd-card">
      <small>{invite.sender} 邀请你 · {invite.symbol}</small><h2>{invite.question}</h2>
      {invite.answer ? <div className="rd-body"><div><small>你的独立判断</small><p>{invite.answer}</p></div>
        <aside><small>对方的原始判断</small><p>{invite.thesis}</p></aside></div>
        : <p>先写下判断，再查看对方的原始观点。</p>}
      <footer>{!invite.answer && <Button type="primary" onClick={() => open({kind:'reply',invite})}>独立回答</Button>}
        <Button onClick={() => open({kind:'revoke',id:invite.id})}>退出讨论</Button></footer>
    </article>) : <p>暂无收到的邀请。你可以在自己的跟踪卡片上请一位好友独立判断。</p>)
    : selected ? <div className="rd-layout" data-reading={!browsing && String(selected.id) === focused}>
      <div className="rd-list" ref={list} role="group" aria-label="判断清单">
        {matches.map(c => <button type="button" key={c.id} data-id={c.id} aria-pressed={c.id === selected.id}
          onClick={() => choose(c)}>
          <strong>{c.symbol}</strong>
          <em data-alert={c.changed || c.due}>{c.archived ? '已归档' :
            [c.changed && '新披露', c.due && '已到期'].filter(Boolean).join(' · ') || c.due_on}</em>
          <span>{c.thesis}</span>
        </button>)}
      </div>
      <div className="rd-detail" ref={detail} tabIndex={-1}>
        <Button type="link" className="rd-back" onClick={() => {
          const id = selected.id;
          setParams(tab === 'active' ? {} : {view:tab}, {replace:true});
          requestAnimationFrame(() => list.current?.querySelector<HTMLButtonElement>('[data-id="' + id + '"]')?.focus());
        }}>← 返回判断清单</Button>
        <CaseCard key={selected.id} item={selected} view={tab} open={open} />
      </div>
    </div> : needle ? <p>没有匹配的记录。<Button type="link" onClick={() => setSearch('')}>清空搜索</Button></p>
      : <article className="rd-card">
        {tab === 'active' ? <><small>从一个可以验证的问题开始</small><h2>如果收入增长，经营现金流也在改善吗？</h2>
          <p>选一家公司，写下预期与反证，约个日期回来对照财报。新披露或到期的判断会进入「待核对」。</p>
          <footer>
            <Button type="primary" onClick={() => open({kind:'new',starter:cashFlowQuestion})}>用这个问题起草</Button>
            <Button onClick={() => open({kind:'new'})}>记录第一条判断</Button>
            <Link to="/scenarios">先试试情景分析 →</Link></footer></>
          : <p>{tab === 'pending' ? '暂无待核对的事项。' : '结束跟踪的判断和核对记录会保留在此。'}</p>}
      </article>}
    {tab !== 'inbox' && <small className="rd-coverage">今日 {data.today} · 库内最近披露 {data.coverage || '未知'}。
      报告可能延迟或缺失，请核对公司公告。 <Link to="/cninfo-reports">查阅披露 →</Link></small>}
    {dialog && <Modal open width={tracking || current?.target ? 680 : 520}
      title={dialog.kind === 'new' && tracking ? '跟踪经营目标' : title[dialog.kind]} footer={null} onCancel={close} maskClosable={false}
      closable={!mutation.isPending} keyboard={!mutation.isPending}>
      <form key={dialog.kind} className="rd-form" onSubmit={e => {e.preventDefault();submit(e.currentTarget);}}>
        {dialog.kind === 'new' && <>
          {dialog.starter && <small>以下是可编辑的假设。请核对标的和日期，确认后才会保存。</small>}
          {fromLiquor && <small>保留判断末行的出处，保存后可回查原页。{' '}
            <Link to={cashQuestionPath(symbol)} target="_blank" rel="noreferrer">另开三家年报证据 ↗</Link></small>}
          {aiOrigin && <small>保留末行出处可回查当期外部原件。请按披露日期自行追加核对记录。{' '}
            <Link to={aiOrigin} target="_blank" rel="noreferrer">另开产业链证据 ↗</Link></small>}
          {fromMetal && <small>保留末行出处可回查当期原件。{' '}
            <Link to={fromMetal.link} target="_blank" rel="noreferrer">另开商品研究 ↗</Link></small>}
          {dialog.excerpt && <AttachedExcerpt text={dialog.excerpt}/>}
          <label htmlFor="rd-symbol">标的代码<Input readOnly={fixedIssuer || !!dialog.excerpt} value={ticker} onChange={e => {
            setTicker(e.target.value.toUpperCase().trim()); setInitialReport(undefined); select(null);
          }} required maxLength={20} id="rd-symbol" name="symbol" placeholder="例如 000333.SZ、AAPL.US" /></label>
          {!fixedIssuer && !dialog.excerpt && <Checkbox checked={tracking} onChange={e => {setTracking(e.target.checked);select(null);}}>从定期报告选择经营目标</Checkbox>}
          {tracking && <Targets key={ticker} symbol={ticker} initialReport={initialReport} selection={selection} onSelect={select} />}
          <label htmlFor="rd-thesis">我的判断<Input.TextArea required id="rd-thesis" defaultValue={dialog.starter?.thesis} name="thesis" rows={fixedIssuer ? 6 : 3} maxLength={dialog.excerpt ? 1198-dialog.excerpt.length : 1200} placeholder="我预期什么变化？为什么？" /></label>
          <label htmlFor="rd-contrary">什么会改变我的判断<Input.TextArea required id="rd-contrary" defaultValue={dialog.starter?.contrary} name="contrary" rows={fixedIssuer ? 3 : 2} maxLength={600} placeholder="例如连续两期经营现金流下降" /></label>
          <DuePicker today={data.today} />
          <small>仅自己可见。原始记录保留，后续可以追加修正或结束跟踪。</small>
        </>}
        {dialog.kind === 'review' && current && <>
          <p>{current.symbol} · {current.thesis}</p>
          <small>反证条件 · {current.contrary}</small>
          {dialog.excerpt && (/^(白酒|算力)核对 · /.test(dialog.excerpt)
            ? <div className="rd-quote">
              <strong>保存时附上本次核对材料</strong><p>{dialog.excerpt}</p>
              <small>材料仅作线索，请先核对原件并写下自己的判断。</small>
            </div>
            : <AttachedExcerpt text={dialog.excerpt}/>)}
          {current.target && <>
            <Excerpt source={current.target} label="经营目标" />
            <Targets symbol={current.symbol} caseId={current.id} selection={selection} onSelect={select} />
            <label htmlFor="rd-outcome">目标进展
              <select id="rd-outcome" name="outcome" key={String(selection?.report_id) + selection?.quote} defaultValue="unclear">
                {Object.entries(outcomes).map(([value,label]) =>
                  <option key={value} value={value} disabled={!selection && value !== 'unclear'}>{label}</option>)}
              </select>
            </label>
            {current.changed && current.filing && !selection && <Checkbox name="acknowledge">
              已看过 {current.filing.title}，清除此条更新提醒。保留日期提醒，不作为引用。
            </Checkbox>}
            <small>下一步如何处理自己的判断</small>
          </>}
          <Segmented value={verdict} onChange={v => setVerdict(v as Verdict)}
            options={Object.entries(verdicts).map(([value,label]) => ({value,label}))} />
          <label htmlFor="rd-evidence">依据与新判断<Input.TextArea required id="rd-evidence" name="evidence" rows={4} maxLength={dialog.excerpt ? 1498-dialog.excerpt.length : 1500} placeholder="披露日期、原页、期间与口径，支持或反驳的依据及仍未知之处" /></label>
          {!current.target && current.filing && <Checkbox name="checked">已核对并引用 {current.filing.title}（{current.filing.date}）</Checkbox>}
          {verdict === 'close' ? <Alert type="warning" message="归档后保留个人记录，删除这条判断的所有好友讨论。" /> :
            <DuePicker today={data.today} review />}
        </>}
        {dialog.kind === 'invite' && current && <>
          <label htmlFor="rd-username">好友的完整平台用户名<Input id="rd-username" name="username" required maxLength={50} autoComplete="off" /></label>
          <label htmlFor="rd-question">希望对方独立回答的问题<Input.TextArea id="rd-question" name="question" required maxLength={400} rows={3} /></label>
          <small>对方先看到你的用户名、{current.symbol} 和问题。回答后将看到以下原始判断。反证条件和核对记录始终私密。</small>
          <p>{current.thesis}</p>
          <Checkbox required>确认向这位好友分享，不含不想公开的隐私信息</Checkbox>
        </>}
        {dialog.kind === 'reply' && <>
          <p>{dialog.invite.symbol} · {dialog.invite.question}</p>
          <label htmlFor="rd-answer">你的判断<Input.TextArea id="rd-answer" name="answer" required rows={4} maxLength={1000} /></label>
          <small>提交后对方可见，回答不能改写。双方都可以结束讨论。</small>
        </>}
        {dialog.kind === 'revoke' && <p>双方将失去这条讨论及回答的访问权限。已被对方阅读或另存的内容无法收回。</p>}
        {dialog.kind === 'bind' && <>
          <label htmlFor="rd-mail">你的提醒邮箱<Input type="email" name="email" id="rd-mail" autoComplete="email" required maxLength={255} /></label>
          <p>只向填写的地址发送一次验证码。此邮箱只用于研究提醒，不会变更登录和找回密码方式。</p>
        </>}
        {dialog.kind === 'verify' && <>
          <p>验证码已发往 {dialog.address}，10 分钟内有效，最多尝试 5 次。</p>
          <label htmlFor="rd-otp">六位验证码<Input id="rd-otp" name="code" required maxLength={6}
            inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" /></label>
          <small>验证会替换已有提醒邮箱并关闭提醒。验证后请手动开启。</small>
          <Button disabled={mutation.isPending} onClick={() => open({kind:'bind'})}>更换地址或重新发送</Button>
        </>}
        {dialog.kind === 'unbind' && <p>删除专用提醒邮箱并关闭订阅。已验证的登录邮箱不会更改。</p>}
        {dialog.kind === 'mail' && <>
          <div className="rd-actions">
            <span>{data.email_hint || '还没有已验证的邮箱'}</span>
            {data.smtp_configured && <Button type="link" disabled={mutation.isPending} onClick={() => open({kind:'bind'})}>
              {data.email_hint ? '更换提醒邮箱' : '验证提醒邮箱'}</Button>}
            {data.has_reminder_address && <Button danger type="link" disabled={mutation.isPending}
              onClick={() => open({kind:'unbind'})}>移除</Button>}
          </div>
          <Checkbox name="enabled" disabled={!emailAllowed} defaultChecked={data.email_enabled}>接收每日核对提醒</Checkbox>
          <p>每天 08:15（上海时间）检查一次。仅在有到期事项或匹配报告更新时发送，直至核对。邮件不包含标的、仓位或观点。</p>
          {!data.smtp_configured && <Alert type="info" message="平台尚未配置邮件服务。站内提醒仍然可用。" />}
          {data.last_success && <small>最近提交发送 · {data.last_success}</small>}
        </>}
        {mutation.isError && <Alert type="error" message={typeof serverError === 'string' ? serverError : '未能保存，请检查填写内容或刷新重试。'} />}
        <div className="rd-actions"><Button disabled={mutation.isPending} onClick={close}>取消</Button>
          <Button htmlType="submit" type="primary" danger={dialog.kind === 'revoke' || dialog.kind === 'unbind'} loading={mutation.isPending}
            disabled={(dialog.kind === 'mail' && !emailAllowed) || (dialog.kind === 'new' && tracking && !selection)}>
            {dialog.kind === 'bind' ? '发送验证码' : dialog.kind === 'verify' ? '验证邮箱' :
              dialog.kind === 'unbind' ? '确认移除' : dialog.kind === 'revoke' ? '确认结束' : dialog.kind === 'invite' ? '发出站内邀请' : '保存'}
          </Button></div>
      </form>
    </Modal>}
  </PageShell>;
}
