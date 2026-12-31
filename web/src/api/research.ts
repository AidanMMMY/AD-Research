import client from './client';
import type { NewsMarket, SentimentAggregateItem } from '@/types/news';

type SentimentRow = Omit<SentimentAggregateItem, 'symbol'> & { symbol?: string | null };

export function normalizeAggregateRows(rows: SentimentRow[]): SentimentAggregateItem[] {
  return rows.flatMap(row => {
    const symbol = row.symbol?.trim() || row.instrument_code?.trim();
    return symbol ? [{ ...row, symbol }] : [];
  });
}

export interface AIStatus {
  available: boolean;
  provider: string;
  model: string;
  setup_url: string;
  monthly_cost_estimate: string;
  state?: 'available' | 'chat_budget' | 'retry' | 'cooldown' | 'auth' | 'quota' | 'unconfigured' | 'restricted' | 'unknown';
  retry_after?: number | null;
}

export interface ResearchNote {
  id: number;
  instrument_code: string;
  name?: string | null;
  name_zh?: string | null;
  note_type: string;
  content: string;
  summary?: string;
  sentiment?: string;
  confidence?: number;
  quote_date?: string | null;
  generation_model?: string | null;
  generated_at?: string;
  created_at?: string;
}

export interface SentimentAggregate {
  instrument_code: string;
  name?: string | null;
  name_zh?: string | null;
  avg_score: number;
  label: string;
  positive_count: number;
  negative_count: number;
  neutral_count: number;
  total_articles: number;
  period_days: number;
}

export const researchApi = {
  getAIStatus: (assistant = false) =>
    client.get<AIStatus>('/research/ai/status', assistant ? {params: {assistant: true}} : undefined),

  generateNote: (instrument_code: string) =>
    client.post<ResearchNote>('/research/notes/generate', { instrument_code }, { timeout: 60000 }),

  getMyNotes: (note_type?: string, limit = 50, symbol?: string, offset = 0) =>
    client.get<ResearchNote[]>('/research/notes', {
      params: { note_type, limit, symbol, offset },
    }),

  getNotes: (instrument_code: string, note_type?: string, limit = 20) =>
    client.get<ResearchNote[]>(`/research/notes/${instrument_code}`, {
      params: { note_type, limit },
    }),

  deleteNote: (id: number) =>
    client.delete(`/research/notes/${id}`),

  getSentiment: (instrument_code: string, days = 7) =>
    client.get<SentimentAggregate | null>(`/research/sentiment/${instrument_code}`, {
      params: { days },
    }),

  ingestSentiment: (instrument_code: string, days = 3) =>
    client.post(`/research/sentiment/${instrument_code}/ingest`, null, {
      params: { days },
    }),

  sentimentAggregate: (params?: {
    market?: NewsMarket | 'all';
    days?: number;
    limit?: number;
    min_articles?: number;
  }) =>
    client
      .get<{ items: SentimentRow[] }>('/research/sentiment-data/aggregate', { params })
      .then((resp) => ({ data: normalizeAggregateRows(resp.data.items) })),
};
