import { useQuery } from '@tanstack/react-query';
import { Alert, Button } from 'antd';
import { useAuthStore } from '@/stores/auth';
import { researchApi, type AIStatus } from '@/api/research';

export function useAIStatus(enabled = true, assistant = false) {
  const userId = useAuthStore(state => state.user?.id);
  return useQuery({
    queryKey: ['ai-status', userId, assistant],
    queryFn: () => researchApi.getAIStatus(assistant).then(r => r.data),
    staleTime: 30_000, retry: false, enabled,
    refetchInterval: query => query.state.data?.available === false || query.state.data?.state === 'retry' ? 60_000 : false,
  });
}

export function aiStatusMessage(data?: AIStatus) {
  if (!data || data.state === 'unknown') return '暂时无法确认 AI 服务状态。';
  if (data.state === 'chat_budget') return '助手全站共享预算暂不足，按北京时间每日和每月重置。';
  if (data.provider === 'kimi' && !data.available) return 'Kimi 助手暂不可用，请稍后再试。';
  const name = data.model || 'AI';
  const minutes = Math.ceil((data.retry_after ?? 0) / 60);
  const next = minutes > 0 ? `约 ${minutes} 分钟后可再次尝试。` : '';
  if (data.state === 'restricted') return '此账号暂未开放 AI 生成。';
  if (data.state === 'quota' && data.monthly_cost_estimate === 'MiniMax 个人订阅') {
    return 'MiniMax 订阅额度暂不可用。' + next;
  }
  if (data.state === 'quota') return name + ' 标准 API 额度或资源包不足。' + next;
  if (data.state === 'auth') return name + ' 接口授权失败，请检查服务端凭据与权限。';
  if (data.state === 'unconfigured') return '尚未启用 AI 生成服务。';
  if (data.state === 'retry') return '已结束等待，下一次生成将验证服务是否恢复。';
  if (data.available) return '可尝试生成。';
  return 'AI 生成暂不可用。' + next;
}

export default function AISetupBanner({onlyWhenUnavailable = true, assistant = false}: {onlyWhenUnavailable?: boolean, assistant?: boolean}) {
  const status = useAIStatus(true, assistant);
  const checking = status.data?.state === 'retry';
  if (status.isPending || (onlyWhenUnavailable && status.data?.available && !checking)) return null;
  if (status.data?.available) return <Alert type="info" showIcon message={aiStatusMessage(status.data)} />;
  return <Alert type="info" showIcon className="ai-setup-banner"
    message={aiStatusMessage(status.isError ? undefined : status.data) + '历史资料仍可查阅。'}
    action={<Button size="small" loading={status.isFetching} onClick={() => status.refetch()}>重新检查</Button>} />;
}
