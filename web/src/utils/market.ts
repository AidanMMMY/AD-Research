type Maybe = number | null | undefined;

export function numericOrder(a: Maybe, b: Maybe, ascending = false) {
  if (a == null || !Number.isFinite(a)) return b == null || !Number.isFinite(b) ? 0 : 1;
  if (b == null || !Number.isFinite(b)) return -1;
  return ascending ? a - b : b - a;
}

export function breadth(values: Maybe[]) {
  const observed = values.filter((v): v is number => v != null && Number.isFinite(v));
  return {
    total: values.length, measured: observed.length,
    up: observed.filter(n => n > 0).length, down: observed.filter(n => n < 0).length,
    flat: observed.filter(n => n === 0).length,
  };
}

export function relativeMove(current: string | number | null, base: string | number | null) {
  if (current == null || base == null || current === '' || base === '') return null;
  const a = Number(current);
  const b = Number(base);
  if (!Number.isFinite(a) || !Number.isFinite(b) || b <= 0) return null;
  return (a - b) / b * 100;
}
