import { Descriptions, Drawer, Tag } from 'antd';
import type { Signal } from '@/types/signal';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useFocusRestore } from '@/hooks/useFocusRestore';
import { signalDay } from '@/utils/signalEvidence';
import { formatDateTime } from '@/utils/datetime';

interface Props {
  signal: Signal | null;
  onClose: () => void;
}

const directions = {
  BUY: { color: 'success', label: '买入' },
  SELL: { color: 'error', label: '卖出' },
  HOLD: { color: 'default', label: '持有' },
};

function evidenceNote(day: string | null, anchor: string | null) {
  if (!anchor) return '未记录有效行情日期，无法判断数据时效。';
  if (!day) return '缺少信号日期，无法比较行情时点。';
  if (anchor > day) return '行情日期晚于信号日期，时点异常，请核实后再使用。';
  if (anchor < day) return '行情日期早于信号日期。休市或跨时区都可能造成日期差，请核对交易日。';
  return '行情日期与信号日期相同。';
}

export default function SignalDetailDrawer({ signal, onClose }: Props) {
  const isMobile = useIsMobile();
  useFocusRestore(!!signal);
  if (!signal) return null;

  const day = signalDay(signal.trade_date);
  const anchor = signalDay(signal.extra_data?.as_of_date);
  const direction = directions[signal.signal_type];
  return (
    <Drawer
      title={`信号详情 · ${signal.etf_code}`}
      open={!!signal}
      onClose={onClose}
      width={isMobile ? '100%' : 520}
      destroyOnClose
    >
      <Descriptions column={1} bordered size="small">
        <Descriptions.Item label="标的">
          {signal.etf_code}
          {(signal.name_zh || signal.etf_name) && ` · ${signal.name_zh || signal.etf_name}`}
        </Descriptions.Item>
        <Descriptions.Item label="方向与强度">
          <Tag color={direction?.color}>{direction?.label ?? signal.signal_type}</Tag>
          <span className="tabular-nums">{signal.strength ?? '—'}</span>
        </Descriptions.Item>
        <Descriptions.Item label="策略">
          {signal.strategy_name || signal.strategy_type || '—'} · #{signal.strategy_id}
          {signal.strategy_name && signal.strategy_type && ` · ${signal.strategy_type}`}
        </Descriptions.Item>
        <Descriptions.Item label="信号日期">{day ?? '—'}</Descriptions.Item>
        <Descriptions.Item label="行情截至">{anchor ?? '—'}</Descriptions.Item>
        <Descriptions.Item label="入库时间（北京）">
          {formatDateTime(signal.created_at, 'YYYY-MM-DD HH:mm', '—')}
        </Descriptions.Item>
      </Descriptions>
      <p className={anchor && day && anchor > day ? 'signal-detail-warning' : 'signal-detail-note'}>
        {evidenceNote(day, anchor)}
      </p>
      <p className="signal-detail-disclaimer">
        强度表示策略给出的信号分值，不能解读为获利概率。仅供研究参考，不构成投资建议。
      </p>
    </Drawer>
  );
}
