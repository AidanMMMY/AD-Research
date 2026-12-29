import ReviewDraft from '@/components/ReviewDraft';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Input } from 'antd';
import { cninfoReportApi } from '@/api/cninfoReportApi';
import type { CninfoReportDetail } from '@/types/cninfoReport';
import './evidence.css';

const original: Record<string, string> = {
  online: '本地 PDF 可读', missing: '登记路径缺失', unlinked: '未关联 PDF',
  checksum_conflict: '原件指纹与采集记录冲突', invalid: '文件检查异常', unreadable: '本地文件不可读', outside_root: '路径待核实',
};

export default function Evidence({ report }: {report: CninfoReportDetail}) {
  const [keyword, setKeyword] = useState('');
  const [input, setInput] = useState('');
  const [picks, setPicks] = useState<{term:string; page:number|null; excerpt:string}[]>([]);
  const info = report.evidence;
  const hits = useQuery({
    queryKey: ['filing-evidence', report.id, keyword, info?.sha256],
    enabled: !!info?.has_text && keyword.length >= 2,
    queryFn: async () => (await cninfoReportApi.search(report.id, keyword)).data,
    retry: false, staleTime: 60000, refetchOnWindowFocus: false,
  });
  if (!info) return null;
  const mismatch = info.title_year != null && info.title_year !== report.fiscal_year;
  const issues = [
    mismatch && '标题报告期与登记财年不一致，筛选仍按登记财年。',
    info.possible_cut && '文本长度命中历史上限，结尾可能缺失。',
    info.size_conflict && '文件大小与登记值不一致。',
    (info.index_error || info.alignment_review || info.repaired || info.text_matches_pages === false) && '原件、页索引或表格与提取结果需核对。',
    !!info.unreadable?.length && '页面读取失败，原件待复核。',
    !!info.no_text?.length && '有页面无文字层，尚未核验图像内容。',
  ].filter(Boolean);
  return <section className="filing-evidence" aria-label="原件与证据">
    <h4>{info.title_year ? info.title_year + ' 年' : '报告期待核'} · {info.revision ? '修订披露' : '原件与证据'}</h4>
    <p>{original[info.pdf] ?? '原件待核'}{info.bytes ? ' · ' + (info.bytes / 1048576).toFixed(2) + ' MiB' : ''}
      {info.has_text ? ' · 文本 ' + info.text_chars.toLocaleString() + ' 字符' : ' · 暂无文本'}</p>
    <p>{info.indexed ? info.pages + ' 页 · ' + info.engine + (info.fallback ? '（回退）' : '') : '尚无已核对的页码'}
      {' · 完整性待核 · 未验证冷归档'}</p>
    {!!issues.length && <p className="filing-risk">{issues.join(' ')}</p>}
    {info.sha256 && <details><summary>原件指纹与页检</summary>
      <p>SHA-256 · {info.sha256}</p>
      {info.indexed && <>
        <p>有图 {info.images?.length ?? 0} 页 · 文字稀少 {info.sparse?.length ?? 0} 页 · 数字密集 {info.table_review?.length ?? 0} 页</p>
        {!!info.no_text?.length && <p>无文字层页码 · {info.no_text.join('、')}</p>}
        {!!info.unreadable?.length && <p>不可读页码 · {info.unreadable.join('、')}</p>}
      </>}
    </details>}
    {!!info.cells?.length && <details>
      <summary>资产负债表线索 · 待对照原件</summary>
      {info.cells.map((c, i) => <p key={i}>{c.scope === 'parent' ? '母公司' : '合并'} · {c.field === 'cash and bank balances' ? '货币资金' : c.field === 'total assets' ? '资产总计' : c.field} · 人民币元
        {c.header_page === c.page ? ' · 第 ' + c.page + ' 页' : ' · 表头第 ' + c.header_page + ' 页 · 数值第 ' + c.page + ' 页'}{c.note && ' · 附注 ' + c.note}
        {c.values.map((v,j) => <span key={j}>{c.periods[j]} {v}</span>)}</p>)}
    </details>}
    {info.has_text && <>
      <p>提取公司资料 · 先定位原文，再选择摘录核对</p>
      <div className="ad-flex ad-flex-wrap ad-gap-2 ad-mb-2">
        {['主营业务','收入构成','主要客户','主要供应商','研发投入','海外','风险因素'].map(term =>
          <button key={term} type="button" className="ad-status-chip" aria-pressed={keyword===term}
            onClick={()=>{setKeyword(term);setInput(term);}}>{term}</button>)}
      </div>
      {!!picks.length && <div className="issuer-notes">
        <strong>公司资料 · 已选 {picks.length} / 6 段</strong>
        <p>同一份披露内可跨关键词收集。关闭报告时清空，不自动调用模型。</p>
        {picks.map((pick,i)=><div key={i}>
          <span>{pick.term} · {pick.page == null ? '页码未核' : '第 '+pick.page+' 页'} · {pick.excerpt.slice(0,48)}…</span>
          <button type="button" onClick={()=>setPicks(rows=>rows.filter(x=>x!==pick))}>移除</button>
        </div>)}
        <ReviewDraft label="整理公司资料" question="根据所选披露整理业务、产品、收入来源、客户与供应商、研发、海外经营及风险。保留单位、期间和合并范围，未覆盖的项标为未知。"
          evidence={picks.map(p=>report.ts_code+' · '+report.announcement_title+' · 公告 '+report.announcement_id+
            (p.page == null ? ' · 页码未核' : ' · 第 '+p.page+' 页')+' · '+p.term+' · '+p.excerpt)} />
      </div>}
      <Input.Search aria-label="检索本篇" placeholder={info.indexed ? '在 PDF 文字层中查找' : '在已存文本中查找'}
        allowClear value={input} maxLength={64} onChange={e => {setInput(e.target.value); setKeyword('');}}
        onSearch={v => setKeyword(v.trim())} enterButton="查找" />
      <div aria-live="polite">
        {input.trim().length === 1 && '请至少输入两个字符'}
        {keyword.length >= 2 && (hits.isError ? '检索失败，请稍后重试' : hits.isLoading ? '检索中…' :
          !hits.data?.length ? '已存内容中未找到，无法据此排除原件有相关信息。' :
          <>{info.indexed ? '每页首处，最多 12 页' : '仅显示首处命中，页码未知'}
            {hits.data.map((hit,i) => <blockquote key={i}>
              {hit.page != null && <strong>第 {hit.page} 页 </strong>}{hit.excerpt}
              <div><button type="button" className="ad-status-chip" disabled={picks.length>=6 ||
                picks.some(p=>p.page===hit.page && p.excerpt===hit.excerpt)}
                onClick={()=>setPicks(rows=>[...rows,{term:keyword,...hit}])}>
                {picks.some(p=>p.page===hit.page && p.excerpt===hit.excerpt) ? '已选入公司资料' : '选入公司资料'}
              </button></div>
              <ReviewDraft label="提取公司资料"  question="提取公司的业务、产品、客户与风险，只列摘录有依据的字段。注明报告期、币种、单位、合并或母公司口径。"
                evidence={[report.ts_code+' · '+report.announcement_title+' · 公告 '+report.announcement_id+
                  (hit.page != null ? ' · 第 '+hit.page+' 页' : ' · 页码未核')+' · 仅片段，完整性待核。'+hit.excerpt]} />
            </blockquote>)}</>)}
      </div>
    </>}
  </section>;
}
