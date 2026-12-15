import { useNavigate } from 'react-router-dom';
import { Button } from 'antd';
import AlloyOrbit from '@/components/AlloyOrbit';
import EmptyState from '@/components/EmptyState';

/**
 * Catch-all 404 page for unknown URLs (renders inside AppLayout).
 */
export default function NotFound() {
  const navigate = useNavigate();
  return (
    <EmptyState
      className="missing-page"
      icon={<AlloyOrbit />}
      title="404 · 页面不存在"
      description="你访问的地址不存在或已被移除，请检查链接是否正确。"
      action={
        <Button type="primary" onClick={() => navigate('/dashboard')}>
          返回首页
        </Button>
      }
    />
  );
}
