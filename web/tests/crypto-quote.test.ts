import { describe, expect, it } from 'vitest';
import { consecutiveUtcDays, formatCryptoPrice, quoteTimeUtc } from '@/utils/cryptoQuote';

describe('crypto price evidence', () => {
  it('keeps small prices distinct from a zero and missing prices', () => {
    expect(formatCryptoPrice(0.0000019)).toBe('0.0000019');
    expect(formatCryptoPrice(0.00000001)).toBe('0.00000001');
    expect(Number(formatCryptoPrice(0.000000001))).toBeGreaterThan(0);
    for (const px of [0, -2, Infinity, NaN]) expect(formatCryptoPrice(px)).toBe('—');
  });
  it('does not turn missing times into current quotes', () => {
    expect(quoteTimeUtc(null)).toBe('');
    expect(quoteTimeUtc('bad')).toBe('');
    expect(quoteTimeUtc('2026-12-27T01:30:00+08:00')).toBe('2026-12-26 17:30:00 UTC');
  });
  it('never labels a multi-day change as one day', () => {
    expect(consecutiveUtcDays('2024-02-29', '2024-03-01')).toBe(true);
    expect(consecutiveUtcDays('2024-02-28', '2024-03-01')).toBe(false);
    expect(consecutiveUtcDays(undefined, '2024-03-01')).toBe(false);
  });
});
