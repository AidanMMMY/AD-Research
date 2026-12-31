import type { InstrumentInfo } from '@/types/instrument';
import client from './client';

export function hasCompanyAtlas(item?: InstrumentInfo): boolean {
  return item?.status === 'active' && item.instrument_type === 'STOCK' &&
    ((item.market === 'US' && item.code.endsWith('.US')) || (item.market === 'A股' && /^\d{6}\.(SH|SZ)$/.test(item.code)));
}

type Source = { label: string; date: string | null; url: string | null };

export interface DisclosureTimeline {
  as_of: string;
  start: string;
  historical: boolean;
  limited: boolean;
  events: Array<{
    announcement: string;
    title: string | null;
    period: string | null;
    published: string;
    recorded_at: string;
    available_on: string;
    extracted_at: string | null;
    edition: 'revision' | 'filing' | 'unknown';
    url: string | null;
    fact: string | null;
    pages: Array<{ label: string; url: string }>;
  }>;
}

export interface Atlas {
  timeline?: DisclosureTimeline | null;
  code: string;
  name?: string;
  market?: string;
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

export async function getCompanyAtlas(code: string, signal: AbortSignal, day?: string) {
  const { data } = await client.get<Atlas>('/company-atlas/' + encodeURIComponent(code), { signal, params: day ? { timeline_at: day } : undefined });
  if (data.code !== code) throw new Error('公司资料代码不一致');
  if (day && data.timeline && (!data.timeline.historical || data.timeline.as_of.slice(0, 10) !== day)) {
    throw new Error('回看日期不一致');
  }
  return data;
}
