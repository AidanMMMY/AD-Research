import { afterEach, expect, it, vi } from 'vitest';
import { chatApi } from '@/api/chat';
import { aiStatusMessage } from '@/components/AISetupBanner';

afterEach(() => { vi.unstubAllGlobals(); });

it('uses unique request IDs only for explicit assistant turns', async () => {
  const send = vi.fn().mockResolvedValue({ok: false, status: 503});
  vi.stubGlobal('fetch', send);
  await chatApi.streamMessage(4, 'help', {});
  await chatApi.streamMessage(4, 'user', {}, true);
  await chatApi.streamMessage(4, 'user', {}, true);
  const [help, one, two] = send.mock.calls.map(call => JSON.parse(call[1].body));
  expect(help).toEqual({content: 'help'});
  expect(one.assistant_request).toHaveLength(36);
  expect(one.assistant_request).not.toEqual(two.assistant_request);
});

it('distinguishes the shared member budget from a provider error', () => {
  expect(aiStatusMessage({provider:'kimi', available:false, model:'kimi-k3.2-flash',
    setup_url:'',monthly_cost_estimate:'', state:'chat_budget'})).toContain('共享预算');
});
