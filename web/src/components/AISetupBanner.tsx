import { useQuery } from '@tanstack/react-query';
import { Alert, Button } from 'antd';
import { researchApi } from '@/api/research';

export function useAIStatus(enabled = true) {
  return useQuery({
    queryKey: ['ai-status'],
    queryFn: () => researchApi.getAIStatus().then(r => r.data),
    staleTime: 30_000, retry: false, enabled,
    refetchInterval: query => query.state.data?.available === false ? 60_000 : false,
  });
}

export default function AISetupBanner({onlyWhenUnavailable = true}: {onlyWhenUnavailable?: boolean}) {
  const status = useAIStatus();
  if (status.isPending || (onlyWhenUnavailable && status.data?.available)) return null;
  if (status.data?.available) return <Alert type="info" showIcon message="生成服务已就绪" />;
  return <Alert type="info" showIcon className="ai-setup-banner"
    message={status.isError ? '无法确认模型状态，历史资料仍可查阅。' : 'AI 生成暂不可用，历史资料仍可查阅。'}
    action={<Button size="small" loading={status.isFetching} onClick={() => status.refetch()}>重新检查</Button>} />;
}
