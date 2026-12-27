/** Keep very small positive prices legible without displaying a false zero. */
export function formatCryptoPrice(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '—';
  if (value < 0.00000001) return value.toExponential(3);
  if (value < 0.01) return value.toFixed(8).replace(/0+$/, '');
  return value.toLocaleString('en-US', {
    minimumFractionDigits: value < 1 ? 4 : 2,
    maximumFractionDigits: value < 1 ? 6 : 4,
  });
}

export function quoteTimeUtc(value?: string | null): string {
  if (!value || !Number.isFinite(Date.parse(value))) return '';
  return new Date(value).toISOString().replace('T', ' ').slice(0, 19) + ' UTC';
}

export function consecutiveUtcDays(previous?: string, latest?: string): boolean {
  if (!previous || !latest) return false;
  return Date.parse(latest) - Date.parse(previous) === 86_400_000;
}
