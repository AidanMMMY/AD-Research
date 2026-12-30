// Locate wording in ONE article. A match is never an independent verification.
const amounts = (text:string) => text.match(/[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:万亿|亿|万|千)?(?:美元|港元|日元|人民币|元|股|年|月|日|吨|%|％|个百分点|基点)?/gu) ?? [];
export function sourceTerms(original:string,claim:string,names:string[]) {
  const tokens = new Set(amounts(original));
  const figures=amounts(claim).filter(k=>tokens.has(k) && /[^\d.,+-]/u.test(k) && !/[年月日]$/.test(k));
  const words=claim.match(/[A-Za-z][A-Za-z0-9+.-]{2,48}/g) ?? [];
  return [...new Set([...names,...figures,...words])]
    .filter(k=>k.length>=2 && k.length<=48 && claim.includes(k) && original.includes(k)).slice(0,5);
}

export function sourcePassage(original:string, title:string, claim:string, search:string, cursor=0) {
  const body = original.trim().replace(/^【([^】]+)】/, (all, heading) =>
    heading.trim()===title.trim() ? '' : all);
  if (!body) return;
  const lines = body.split(/(?<=[。！？])|(?<=[.!?])\s+|\n+/u).map(s=>s.trim()).filter(s=>s && s!==title);
  const term = search.trim();
  if (term) {
    const matches = lines.filter(s=>s.includes(term));
    if (matches.length) return {kind:'原文查找',line:matches[cursor%matches.length],count:matches.length};
    return;
  }
  const exact = lines.find(s=>s===claim);
  if (exact) return {kind:'同篇逐字相同',line:exact,count:1};
  // Only locate an unambiguous passage. Never combine figures across sentences.
  const keys = new Set(amounts(claim));
  if (![...keys].some(k=>/[^\d.,+-]/u.test(k) && !/[年月日]$/.test(k))) return;
  const dates = (keys:Set<string>)=>[...keys].filter(k=>/[年月日]$/.test(k));
  const matches = lines.filter(s=>{
    const tokens = new Set(amounts(s));
    return [...keys].every(k=>tokens.has(k)) && dates(tokens).every(k=>keys.has(k));
  });
  if (matches.length===1) return {kind:'同篇数字定位 · 仅供查找',line:matches[0],count:1};
}
