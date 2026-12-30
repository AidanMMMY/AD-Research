import DataScopeNote from '@/components/DataScopeNote';
import type { EtfCoverage } from '@/api/fundFlow';

export default function EtfFlowNote({coverage, total, pageMissing, missingTurnover = 0}: {
  coverage?: EtfCoverage;
  total?: number;
  pageMissing: boolean;
  missingTurnover?: number;
}) {
  const held = coverage?.withheld_estimates ?? 0;
  const partial = coverage && total != null && total > coverage.estimates;
  const none = coverage?.estimates === 0;
  if (!held && !partial && !pageMissing && !missingTurnover) return null;
  const turnover = missingTurnover ? `本页 ${missingTurnover} 条缺成交额，横线不代表零成交。` : '';

  let impact = pageMissing ? '本页暂无净流入估算，缺值不代表零流入。' : '';
  if (none) {
    impact = coverage?.shares === 0
      ? '当日未取得份额，无法推算净流入。缺值不代表零流入。'
      : '当日无法据此判断资金方向。';
  } else if (partial) {
    impact = `当日 ${total} 条记录中有 ${coverage.estimates} 条可参与净流入排名。${pageMissing ? '本页暂无估算。' : '缺值不按零计算。'}`;
  }
  return <DataScopeNote label={!impact ? '成交额缺失' : held ? '已排除未核实估算' : none ? '净流入暂不可用' : '估算范围'}
    caution={none || held > 0}
    impact={impact + turnover + (held ? `已撤下 ${held} 条未通过核验的历史估算。` : '')}>
    {missingTurnover > 0 && '成交额取自行情快照，缺失时不以资金流估算替代。'}
    平台核对相邻交易日的份额、价格和份额单位，仅展示通过核验的估算，保留原始观测。
    {coverage && total != null && coverage.shares < total &&
      '平台计划在交易日 08:45（北京时间）补查前一交易日的份额，更早的缺口需另行核实。'}
    {coverage && coverage.premiums > 0
      ? '可切换到「溢价优先」查看价格偏离，折溢价不代表申赎方向。'
      : '可换个交易日查看。'}
  </DataScopeNote>;
}
