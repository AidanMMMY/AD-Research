import { useEffect, useRef, useState } from 'react';
import { Button, Input } from 'antd';
import { isAxiosError } from 'axios';
import client from '@/api/client';

interface CopyPage {
  copy_id: number;
  page: number;
  pages: number;
  blank_pages: number;
  content: string;
  version: string;
  source_ref: string;
  sha256: string;
  extractor: string;
}

/** Private pages stay in component memory only. Never merge into the shared report query. */
export default function PrivateCopy({reportId}: {reportId: number}) {
  const [sheet, setSheet] = useState<CopyPage>();
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState<number[]>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const controller = useRef<AbortController>();
  const root = useRef<HTMLElement>(null);
  const base = '/research-reports/' + reportId + '/private-copy';
  useEffect(() => () => controller.current?.abort(), []);

  async function request(page?: number, search = false) {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setNotice('');
    try {
      if (search && sheet) {
        setMatches(undefined);
        const {data} = await client.post<{pages:number[]}>(base + '/' + sheet.copy_id + '/search',
          {query: query.trim()}, {signal:abort.signal});
        if (!abort.signal.aborted) setMatches(data.pages);
      } else if (page != null) {
        const {data} = await client.get<CopyPage>(base, {
          params: {page, copy_id: sheet?.copy_id}, signal: abort.signal,
        });
        if (abort.signal.aborted) return;
        setSheet(data);
        root.current?.scrollIntoView?.({block:'start'});
      } else if (sheet) {
        const {data} = await client.get<Blob>(base + '/' + sheet.copy_id + '/file', {
          responseType:'blob', signal:abort.signal,
        });
        if (abort.signal.aborted) return;
        const href = URL.createObjectURL(data);
        const link = document.createElement('a');
        link.href = href;
        link.download = 'report-' + reportId + '.pdf';
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(href), 5000);
      }
    } catch (error) {
      if (abort.signal.aborted) return;
      const status = isAxiosError(error) ? error.response?.status : undefined;
      if (status === 401 || status === 403 || status === 404) { setSheet(undefined); setQuery(''); setMatches(undefined); }
      setNotice(status === 404 ? '当前账号没有可用的授权原件。可打开来源链接或选择本机 PDF。'
        : status === 409 ? '原件校验失败，暂不可下载。' : '读取个人归档失败，请重试。');
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  }

  return <section ref={root} aria-label="我的授权原件" className="sellside-copy">
    <div className="sellside-actions">
      <h3>我的授权原件</h3>
      {!sheet ? <Button size="small" loading={busy} onClick={() => void request(1)}>查询个人归档</Button> :
        <>
          <Button size="small" disabled={busy} onClick={() => void request()}>下载存档 PDF</Button>
          <Button type="text" disabled={busy} onClick={() => { setSheet(undefined); setNotice(''); setQuery(''); setMatches(undefined); }}>收起</Button>
        </>}
    </div>
    {notice && <small role="status">{notice}</small>}
    {sheet && <>
      <small>来源编号 {sheet.source_ref} · 版本 {sheet.version} · {sheet.extractor} 文本层 · 校验值 {sheet.sha256.slice(0,12)}…
        {sheet.blank_pages > 0 && ' · ' + sheet.blank_pages + ' 页未取得文字'}。图表、脚注和单位请核对原件。</small>
      <div className="sellside-actions">
        <Button size="small" disabled={busy || sheet.page === 1} onClick={() => void request(sheet.page-1)}>上一页</Button>
        <span aria-live="polite">原件第 {sheet.page} / {sheet.pages} 页</span>
        <Button size="small" disabled={busy || sheet.page === sheet.pages} onClick={() => void request(sheet.page+1)}>下一页</Button>
      </div>
      <Input.Search aria-label="检索我的研报原件" placeholder="在这份原件的文字层中查找" allowClear
        maxLength={64} disabled={busy} value={query} enterButton="查找"
        onChange={e=>{setQuery(e.target.value); setMatches(undefined); setNotice('');}}
        onSearch={()=>{if(query.replace(/\s/g,'').length>=2) void request(undefined,true);
          else setNotice('请至少输入两个非空字符。');}}/>
      {matches && <div className="sellside-actions">
        <small role="status">{matches.length ? matches.length + ' 页匹配 · 点击页码定位' : '文字层无匹配，图表与扫描页请查原件。'}</small>
        {matches.map(n=><Button key={n} size="small" disabled={busy} aria-current={n===sheet.page?'page':undefined}
          type={n===sheet.page?'primary':'default'} onClick={()=>void request(n)}>第 {n} 页</Button>)}
      </div>}
      <p>{sheet.content || '本页未提取到文字，请查看 PDF 原页。'}</p>
    </>}
  </section>;
}
