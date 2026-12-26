const labels = {
  zh: '中文', en: '英文', ja: '日文', ko: '韩文', fr: '法文', es: '西班牙文',
  de: '德文', pt: '葡萄牙文', ru: '俄文', ar: '阿拉伯文', other: '其他语言', unknown: '未标明',
} as const;

export const languageOptions = Object.entries(labels).map(([value, label]) => ({ value, label }));

export function sourceLanguage(raw?: string | null) {
  const tag = (raw || '').trim().toLowerCase().replace(/_/g, '-');
  const primary = tag[2] === '-' ? tag.slice(0, 2) : tag;
  if (['', 'und', 'unknown', 'unk', 'none', 'null', 'zxx', 'auto'].includes(primary)) return labels.unknown;
  if (primary === 'cn') return labels.zh;
  return Object.prototype.hasOwnProperty.call(labels, primary)
    ? labels[primary as keyof typeof labels] : labels.other;
}
