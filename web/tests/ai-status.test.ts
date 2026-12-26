import { expect, it } from 'vitest';
import { aiStatusMessage } from '@/components/AISetupBanner';

it('区分账号未开放、订阅额度与按量资源不足', () => {
  const base = { available:false, model:'MiniMax-M3', provider:'minimax', setup_url:'', monthly_cost_estimate:'' };
  expect(aiStatusMessage({...base, state:'restricted'})).toContain('此账号');
  expect(aiStatusMessage({...base, state:'quota', monthly_cost_estimate:'MiniMax 个人订阅'})).toContain('订阅额度');
  expect(aiStatusMessage({...base, state:'quota'})).toContain('标准 API');
});
