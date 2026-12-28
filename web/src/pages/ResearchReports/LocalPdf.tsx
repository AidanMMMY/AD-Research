import { useEffect, useRef, useState } from 'react';
import { Button } from 'antd';

// Local, temporary file handles only. Never embed external pages or serve the
// selected bytes with a user-controlled MIME type in the app's document.
export default function LocalPdf() {
  const picker = useRef<HTMLInputElement>(null);
  const generation = useRef(0);
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  useEffect(() => () => { generation.current++; }, []);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);

  async function select(file: File) {
    const request = ++generation.current;
    setUrl('');
    setError('');
    try {
      if (!/\.pdf$/i.test(file.name) || !file.size || file.size > 64 * 1024 * 1024) {
        setError('请选择 64 MB 以内的 PDF。');
        return;
      }
      const [start, end] = await Promise.all([file.slice(0, 8).text(), file.slice(-1024).text()]);
      if (generation.current !== request) return;
      if (!/^%PDF-(1\.\d|2\.0)/.test(start) || !end.includes('%%EOF')) {
        setError('未识别到完整的 PDF 文件，请检查格式和下载进度。');
        return;
      }
      setUrl(URL.createObjectURL(file.slice(0, file.size, 'application/pdf')));
    } catch {
      if (generation.current === request) setError('无法读取这个文件，请重新选择。');
    }
  }

  return <details className="sellside-local">
    <summary>已有 PDF？在本机阅读</summary>
    <p>仅选择你有权阅读且来源可信的文件。文件不上传，不与本条目录自动匹配，请自行核对标题和版本。</p>
    <input type="file" hidden accept=".pdf,application/pdf" ref={picker}
      aria-label="选择本机 PDF" onChange={e => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (file) void select(file);
      }} />
    <div className="sellside-actions">
      <Button onClick={() => picker.current?.click()}>{url ? '重新选择' : '选择 PDF'}</Button>
      {url && <a href={url} target="_blank" rel="noopener noreferrer">在新标签页打开本机 PDF ↗</a>}
      {url && <Button type="text" onClick={() => setUrl('')}>移除</Button>}
    </div>
    {error && <p role="alert">{error}</p>}
  </details>;
}
