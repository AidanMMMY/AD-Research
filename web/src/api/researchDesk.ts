import client from './client';

export type Verdict = 'keep' | 'revise' | 'uncertain' | 'close';
export interface Exchange {
  id: number; question: string; answer: string | null;
}
export interface Invitation extends Exchange {
  sender: string; symbol: string; thesis: string | null;
}
export interface ResearchCase {
  id: number; version: number; symbol: string; thesis: string; contrary: string;
  due_on: string; created_on: string; due: boolean; changed: boolean; archived: boolean;
  filing: { id: number; title: string; date: string; kind: string } | null;
  target?: Snapshot | null;
  reviews: { citation?: Snapshot | null; outcome?: Outcome | null; day: string; original_due: string; verdict: Verdict; evidence: string; report_title: string | null }[];
  shared: (Exchange & { username: string })[];
}
export interface Desk {
  cases: ResearchCase[]; incoming: Invitation[]; today: string; coverage: string | null;
  email_hint: string | null; has_reminder_address: boolean; smtp_configured: boolean;
  email_available: boolean; email_enabled: boolean; last_success: string | null;
}
interface Brief {
  count: number; invites: number;
  items: Pick<ResearchCase, 'symbol' | 'id' | 'changed' | 'due'>[];
}
const root = '/research-desk';
export const deskKey = ['research-desk'] as const;
export const fetchDesk = async () => (await client.get<Desk>(root)).data;
export const fetchBrief = async () => (await client.get<Brief>(root + '/brief')).data;
export const saveDesk = ({path, body, method = 'post'}: {
  path: string; body?: Record<string, unknown>; method?: 'post' | 'delete' | 'put';
}) => client.request({method, url: root + path, data: body});

export type Outcome = 'met' | 'partial' | 'missed' | 'unclear' | 'changed';
export type Selection = {report_id: number; quote: string; keyword: string};
interface Filing {
  id: number; published: string; fiscal_year: number; title: string;
  announcement_id: string; source_url: string | null;
}
export interface Snapshot extends Filing {
  quote: string; keyword: string; limited: boolean;
}
interface SourceOptions {
  versions: Filing[];
  groups: (Filing & {limited: boolean; has_text: boolean; count: number;
    lines: {quote: string; suggestion: string}[]})[];
}
export async function fetchSources(symbol: string, caseId?: number, reportId?: number) {
  const path = caseId ? '/cases/' + caseId + '/evidence' : '/targets';
  return (await client.get<SourceOptions>(root + path, {
    params: {symbol: caseId ? undefined : symbol, report_id: reportId},
  })).data;
}
