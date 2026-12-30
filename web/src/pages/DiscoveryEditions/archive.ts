import { useQuery } from '@tanstack/react-query';
import client from '@/api/client';

type Pick = {
  code:string; name:string; month:number; quarter:number; volatility:number;
  drawdown:number; percentile:number; without_best:number; below_peak:number; window:number[];
};
export type Story = {
  id:'steady'|'recovery'; title:string; rule:string; question:string; qualified:number; items:Pick[];
};
type Edition = {
  week:string; published_at:string; version:string; dates:string[]; universe:number;
  eligible:number; excluded:Record<string,number>; reason:string|null;
  method:string; source:string; stories:Story[];
};
type Archive = { expected:string; weeks:string[]; edition:Edition|null };

export function useEdition(market:string, week?:string) {
  return useQuery({
    queryKey:['discovery-editions',market,week],
    queryFn: async () => (await client.get<Archive>('/discovery-editions',{params:{market,week}})).data,
    staleTime:60000, retry:false,
  });
}
