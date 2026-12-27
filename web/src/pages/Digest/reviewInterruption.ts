import type { Review } from '@/api/digest';

const pendingReasons: Record<string, string> = {
  overview_scope: '主线与证据范围无法对应',
  sections: '未能辨认全部章节',
  duplicate_item: '核对项编号重复',
  oversize: '单项材料超出核对长度',
  output_truncated: '模型输出达到长度上限，未采纳截断结果',
  response: '未取得可用的结构化结果',
  missing_items: '返回的核对项与送审范围不一致',
  quote: '引文未能与原始材料逐字对应',
  finding: '初核判断缺失或格式异常',
  verdict: '复核结论缺失或格式异常',
  deferred: '模型调用暂不可用',
};

export function reviewInterruption(review: Pick<Review, 'stage'|'reason'>) {
  const stage = review.stage && {prepare:'准备材料', evidence:'提取证据', review:'复核稿件'}[review.stage];
  const issue = review.reason && Object.prototype.hasOwnProperty.call(pendingReasons, review.reason) ? pendingReasons[review.reason] : undefined;
  return [stage && stage + '阶段', issue || '尚未取得完整复核结果'].filter(Boolean).join(' · ');
}
