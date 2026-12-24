import { Alert, Button } from 'antd';

export default function QueryFailure({ subject, retry }: { subject: string; retry: () => unknown }) {
  return <Alert showIcon type="warning" message={`${subject}加载失败`}
    description="暂时无法读取数据，请稍后重试。"
    action={<Button onClick={() => void retry()}>重试</Button>} />;
}
