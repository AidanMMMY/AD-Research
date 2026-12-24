// Only allow protected same-origin routes. Never forward credentials or auth screens.
export function returnPath(state: unknown): string {
  const value = (state as { returnTo?: unknown } | null)?.returnTo;
  if (typeof value !== 'string' || !/^\/(?![/\\])/.test(value)) return '/dashboard';
  try {
    const url = new URL(value, window.location.origin);
    if (url.origin !== window.location.origin ||
      /^\/(login|register|forgot-password|reset-password|change-password)(\/|$)/i.test(url.pathname)) return '/dashboard';
    return url.pathname + url.search + url.hash;
  } catch {
    return '/dashboard';
  }
}
