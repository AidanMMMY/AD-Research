import type { ResearchNote } from '@/api/research';

export function noteSource(note: ResearchNote): string {
  return [note.quote_date && `行情截至 ${note.quote_date}`, note.generation_model]
    .filter(Boolean).join(' · ');
}

export function noteFailure(error: unknown): string {
  const { code, response } = (error ?? {}) as {
    code?: string;
    response?: { status?: number; data?: { detail?: { error_code?: string } } };
  };
  if (code === 'ECONNABORTED' || code === 'ETIMEDOUT' || response?.status === 504) {
    return '等待生成超时，请先刷新研究笔记，确认是否已保存。';
  }
  if (response?.data?.detail?.error_code === 'INSUFFICIENT_DATA') return '有效行情不足，暂不能生成笔记。';
  if (response?.status === 503) return '模型暂不可用或未返回完整笔记，本次未保存。请稍后再试。';
  return '未能确认生成结果，请稍后查看研究笔记。';
}
