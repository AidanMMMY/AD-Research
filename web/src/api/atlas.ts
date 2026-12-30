import type { InstrumentInfo } from '@/types/instrument';
import client from './client';

export function hasCompanyAtlas(item?: InstrumentInfo): boolean {
  return item?.status === 'active' && item.instrument_type === 'STOCK' &&
    ((item.market === 'US' && item.code.endsWith('.US')) || (item.market === 'A股' && /^\d{6}\.(SH|SZ)$/.test(item.code)));
}

type Source = { label: string; date: string | null; url: string | null };

export interface Atlas {
  code: string;
  name: string;
  market: string;
  industry: string | null;
  sector: string | null;
  listed: string | null;
  business: (Source & { text: string }) | null;
  depth: Array<Source & {
    title: string;
    detail: string;
    limit: string;
    basis: 'verified' | 'directory';
  }>;
  signals_status?: 'ok' | 'timeout';
  signals: Array<{ id: number; title: string; source: string; date: string; basis: string }>;
  as_of: string;
}

export async function getCompanyAtlas(code: string, signal: AbortSignal) {
  const { data } = await client.get<Atlas>('/company-atlas/' + encodeURIComponent(code), { signal });
  if (data.code !== code) throw new Error('公司资料代码不一致');
  return data;
}
