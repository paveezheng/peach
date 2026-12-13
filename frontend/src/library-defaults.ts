/* 按媒体库设置的默认启动视图与默认排序：
 * - 归一化与更新规则与服务端 `view_preferences.py` 保持同一份契约；
 * - 所有目录与资料页共用 `resolveLibrarySortPreference` 解析默认排序；
 * - 文件夹默认启动视图通过显式 `?browse=catalog` 避免切换关闭时被拉回文件夹模式。 */
import { preferredDirection, SORT_DIR_WORDS, SORT_KEYS } from './sort-preferences';

export const LIBRARY_DEFAULT_VIEWS = ['', 'catalog', 'folders'] as const;
export type LibraryDefaultView = typeof LIBRARY_DEFAULT_VIEWS[number];
export type LibrarySortDirection = '' | 'asc' | 'desc';

export interface LibraryDefaultPreference {
  defaultView?: LibraryDefaultView;
  defaultSort?: string;
  defaultSortDirection?: LibrarySortDirection;
}

export type LibraryDefaults = Record<string, LibraryDefaultPreference>;

export interface LibrarySortPreferenceSource {
  defaultSort: string;
  defaultSortDirection?: string;
  libraryDefaults?: LibraryDefaults;
}

export interface LibraryViewPreferenceSource {
  libraryDefaults?: LibraryDefaults;
}

const LIBRARY_ID = /^[a-zA-Z0-9_-]{1,80}$/;
const MAX_LIBRARIES = 128;

const EXPLICIT_CATALOG_FILTERS = [
  'q', 'q_any', 'jav', 'state', 'state_any', 'tag', 'performer', 'performer_any',
  'studio', 'studio_any', 'creator', 'series', 'owner', 'region', 'year', 'orient',
  'len', 'dur_min', 'dur_max', 'column_filters', 'translation_missing', 'translation_missing_any',
] as const;

/** 当前会话选中的媒体库 ID；空串表示「全部媒体库」。 */
export function activeLibraryId(
  storage: Pick<Storage, 'getItem'> | null | undefined = typeof sessionStorage === 'undefined' ? null : sessionStorage,
): string {
  try {
    return storage?.getItem('peach.library') || '';
  } catch {
    return '';
  }
}

/** 归一化单个媒体库的覆盖设置；全部跟随全局时返回 null。 */
export function normalizeLibraryDefault(raw: unknown): LibraryDefaultPreference | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const entry = raw as Record<string, unknown>;
  const result: LibraryDefaultPreference = {};
  if (entry.defaultView === 'catalog' || entry.defaultView === 'folders') {
    result.defaultView = entry.defaultView;
  }
  if (typeof entry.defaultSort === 'string' && entry.defaultSort && SORT_KEYS.includes(entry.defaultSort)) {
    result.defaultSort = entry.defaultSort;
    if (SORT_DIR_WORDS[entry.defaultSort] && (entry.defaultSortDirection === 'asc' || entry.defaultSortDirection === 'desc')) {
      result.defaultSortDirection = entry.defaultSortDirection;
    }
  }
  return Object.keys(result).length ? result : null;
}

/** 归一化按媒体库设置表，丢弃非法 ID 和空条目，上限 128 条。 */
export function normalizeLibraryDefaults(raw: unknown): LibraryDefaults {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  const result: LibraryDefaults = {};
  for (const [id, value] of Object.entries(raw as Record<string, unknown>)) {
    if (!LIBRARY_ID.test(id)) continue;
    const normalized = normalizeLibraryDefault(value);
    if (normalized) {
      result[id] = normalized;
      if (Object.keys(result).length >= MAX_LIBRARIES) break;
    }
  }
  return result;
}

/** 生成更新单个媒体库后的新映射；全部恢复为「跟随全局」时删除该库键以便同步清除。 */
export function updateLibraryDefault(
  current: LibraryDefaults | undefined,
  libraryId: string,
  patch: Partial<LibraryDefaultPreference>,
): LibraryDefaults {
  const next: LibraryDefaults = { ...(current ?? {}) };
  if (!LIBRARY_ID.test(libraryId)) return next;
  const merged: LibraryDefaultPreference = { ...(next[libraryId] ?? {}), ...patch };
  if ('defaultSort' in patch && (!merged.defaultSort || !SORT_DIR_WORDS[merged.defaultSort])) {
    delete merged.defaultSortDirection;
  }
  const normalized = normalizeLibraryDefault(merged);
  if (normalized) next[libraryId] = normalized;
  else delete next[libraryId];
  return next;
}

/** 解析指定媒体库的默认启动视图（空串表示跟随全局）。 */
export function resolveLibraryDefaultView(
  settings: LibraryViewPreferenceSource,
  libraryId: string = activeLibraryId(),
): LibraryDefaultView {
  if (!libraryId) return '';
  const view = settings.libraryDefaults?.[libraryId]?.defaultView;
  return view === 'catalog' || view === 'folders' ? view : '';
}

/** 切换媒体库或回到首页时的默认落点地址。 */
export function libraryLandingHref(
  settings: LibraryViewPreferenceSource,
  libraryId: string = activeLibraryId(),
): string {
  return resolveLibraryDefaultView(settings, libraryId) === 'folders' ? '/?browse=folders' : '/';
}

/** 解析当前媒体库（或全局）的有效默认排序与方向。
 *  媒体库设置了 `defaultSort` 时使用该库设置（随机无方向，其余未写方向时默认 desc）；
 *  否则回退到全局 `defaultSort` / `defaultSortDirection`。 */
export function resolveLibrarySortPreference(
  settings: LibrarySortPreferenceSource,
  libraryId: string = activeLibraryId(),
): { defaultSort: string; defaultSortDirection: string } {
  const override = libraryId ? settings.libraryDefaults?.[libraryId] : undefined;
  const customSort = override?.defaultSort && SORT_KEYS.includes(override.defaultSort) ? override.defaultSort : '';
  const defaultSort = customSort || settings.defaultSort;
  const rawDirection = customSort ? override?.defaultSortDirection : settings.defaultSortDirection;
  return {
    defaultSort,
    defaultSortDirection: preferredDirection(defaultSort, defaultSort, rawDirection),
  };
}

function hasExplicitCatalogFilter(params: URLSearchParams): boolean {
  return EXPLICIT_CATALOG_FILTERS.some(key => Boolean(params.get(key)));
}

/** 解析目录地址的 browse 状态：
 *  - `?browse=folders` 或 `?folder=...`：始终开启文件夹模式（`'folders'`）
 *  - `?browse=catalog`：显式退出文件夹模式；当前库默认视图为 folders 时保留 `'catalog'` 以防筛选或排序时被拉回
 *  - 首页 `/` 无显式 browse/folder/筛选参数且当前库默认视图为 `'folders'`：进入 `'folders'`
 *  - 其余：空串（作品列表） */
export function resolveCatalogBrowse(
  pathname: string,
  search: string,
  settings: LibraryViewPreferenceSource,
  libraryId: string = activeLibraryId(),
): '' | 'folders' | 'catalog' {
  const params = new URLSearchParams(search);
  const rawBrowse = params.get('browse');
  if (rawBrowse === 'folders' || params.get('folder')) return 'folders';
  const defaultFolders = pathname === '/' && resolveLibraryDefaultView(settings, libraryId) === 'folders';
  if (rawBrowse === 'catalog') return defaultFolders ? 'catalog' : '';
  if (defaultFolders && !hasExplicitCatalogFilter(params)) return 'folders';
  return '';
}

export function isFolderBrowseActive(
  pathname: string,
  search: string,
  settings: LibraryViewPreferenceSource,
  libraryId: string = activeLibraryId(),
): boolean {
  return resolveCatalogBrowse(pathname, search, settings, libraryId) === 'folders';
}

/** 点击文件夹模式切换按钮时应写入地址栏的参数补丁。
 *  在默认视图为 folders 的媒体库首页关闭文件夹模式时，写入 `browse=catalog` 避免被默认视图拉回；
 *  其余场景清除 browse/folder 参数保持地址简洁。 */
export function folderTogglePatch(
  pathname: string,
  search: string,
  settings: LibraryViewPreferenceSource,
  libraryId: string = activeLibraryId(),
): Record<string, string | null> {
  const active = isFolderBrowseActive(pathname, search, settings, libraryId);
  if (!active) return { browse: 'folders' };
  const defaultFolders = pathname === '/' && resolveLibraryDefaultView(settings, libraryId) === 'folders';
  return {
    browse: defaultFolders ? 'catalog' : null,
    folder: null,
    folder_recursive: null,
  };
}

/** 首页搜索提交或清空时的目标地址与同步后的 `state.browse`。
 *  提交搜索词时退出文件夹视图；清空搜索词时回到当前库默认落点（保留显式 `browse=catalog`）。 */
export function catalogSearchTarget(
  query: string,
  currentBrowse: string,
  settings: LibraryViewPreferenceSource,
  libraryId: string = activeLibraryId(),
): { href: string; browse: '' | 'folders' | 'catalog' } {
  if (query) {
    const search = `?q=${encodeURIComponent(query)}`;
    return { href: `/${search}`, browse: resolveCatalogBrowse('/', search, settings, libraryId) };
  }
  if (currentBrowse === 'catalog' && resolveLibraryDefaultView(settings, libraryId) === 'folders') {
    return { href: '/?browse=catalog', browse: 'catalog' };
  }
  const href = libraryLandingHref(settings, libraryId);
  const search = href.includes('?') ? href.slice(href.indexOf('?')) : '';
  return { href, browse: resolveCatalogBrowse('/', search, settings, libraryId) };
}
