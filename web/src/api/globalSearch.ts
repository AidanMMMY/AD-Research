import { menuRoutes, sidebarGroups, type SidebarGroupKey } from '@/routes';

import { taskFor, sectionTitles } from '@/navigation';
import { instrumentApi } from './instrument';
import { newsApi } from './news';

export type SuggestionType = 'page' | 'instrument' | 'news';

export interface Suggestion {
  type: SuggestionType;
  /** Stable identity within a type (page path / instrument code / news id). */
  id: string;
  title: string;
  subtitle?: string;
  /** react-router target the palette navigates to on select. */
  href: string;
}

export interface GlobalSearchResult {
  data: Suggestion[];
  failures: string[];
}

/** A single navigable page in the app, distilled from the route menu config. */
export interface PageEntry {
  id: string;
  name: string;
  path: string;
  group?: SidebarGroupKey;
  groupLabel?: string;
  icon?: string;
  admin?: boolean;
}

// group key → human label, so page subtitles read "行情与市场 · /correlation".
const GROUP_LABELS: Record<string, string> = Object.fromEntries(
  sidebarGroups.map((g) => [g.key, g.label])
);

// Keep the indexed title and its visible hierarchy consistent with SectionLinks.
function pageLocation(path: string) {
  const owner = taskFor(path);
  if (!owner) return undefined;
  return owner.task.paths.length === 1 ? owner.group.label : owner.group.label + ' / ' + owner.task.label;
}

export const pageRegistry: PageEntry[] = menuRoutes
  .filter((r) => r.menu)
  .map((r) => ({
    id: r.path,
    name: sectionTitles[r.path] || r.menu!.label || r.menu!.name,
    path: r.path,
    group: r.menu!.group,
    groupLabel: pageLocation(r.path) ?? (r.menu!.group ? GROUP_LABELS[r.menu!.group] : undefined),
    icon: r.menu!.icon,
    admin: r.admin,
  }));

const legacyNames = new Map(menuRoutes.map(r => [r.path, [r.menu?.name, r.menu?.label].join(' ')]));

/**
 * Type-ahead filter over the page registry. Matches on both display name and
 * path so "corr" and "/correlation" both hit 相关性分析. Empty query returns
 * the full registry (so ⌘K with no typing shows every page).
 */
export function filterPages(query: string, admin = false): PageEntry[] {
  const q = query.trim().toLowerCase();
  return pageRegistry.filter(
    (p) => (admin || !p.admin) && [p.name,p.groupLabel,p.path,legacyNames.get(p.path)].some(value => value?.toLowerCase().includes(q))
  );
}

export function pageToSuggestion(p: PageEntry): Suggestion {
  return {
    type: 'page',
    id: p.id,
    title: p.name,
    subtitle: p.groupLabel ? `${p.groupLabel} · ${p.path}` : p.path,
    href: p.path,
  };
}

export async function globalSearch(query: string, admin = false): Promise<GlobalSearchResult> {
  const q = query.trim();
  const data = filterPages(q, admin).map(pageToSuggestion);
  const failures: string[] = [];
  if (!q) return { data, failures };
  const [quotes, articles] = await Promise.allSettled([
    instrumentApi.list({ search: q, page: 1, page_size: 8 }),
    newsApi.list({ q, page: 1, page_size: 6 }),
  ]);
  if (quotes.status === 'fulfilled') {
    for (const row of quotes.value.data.items ?? []) {
      data.push({ type: 'instrument', id: row.code, title: [row.code, row.name_zh || row.name].filter(Boolean).join(' · '),
        subtitle: row.market, href: '/instruments/' + encodeURIComponent(row.code) });
    }
  } else failures.push('标的');
  if (articles.status === 'fulfilled') {
    for (const row of articles.value.data.items ?? []) {
      data.push({ type: 'news', id: String(row.id), title: row.title_zh || row.title,
        subtitle: row.source, href: '/news/' + row.id });
    }
  } else failures.push('资讯');
  return { data, failures };
}

export default globalSearch;
