const labels = {
  zh: '中文', en: '英文', ja: '日文', ko: '韩文', fr: '法文', es: '西班牙文',
  de: '德文', it: '意大利文', vi: '越南文', id: '印尼文', th: '泰文', ms: '马来文',
  fil: '菲律宾文 / 他加禄文', km: '高棉文', lo: '老挝文', my: '缅甸文',
  pt: '葡萄牙文', ru: '俄文', ar: '阿拉伯文', tr: '土耳其文', other: '其他语言', unknown: '未标明',
} as const;

export const languageOptions = Object.entries(labels).map(([value, label]) => ({ value, label }));

export function sourceLanguage(raw?: string | null) {
  const tag = (raw || '').trim().toLowerCase().replace(/_/g, '-');
  const primary = tag.split('-')[0];
  if (primary === 'tl') return labels.fil;
  if (['', 'und', 'unknown', 'unk', 'none', 'null', 'zxx', 'auto'].includes(primary)) return labels.unknown;
  if (primary === 'cn') return labels.zh;
  return Object.prototype.hasOwnProperty.call(labels, primary)
    ? labels[primary as keyof typeof labels] : labels.other;
}
