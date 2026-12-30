import client from './client';

export type ChainWindow = '24h' | '7d';
export type ChainStory = {
  id: number;
  title: string;
  title_zh: string | null;
  source: string;
  source_name: string;
  published_at: string;
  url: string | null;
  segments: string[];
  matched: string;
  event: string;
  scope: 'direct' | 'adjacent';
  text_state: 'full' | 'excerpt' | 'title';
  merged_count: number;
};
export type ChainMarket = {
  name: string;
  sector_type: string;
  net_yi: number | null;
  five_day_net_yi: number | null;
  days: number;
};
export type ChainSegment = {
  key: string;
  label: string;
  count: number;
  direct_count: number;
  source_count: number;
  items: ChainStory[];
  markets: ChainMarket[];
};
export type ChainEdition = {
  window: ChainWindow;
  start_at: string;
  end_at: string;
  unique_count: number;
  merged_count: number;
  limited: boolean;
  market_dates: string[];
  segments: ChainSegment[];
};

export async function fetchAIChain(window: ChainWindow, signal: AbortSignal) {
  const { data } = await client.get<ChainEdition>('/ai-chain', { params:{window}, signal });
  if (data.window !== window) throw new Error('Inconsistent reading window');
  return data;
}
