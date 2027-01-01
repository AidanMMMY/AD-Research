import { useState } from 'react';
import entries from './yanhuang2015.json';
import { Link, useSearchParams } from 'react-router-dom';
import issues from './yanhuangIssues.json';

const catalog = Object.entries(issues);
const years = [...new Set(catalog.map(([id]) => id.slice(0, 4)))];
const base = 'https://archive.org/download/yanhuang-chunqiu-1991-2016/';

const pdf = (id: string) => base + encodeURIComponent('Yanhuang Chunqiu 炎黄春秋 ' + id + '.pdf');

function Contents() {
  const [query, setQuery] = useState('');
  const [issue, setIssue] = useState('');
  const matches = entries.filter(row => (!issue || String(row.issue) === issue)
    && (row.title + ' ' + row.credit).includes(query.trim()));
  return <section className="issue-contents" aria-label="2015 年篇目">
    <h2>2015 年篇目</h2>
    <p>取自第 12 期卷末总目，含各类题录。第 12 期已比对主标题和印刷页码，可直达 PDF 页。其他期请按印刷页码查阅。</p>
    <div className="issue-picker">
      <input type="search" placeholder="搜索题名或署名" aria-label="搜索题名或署名"
        value={query} onChange={e => setQuery(e.target.value)}/>
      <select aria-label="限定期号" value={issue} onChange={e => setIssue(e.target.value)}>
        <option value="">全年</option>
        {Array.from({length: 12}, (_, i) => <option key={i} value={i+1}>第 {i+1} 期</option>)}
      </select>
      <span role="status">{matches.length} 条</span>
    </div>
    {matches.length === 0 && <p>未匹配题录。可选择全年或缩短关键词。</p>}
    <div className="issue-results" role="region" aria-label="篇目搜索结果" tabIndex={0}>
    {matches.map(row => <div className="issue-record" key={row.issue + '-' + row.printed + row.title}>
      <span>第 {row.issue} 期 · 第 {row.printed} 页</span>
      <a target="_blank" rel="noopener noreferrer"
        href={pdf('2015-' + String(row.issue).padStart(2, '0')) + (row.pdfPage ? '#page=' + row.pdfPage : '')}>
        {row.title} · {row.pdfPage ? '看原页' : '打开整期'}</a>
      <span>{row.credit || '署名待核'}</span>
      <a target="_blank" rel="noopener noreferrer" href={pdf('2015-12') + '#page=' + row.toc}>核对总目</a>
    </div>)}
    </div>
  </section>;
}

export default function YanhuangArchive() {
  const [params, setParams] = useSearchParams();
  const selected = params.get('year') || '2015';
  const year = years.includes(selected) ? selected : years[0];
  const index = years.indexOf(year);
  const volumes = catalog.filter(([id]) => id.startsWith(year + '-'));
  const to = (value: string) => {
    const next = new URLSearchParams(params);
    next.set('year', value);
    return next;
  };
  return <>
    <h1>炎黄春秋</h1>
    <p>1991 年创刊至 2015 年共 285 期，另有 2016 年第 1–7 期。选择年份，点期号在新窗口查阅外部馆藏 PDF。</p>
    <div className="issue-picker">
      <label>刊年
        <select value={year} onChange={event => setParams(to(event.target.value))}>
          {years.map(y => <option key={y} value={y}>{y} 年</option>)}
        </select>
      </label>
      {index > 0 && <Link to={{search: to(years[index - 1]).toString()}}>上一年</Link>}
      {index + 1 < years.length && <Link to={{search: to(years[index + 1]).toString()}}>下一年</Link>}
    </div>
    <p role="status">{year} 年 · {volumes.length} 期</p>
    {year === '2015' && <Contents/>}
    <h2>整期查阅</h2>
    <ul className="issue-shelf">
      {volumes.map(([id, bytes]) => <li key={id}>
        <a href={pdf(id)}
          target="_blank" rel="noopener noreferrer">
          <span>{year} 年{ id === '1991-01' && ' · 创刊号' }</span>
          <strong>第 {Number(id.slice(-2))} 期</strong>
          <span>PDF · {(bytes / 1048576).toFixed(1)} MiB ↗</span>
        </a>
      </li>)}
    </ul>
    <p>目前仅 2015 年提供篇目索引，全文请以原刊为准。2016 年第 8 期起待补。若文件无法打开，可查
      <a href="https://archive.org/details/yanhuang-chunqiu-1991-2016" target="_blank" rel="noopener noreferrer">馆藏总目</a>。
    </p>
  </>;
}
