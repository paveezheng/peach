import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  applySyncedSettings, normalizeAppSettings, SETTINGS_KEY, type AppSettings,
} from '../src/appearance/settings';
import {
  catalogSearchTarget, folderTogglePatch, isFolderBrowseActive, libraryLandingHref, normalizeLibraryDefault,
  normalizeLibraryDefaults, resolveCatalogBrowse, resolveLibraryDefaultView, resolveLibrarySortPreference,
  updateLibraryDefault,
} from '../src/library-defaults';
import { folderHeaderChildren, folderHref, singleExpandableRoot, type FolderPage, type MediaFolder } from '../src/react/catalog-folders/catalog-folders';
import { homePath, initialCatalogFilters, resetCatalogFilters, resolveSort } from '../src/react/catalog-grid/catalog-state';
import { createSettingsStore } from '../src/settings-store';
import { SORT_CONTROL_KEYS } from '../src/sort-controls';

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

describe('libraryDefaults 归一化与更新', () => {
  it('剔除非法库 ID、未知视图、未知排序和空覆盖项，随机排序不保留方向', () => {
    expect(normalizeLibraryDefault({ defaultView: 'performers', defaultSort: 'bogus', defaultSortDirection: 'asc' })).toBeNull();
    expect(normalizeLibraryDefault({ defaultView: '', defaultSort: '', defaultSortDirection: '' })).toBeNull();
    expect(normalizeLibraryDefault({ defaultSort: 'seed', defaultSortDirection: 'asc' })).toEqual({ defaultSort: 'seed' });
    expect(normalizeLibraryDefault({ defaultView: 'folders', defaultSort: 'release', defaultSortDirection: 'desc' }))
      .toEqual({ defaultView: 'folders', defaultSort: 'release', defaultSortDirection: 'desc' });
    expect(normalizeLibraryDefaults({
      'lib-av': { defaultView: 'folders', defaultSort: 'release', defaultSortDirection: 'asc' },
      'bad id!': { defaultView: 'folders' },
      empty: { defaultView: '', defaultSort: '' },
      'lib-name': { defaultSort: 'name', defaultSortDirection: 'asc' },
    })).toEqual({
      'lib-av': { defaultView: 'folders', defaultSort: 'release', defaultSortDirection: 'asc' },
      'lib-name': { defaultSort: 'name', defaultSortDirection: 'asc' },
    });
  });

  it('updateLibraryDefault 切换回跟随全局时删除该库键，切到随机时清除方向', () => {
    let map = updateLibraryDefault({}, 'av', { defaultView: 'folders' });
    expect(map).toEqual({ av: { defaultView: 'folders' } });
    map = updateLibraryDefault(map, 'av', { defaultSort: 'release', defaultSortDirection: 'asc' });
    expect(map).toEqual({ av: { defaultView: 'folders', defaultSort: 'release', defaultSortDirection: 'asc' } });
    map = updateLibraryDefault(map, 'av', { defaultSort: 'seed' });
    expect(map).toEqual({ av: { defaultView: 'folders', defaultSort: 'seed' } });
    map = updateLibraryDefault(map, 'av', { defaultView: '', defaultSort: '' });
    expect(map).toEqual({});
  });

  it('normalizeAppSettings 保留合法 libraryDefaults 与 release/name 全局默认排序', () => {
    const { settings } = normalizeAppSettings({
      defaultSort: 'release',
      defaultSortDirection: 'desc',
      libraryDefaults: {
        av: { defaultView: 'folders', defaultSort: 'name', defaultSortDirection: 'asc' },
        invalid: { defaultView: 'performers' },
      },
    });
    expect(settings.defaultSort).toBe('release');
    expect(settings.libraryDefaults).toEqual({
      av: { defaultView: 'folders', defaultSort: 'name', defaultSortDirection: 'asc' },
    });
    expect(normalizeAppSettings({ defaultSort: 'name' }).settings.defaultSort).toBe('name');
  });
});

describe('libraryDefaults 实例持久化与同步', () => {
  const stage = (patch: Partial<AppSettings> = {}) => {
    const store = createSettingsStore(SETTINGS_KEY, { ...normalizeAppSettings({}).settings, ...patch });
    const changed = vi.fn();
    return { store, changed };
  };

  it('仅发送变更的媒体库，清除媒体库时发送 null 且服务端裁空后不会复活', async () => {
    const requests: unknown[] = [];
    let serverDefaults: Record<string, unknown> = {
      movies: { defaultSort: 'rating', defaultSortDirection: 'desc' },
    };
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}')) as { browsePreferences?: { libraryDefaults?: Record<string, unknown> } };
      requests.push(body);
      const patch = body.browsePreferences?.libraryDefaults ?? {};
      const next = { ...serverDefaults };
      for (const [id, value] of Object.entries(patch)) {
        if (value === null) delete next[id];
        else next[id] = value;
      }
      serverDefaults = next;
      return {
        ok: true,
        status: 200,
        json: async () => ({ browsePreferences: { libraryDefaults: serverDefaults } }),
      };
    });
    vi.stubGlobal('fetch', fetchMock);

    // 本地旧缓存中有 av，服务端有 movies；首次同步应以服务端为准且不把旧本地 av 误当 legacy 上传。
    const { store, changed } = stage({ libraryDefaults: { av: { defaultView: 'folders' } } });
    applySyncedSettings({ browsePreferences: { libraryDefaults: { movies: { defaultSort: 'rating', defaultSortDirection: 'desc' } } } }, changed, store);
    await Promise.resolve();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(store.value.libraryDefaults).toEqual({ movies: { defaultSort: 'rating', defaultSortDirection: 'desc' } });

    // 修改 av：只发送 av，不覆写 movies。
    store.value.libraryDefaults = updateLibraryDefault(store.value.libraryDefaults, 'av', { defaultView: 'folders', defaultSort: 'release' });
    store.save();
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(requests.at(-1)).toEqual({
      browsePreferences: { libraryDefaults: { av: { defaultView: 'folders', defaultSort: 'release' } } },
    });
    expect(store.value.libraryDefaults).toEqual({
      movies: { defaultSort: 'rating', defaultSortDirection: 'desc' },
      av: { defaultView: 'folders', defaultSort: 'release' },
    });

    // 清除 av：发送 { av: null }，服务端裁剪后本地保持清除状态且保留 movies。
    store.value.libraryDefaults = updateLibraryDefault(store.value.libraryDefaults, 'av', { defaultView: '', defaultSort: '' });
    store.save();
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(requests.at(-1)).toEqual({
      browsePreferences: { libraryDefaults: { av: null } },
    });
    expect(store.value.libraryDefaults).toEqual({
      movies: { defaultSort: 'rating', defaultSortDirection: 'desc' },
    });

    // 非可空映射 pageSizes 删除键时不会发出 null。
    store.value.pageSizes = { tableA: 50 };
    store.save();
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(requests.at(-1)).toEqual({ browsePreferences: { pageSizes: { tableA: 50 } } });
    const countBefore = requests.length;
    store.value.pageSizes = {};
    store.save();
    await new Promise(resolve => setTimeout(resolve, 0));
    const lastPageSizes = (requests.at(-1) as { browsePreferences?: { pageSizes?: Record<string, unknown> } } | undefined)?.browsePreferences?.pageSizes;
    expect(requests.length === countBefore || (lastPageSizes && !Object.values(lastPageSizes).includes(null))).toBe(true);
  });
});

describe('resolveLibrarySortPreference 与目录排序解析', () => {
  const settings = {
    defaultSort: 'new',
    defaultSortDirection: 'asc',
    libraryDefaults: {
      av: { defaultSort: 'release' },
      docs: { defaultSort: 'name', defaultSortDirection: 'asc' as const },
      shuffleLib: { defaultSort: 'seed', defaultSortDirection: 'asc' as const },
      viewOnly: { defaultView: 'folders' as const },
    },
  };

  it('覆盖库优先、未覆盖库继承全局、release 默认 desc、seed 无方向', () => {
    expect(resolveLibrarySortPreference(settings, '')).toEqual({ defaultSort: 'new', defaultSortDirection: 'asc' });
    expect(resolveLibrarySortPreference(settings, 'viewOnly')).toEqual({ defaultSort: 'new', defaultSortDirection: 'asc' });
    expect(resolveLibrarySortPreference(settings, 'av')).toEqual({ defaultSort: 'release', defaultSortDirection: 'desc' });
    expect(resolveLibrarySortPreference(settings, 'docs')).toEqual({ defaultSort: 'name', defaultSortDirection: 'asc' });
    expect(resolveLibrarySortPreference(settings, 'shuffleLib')).toEqual({ defaultSort: 'seed', defaultSortDirection: '' });
  });

  it('显式 URL sort/dir 始终优先于按库默认和全局默认', () => {
    expect(resolveSort(null, null, settings, undefined, 'av')).toEqual({ sort: 'release', dir: 'desc' });
    expect(resolveSort('rating', null, settings, undefined, 'av')).toEqual({ sort: 'rating', dir: 'desc' });
    expect(resolveSort('release', 'asc', settings, undefined, 'av')).toEqual({ sort: 'release', dir: 'asc' });
    expect(resolveSort('seed', 'desc', settings, undefined, 'av')).toEqual({ sort: 'seed', dir: '' });

    const initial = initialCatalogFilters({ pathname: '/', search: '' }, settings, () => 's1', 'av');
    expect([initial.sort, initial.dir]).toEqual(['release', 'desc']);
    const overridden = initialCatalogFilters({ pathname: '/', search: '?sort=name&dir=asc' }, settings, () => 's1', 'av');
    expect([overridden.sort, overridden.dir]).toEqual(['name', 'asc']);
    const reset = resetCatalogFilters(overridden, settings, () => 's2', 'docs');
    expect([reset.sort, reset.dir]).toEqual(['name', 'asc']);
  });
});

describe('默认启动视图与文件夹切换非困住语义', () => {
  const settings = {
    defaultSort: 'seed',
    defaultSortDirection: '',
    libraryDefaults: {
      av: { defaultView: 'folders' as const },
      movies: { defaultView: 'catalog' as const },
    },
  };

  it('按媒体库生成默认落点地址', () => {
    expect(resolveLibraryDefaultView(settings, 'av')).toBe('folders');
    expect(resolveLibraryDefaultView(settings, 'movies')).toBe('catalog');
    expect(resolveLibraryDefaultView(settings, '')).toBe('');
    expect(libraryLandingHref(settings, 'av')).toBe('/?browse=folders');
    expect(libraryLandingHref(settings, 'movies')).toBe('/');
    expect(libraryLandingHref(settings, '')).toBe('/');
  });

  it('文件夹默认库访问裸 / 进入文件夹模式，点关闭切到 ?browse=catalog 不被拉回，排序后仍保持关闭', () => {
    expect(resolveCatalogBrowse('/', '', settings, 'av')).toBe('folders');
    expect(isFolderBrowseActive('/', '', settings, 'av')).toBe(true);

    // 关闭文件夹模式 -> ?browse=catalog
    const offPatch = folderTogglePatch('/', '', settings, 'av');
    expect(offPatch).toEqual({ browse: 'catalog', folder: null, folder_recursive: null });
    const offHref = folderHref({ pathname: '/', search: '' }, offPatch);
    expect(offHref).toBe('/?browse=catalog');
    expect(isFolderBrowseActive('/', '?browse=catalog', settings, 'av')).toBe(false);
    expect(resolveCatalogBrowse('/', '?browse=catalog', settings, 'av')).toBe('catalog');

    // 在关闭状态下保留 browse=catalog，切换排序后不会被默认视图拉回文件夹模式
    const catalogState = initialCatalogFilters({ pathname: '/', search: '?browse=catalog&sort=rating' }, settings, () => 's', 'av');
    expect(catalogState.browse).toBe('catalog');
    expect(homePath(catalogState)).toContain('browse=catalog');
    expect(isFolderBrowseActive('/', '?browse=catalog&sort=rating', settings, 'av')).toBe(false);

    // 再次点开文件夹模式 -> ?browse=folders
    const onPatch = folderTogglePatch('/', '?browse=catalog&sort=rating', settings, 'av');
    expect(onPatch).toEqual({ browse: 'folders' });
    expect(folderHref({ pathname: '/', search: '?browse=catalog&sort=rating' }, onPatch)).toBe('/?browse=folders&sort=rating');
    expect(isFolderBrowseActive('/', '?browse=folders&sort=rating', settings, 'av')).toBe(true);

    // 非首页路径或带显式筛选的首页不强行进入文件夹模式
    expect(isFolderBrowseActive('/unseen', '', settings, 'av')).toBe(false);
    expect(isFolderBrowseActive('/', '?q=test', settings, 'av')).toBe(false);
    expect(isFolderBrowseActive('/', '?jav=1', settings, 'av')).toBe(false);
  });

  it('非文件夹默认库开关保持干净的裸地址 /', () => {
    expect(isFolderBrowseActive('/', '', settings, 'movies')).toBe(false);
    expect(folderTogglePatch('/', '', settings, 'movies')).toEqual({ browse: 'folders' });
    const offPatch = folderTogglePatch('/', '?browse=folders&folder=root-1', settings, 'movies');
    expect(offPatch).toEqual({ browse: null, folder: null, folder_recursive: null });
    expect(folderHref({ pathname: '/', search: '?browse=folders&folder=root-1' }, offPatch)).toBe('/');
    expect(resolveCatalogBrowse('/', '?browse=catalog', settings, 'movies')).toBe('');
  });

  it('单根目录且含子目录时返回该根目录用于自动展开，加载中不闪现根目录胶囊', () => {
    const folder = (id: string, has_children: boolean): MediaFolder => ({
      id, location: 'local', path: `/media/${id}`, name: id, parent: null, root: id, videos: 10, files: 10, has_children,
    });
    const root = folder('av', true);
    const child = folder('av-child', false);
    const page = (children: MediaFolder[]): FolderPage => ({
      roots: [root], children, ancestors: [], selected: null, matches: [], rule: null, rules_revision: 0, rules: [], conflicts: [],
    });
    expect(singleExpandableRoot([root], '')).toBe('av');
    expect(singleExpandableRoot([root], 'av')).toBe('');
    expect(singleExpandableRoot([folder('av', false)], '')).toBe('');
    expect(singleExpandableRoot([root, folder('movies', true)], '')).toBe('');
    expect(singleExpandableRoot([], '')).toBe('');

    expect(folderHeaderChildren(page([root]), 'av', undefined, true)).toEqual([]);
    expect(folderHeaderChildren(page([root]), 'av', page([child]), false)).toEqual([child]);
    expect(folderHeaderChildren(page([root]), 'av', page([]), false)).toEqual([root]);
    expect(folderHeaderChildren(page([root]), '', undefined, false)).toEqual([root]);
  });

  it('首页搜索提交时退出文件夹模式，清空搜索回到默认视图或保留显式 browse=catalog', () => {
    expect(catalogSearchTarget('星野', 'folders', settings, 'av')).toEqual({
      href: '/?q=%E6%98%9F%E9%87%8E',
      browse: '',
    });
    expect(catalogSearchTarget('', '', settings, 'av')).toEqual({
      href: '/?browse=folders',
      browse: 'folders',
    });
    expect(catalogSearchTarget('', 'catalog', settings, 'av')).toEqual({
      href: '/?browse=catalog',
      browse: 'catalog',
    });
    expect(catalogSearchTarget('', '', settings, 'movies')).toEqual({
      href: '/',
      browse: '',
    });
  });

  it('catalog 与 jav 的排序栏自定义表包含 name，孤立方向会被归一化丢弃', () => {
    expect(SORT_CONTROL_KEYS.catalog).toContain('name');
    expect(SORT_CONTROL_KEYS.jav).toContain('name');
    expect(normalizeLibraryDefault({ defaultSortDirection: 'asc' })).toBeNull();
    expect(normalizeLibraryDefault({ defaultSort: '', defaultSortDirection: 'asc' })).toBeNull();
    expect(normalizeLibraryDefault({ defaultSort: 'seed', defaultSortDirection: 'desc' })).toEqual({ defaultSort: 'seed' });
  });
});

describe('设置覆盖层打开时修改按库默认设置', () => {
  it('在 /settings/playback 覆盖层下改当前库默认排序或视图，底层状态立即更新且关掉覆盖层后重取', async () => {
    const { peachHistory } = await import('../src/history/index');
    const preferencesModule = '../src/application/preferences.js';
    const catalogModule = '../src/application/catalog.js';
    const { installPreferences5, preferencesState } = await import(/* @vite-ignore */ preferencesModule) as {
      installPreferences5: () => void;
      preferencesState: {
        appSettings: AppSettings;
        settingsEffects?: { libraryDefaults: () => boolean };
      };
    };
    const shell = await import('../src/shell/index');
    const { catalogState } = await import(/* @vite-ignore */ catalogModule) as {
      catalogState: { homeHasFeed?: boolean };
    };
    const { applicationEffects } = await import('../src/application/effects');

    sessionStorage.setItem('peach.library', 'av');
    shell.writeShell({
      state: { ...(shell.state ?? {}), sort: 'seed', dir: '', browse: '', folder: '', folder_recursive: '' },
    });
    if (!preferencesState.settingsEffects) installPreferences5();
    preferencesState.appSettings.defaultSort = 'seed';
    preferencesState.appSettings.defaultSortDirection = '';
    preferencesState.appSettings.libraryDefaults = {};
    catalogState.homeHasFeed = false;

    // 模拟从裸 / 打开设置面板（历史停在 /settings/playback 且携带 settingsBackground）
    peachHistory.replace('/settings/playback', {
      settingsBackground: { pathname: '/', search: '', state: null, seq: 1 },
    });

    preferencesState.appSettings.libraryDefaults = {
      av: { defaultView: 'folders', defaultSort: 'release', defaultSortDirection: 'asc' },
    };
    const reloaded = preferencesState.settingsEffects!.libraryDefaults();
    expect(reloaded).toBe(false);
    expect([shell.state!.sort, shell.state!.dir, shell.state!.browse]).toEqual(['release', 'asc', 'folders']);

    // URL 显式指定了 ?sort=rating 时不覆盖 sort，只同步 browse
    peachHistory.replace('/settings/playback', {
      settingsBackground: { pathname: '/', search: '?sort=rating', state: null, seq: 2 },
    });
    shell.state!.sort = 'rating';
    shell.state!.dir = 'desc';
    shell.state!.browse = '';
    preferencesState.settingsEffects!.libraryDefaults();
    expect([shell.state!.sort, shell.state!.dir, shell.state!.browse]).toEqual(['rating', 'desc', 'folders']);

    peachHistory.replace('/', null);
    applicationEffects.dispose();
  });
});
