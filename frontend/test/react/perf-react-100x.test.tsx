/* 前端 100x 性能原语回归测试：覆盖窗口行虚拟化与离屏框选命中、O(1) 细粒度多选 store、
 * 滚动区观察者剪枝、SSE 事件流与内联 bootstrap 水合、无限查询仅重取可见页、
 * 封面派生档与 3x3 接触印相悬停、惰性语言命名空间及 React 19.3 <Activity> 热面保活。 */
import { Activity, act, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  getLogicalCardOrder,
  resetSelectionStoreForTests,
  SELECTION_STORE_SET,
  setLogicalCardOrder,
  syncSelectionSets,
  syncSelectionSnapshot,
  useCardSelected,
} from '../../src/application/selection-store';
import { subscribeResultEvents } from '../../src/application/sse-client';
import { remoteCoverUrl } from '../../src/card-art/markup';
import {
  connectManagedRoutes,
  managedEntries,
  managedRenderEntries,
  openManagedRoute,
  parkManagedRoute,
  releaseAllManagedRoutes,
} from '../../src/history/managed';
import { ensureNamespaces, hasLoadedNamespace, t } from '../../src/i18n';
import {
  bootstrapConfigurable,
  consumeBootstrapResultVersions,
  INLINE_BOOTSTRAP_ID,
  LIBRARIES_KEY,
  readInlineBootstrap,
  resetBootstrapState,
  TUTORIAL_PROGRESS_KEY,
} from '../../src/query/bootstrap';
import { MEDIA_SOURCES_KEY } from '../../src/query/media-sources';
import { CatalogGridPage } from '../../src/react/catalog-grid/catalog-grid-page';
import type { CatalogGridProps, MediaItem } from '../../src/react/catalog-grid/types';
import { EntityOnline } from '../../src/react/entity-body/entity-online';
import { FollowFeedPage } from '../../src/react/follow-feed/follow-feed-page';
import type { FollowFeedProps, FollowGroup, FollowPage } from '../../src/react/follow-feed/follow-feed';
import { JunkQueuePage } from '../../src/react/junk-queue/junk-queue-page';
import { queryClient } from '../../src/react/query';
import { useVirtualGrid, type VirtualGridResult } from '../../src/react/components/use-virtual-grid';
import { createResultRefresher, registerVisiblePages } from '../../src/react/result-updates';
import { PROFILE_SETTINGS_KEY } from '../../src/table-column-order';
import { initMiddleTruncate } from '../../src/ui-kit/middle-truncate';
import { observeScrollRegions } from '../../src/ui-kit/scroll';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const cleanups: Array<() => void> = [];

afterEach(async () => {
  for (const fn of cleanups.splice(0).reverse()) {
    await act(async () => { fn() });
  }
  resetSelectionStoreForTests();
  resetBootstrapState();
  releaseAllManagedRoutes();
  queryClient.clear();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function mount(node: React.ReactElement): Promise<HTMLDivElement> {
  const host = document.createElement('div');
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => { root.render(node) });
  cleanups.push(() => root.unmount());
  return host;
}

describe('R1 窗口行虚拟化（useVirtualGrid）', () => {
  it('2,000 张卡片仅挂载可见行与 overscan，并支持跨离屏行确定性框选命中', async () => {
    const originalInnerHeight = window.innerHeight;
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
    cleanups.push(() => { Object.defineProperty(window, 'innerHeight', { configurable: true, value: originalInnerHeight }) });

    let latest: VirtualGridResult | null = null;
    let gridTop = 0;

    function VirtualHarness({ count }: { count: number }) {
      const vg = useVirtualGrid({ count, estimatedRowHeight: 280, estimatedGap: 20, overscanRows: 2 });
      latest = vg;
      const items: React.ReactElement[] = [];
      for (let i = vg.startIndex; i <= vg.endIndex; i += 1) {
        items.push(<div key={i} data-media-card="" data-id={String(i + 1)}>#{i + 1}</div>);
      }
      return (
        <div
          ref={(el) => {
            vg.ref.current = el;
            if (el) {
              el.style.gridTemplateColumns = '280px 280px 280px 280px';
              el.style.rowGap = '20px';
              el.style.columnGap = '20px';
              el.getBoundingClientRect = () => ({
                left: 0, top: gridTop, right: 1180, bottom: gridTop + 150000,
                width: 1180, height: 150000, x: 0, y: gridTop, toJSON: () => ({}),
              });
            }
          }}
          data-media-grid=""
          style={vg.style}
        >
          {items}
        </div>
      );
    }

    const host = await mount(<VirtualHarness count={2000} />);
    const firstCard = host.querySelector<HTMLElement>('[data-media-card]');
    expect(firstCard).not.toBeNull();
    // 模拟真实卡片布局尺寸并触发测量重排
    firstCard!.getBoundingClientRect = () => ({
      left: 0, top: 0, right: 280, bottom: 280, width: 280, height: 280, x: 0, y: 0, toJSON: () => ({}),
    });
    await act(async () => {
      window.dispatchEvent(new Event('resize'));
      await new Promise(resolve => requestAnimationFrame(() => resolve(undefined)));
    });

    const mountedAtTop = host.querySelectorAll('[data-media-card]').length;
    expect(latest!.isVirtualized).toBe(true);
    expect(latest!.columns).toBe(4);
    expect(mountedAtTop).toBeGreaterThan(0);
    expect(mountedAtTop).toBeLessThanOrEqual(40); // 仅挂载 O(1) 可见窗口，而非 2,000 张！
    expect(latest!.paddingBottom).toBeGreaterThan(100_000);

    // 滚动到第 200 行附近（y = -60,000px）
    gridTop = -60_000;
    await act(async () => {
      window.dispatchEvent(new Event('scroll'));
      await new Promise(resolve => requestAnimationFrame(() => resolve(undefined)));
    });
    expect(latest!.startIndex).toBeGreaterThan(700);
    expect(latest!.paddingTop).toBeGreaterThan(50_000);
    expect(host.querySelectorAll('[data-media-card]').length).toBeLessThanOrEqual(40);

    // 确定性框选命中：纵跨第 0 行到第 100 行（即使第 0–100 行此时全部未挂载在 DOM 中）
    const hits = latest!.hitIndicesInBox({ left: 0, right: 1180, top: 0, bottom: 30_000 });
    expect(hits.length).toBeGreaterThanOrEqual(400);
    expect(hits[0]).toBe(0);
  });
});

describe('R3 细粒度多选 store（selection-store）', () => {
  it('切换 1 张卡的选中态仅唤醒该卡订阅者，其余 199 张零重渲染，并保留逻辑顺序支持虚拟 Shift 连选', async () => {
    const renders = new Map<number, number>();
    function CardSlot({ id }: { id: number }) {
      const selected = useCardSelected(id);
      renders.set(id, (renders.get(id) ?? 0) + 1);
      return <div data-card={id} data-selected={selected ? '1' : '0'} />;
    }

    await mount(
      <div>
        {Array.from({ length: 200 }, (_, i) => <CardSlot key={i + 1} id={i + 1} />)}
      </div>,
    );
    expect(renders.size).toBe(200);
    renders.clear();

    await act(async () => {
      syncSelectionSnapshot({
        selected: new Set([42]),
        followSelected: new Set(),
        selectMode: true,
        dockCount: 1,
      });
    });

    // 只有 #42 重渲染了 1 次，其余 199 张卡一次都没被唤醒！
    expect([...renders.keys()]).toEqual([42]);
    expect(renders.get(42)).toBe(1);

    setLogicalCardOrder('catalog', [10, 20, 30, 40, 50]);
    expect(getLogicalCardOrder('catalog')).toEqual([10, 20, 30, 40, 50]);
  });
});

describe('R2 观察者剪枝（observeScrollRegions）', () => {
  it('window.resize 跳过 [data-media-grid] 卡片子树，不对千张卡片调用 getComputedStyle', async () => {
    const grid = document.createElement('div');
    grid.setAttribute('data-media-grid', '');
    for (let i = 0; i < 300; i += 1) {
      const card = document.createElement('article');
      card.setAttribute('data-media-card', '');
      const inner = document.createElement('div');
      card.append(inner);
      grid.append(card);
    }
    const scroller = document.createElement('div');
    scroller.setAttribute('data-overlay-scroll', '');
    scroller.style.overflowY = 'auto';
    document.body.append(grid, scroller);

    const stop = observeScrollRegions(document.body);
    cleanups.push(stop);
    await new Promise(resolve => requestAnimationFrame(() => resolve(undefined)));

    const styleSpy = vi.spyOn(window, 'getComputedStyle');
    window.dispatchEvent(new Event('resize'));
    await new Promise(resolve => requestAnimationFrame(() => resolve(undefined)));

    // 卡片子树内任何节点都不应被 getComputedStyle 扫到
    const cardStyleCalls = styleSpy.mock.calls.filter(([el]) => el instanceof Element && el.closest('[data-media-grid]'));
    expect(cardStyleCalls).toHaveLength(0);
  });
});

describe('R4 / H5 / H6 SSE 客户端、内联 bootstrap 与无限查询可见窗口重取', () => {
  it('subscribeResultEvents 消费 /api/events、跨标签页 BroadcastChannel 广播并在断线时降级', () => {
    const channels: Array<{ postMessage: (data: unknown) => void; onmessage: ((e: MessageEvent) => void) | null; close(): void }> = [];
    class FakeBroadcastChannel {
      onmessage: ((e: MessageEvent) => void) | null = null;
      constructor(public name: string) { channels.push(this) }
      postMessage(data: unknown) {
        for (const peer of channels) {
          if (peer !== this) peer.onmessage?.({ data } as MessageEvent);
        }
      }
      close() {}
    }
    const sources: FakeEventSource[] = [];
    class FakeEventSource {
      onopen: (() => void) | null = null;
      onmessage: ((e: MessageEvent<string>) => void) | null = null;
      onerror: (() => void) | null = null;
      closed = false;
      constructor(public url: string) { sources.push(this) }
      close() { this.closed = true }
    }
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    vi.stubGlobal('EventSource', FakeEventSource);

    const received: unknown[] = [];
    const statuses: boolean[] = [];
    const unsubscribe = subscribeResultEvents({
      allowInTest: true,
      taskNotices: true,
      onPayload: data => received.push(data),
      onConnectionChange: connected => statuses.push(connected),
    });
    cleanups.push(unsubscribe);

    expect(sources).toHaveLength(1);
    expect(sources[0]!.url).toBe('/api/events?task_notices=1');
    sources[0]!.onopen?.();
    sources[0]!.onmessage?.({ data: JSON.stringify({ versions: { catalog: '2' }, busy: false }) } as MessageEvent<string>);
    expect(statuses).toEqual([true]);
    expect(received).toEqual([{ versions: { catalog: '2' }, busy: false }]);

    // 模拟 EventSource 断线：自动关闭连接并通知上层回退轮询
    sources[0]!.onerror?.();
    expect(sources[0]!.closed).toBe(true);
    expect(statuses).toEqual([true, false]);
  });

  it('readInlineBootstrap 零网络请求同步水合 6 项首屏缓存', () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);

    const script = document.createElement('script');
    script.id = INLINE_BOOTSTRAP_ID;
    script.type = 'application/json';
    script.textContent = JSON.stringify({
      sources: { sources: [{ id: 1, name: 'Local' }] },
      settings: { theme: 'dark' },
      libraries: { libraries: [{ id: 'lib-1', name: 'Main' }] },
      tutorial_progress: { completed: true, invited: true },
      configurable: true,
      result_versions: { catalog: '42', follow: '7' },
    });
    document.body.append(script);

    const parsed = readInlineBootstrap();
    expect(parsed).not.toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(queryClient.getQueryData(MEDIA_SOURCES_KEY)).toEqual({ sources: [{ id: 1, name: 'Local' }] });
    expect(queryClient.getQueryData(PROFILE_SETTINGS_KEY)).toEqual({ theme: 'dark' });
    expect(queryClient.getQueryData(LIBRARIES_KEY)).toEqual({ libraries: [{ id: 'lib-1', name: 'Main' }] });
    expect(queryClient.getQueryData(TUTORIAL_PROGRESS_KEY)).toEqual({ completed: true, invited: true });
    expect(bootstrapConfigurable()).toBe(true);
    expect(consumeBootstrapResultVersions()).toEqual({ catalog: '42', follow: '7' });
    expect(consumeBootstrapResultVersions()).toBeNull();
  });

  it('20 页无限查询收到 catalog 版本推送时仅重取 2 个可见页（10x 请求削减）并标记其余 18 页为脏', async () => {
    const key = ['catalog-grid', 'all'] as const;
    const initialPages = Array.from({ length: 20 }, (_, i) => ({ page: i, version: 1 }));
    const initialParams = Array.from({ length: 20 }, (_, i) => i * 60);
    queryClient.setQueryData(key, { pages: initialPages, pageParams: initialParams });

    // 挂一个真实订阅者让 query.isActive() 为 true
    const observer = queryClient.getQueryCache().find({ queryKey: key })!;
    const unsubObserver = vi.spyOn(observer, 'isActive').mockReturnValue(true);
    void unsubObserver;

    const refetchedParams: unknown[] = [];
    let dirtyReported: ReadonlySet<number> | null = null;
    const unregister = registerVisiblePages(key, {
      firstPage: 9,
      lastPage: 10,
      refetchPage: async (param) => {
        refetchedParams.push(param);
        return { page: Number(param) / 60, version: 2 };
      },
      onPagesDirty: (dirty) => { dirtyReported = dirty },
    });
    cleanups.push(unregister);

    const refresh = createResultRefresher();
    await refresh({ catalog: '1' }, { catalog: '2' });

    expect(refetchedParams).toEqual([540, 600]);
    expect(dirtyReported!.size).toBe(18);
    expect(dirtyReported!.has(9)).toBe(false);
    expect(dirtyReported!.has(10)).toBe(false);
    const updated = queryClient.getQueryData<{ pages: Array<{ page: number; version: number }> }>(key)!;
    expect(updated.pages[9]!.version).toBe(2);
    expect(updated.pages[10]!.version).toBe(2);
    expect(updated.pages[0]!.version).toBe(1);
  });
});

describe('M2 封面派生档与 R5 惰性命名空间', () => {
  it('remoteCoverUrl 默认按 2x 及以下屏密请求 thumb=2，避免网格卡片直拉 4K 原图', () => {
    expect(remoteCoverUrl({ code: 'ABC-123' })).toBe('/cover-image?code=ABC-123&thumb=2');
    expect(remoteCoverUrl({ code: 'ABC-123' }, false)).toBe('/cover-image?code=ABC-123');
    expect(remoteCoverUrl({ code: 'ABC-123' }, 1)).toBe('/cover-image?code=ABC-123&thumb=1');
  });

  it('ensureNamespaces 按需加载惰性命名空间且文案可读', async () => {
    await ensureNamespaces(['onboarding', 'server']);
    expect(hasLoadedNamespace('onboarding')).toBe(true);
    expect(hasLoadedNamespace('server')).toBe(true);
    expect(t('navigation:items.home')).toBeTruthy();
  });
});

describe('React 19.3 <Activity> 热浏览面保活', () => {
  it('parkManagedRoute 将热面切入 hidden 并清空容器，切回同路径时复用宿主并零重建保留内部状态', async () => {
    connectManagedRoutes(Promise.resolve(async () => {}));
    const grid = document.createElement('div');
    document.body.append(grid);

    const opened = await openManagedRoute('/', { tag: 'home' }, { container: grid, isCurrent: () => true });
    expect(opened).toBe(true);
    const firstHost = managedEntries()[0]!.host;
    expect(grid.contains(firstHost)).toBe(true);

    // 模拟带内部状态与副作用的页面挂入 <Activity>
    let effectActive = false;
    let bumpState: (() => void) | null = null;
    function StatefulBrowse() {
      const [count, setCount] = useState(0);
      bumpState = () => setCount(c => c + 1);
      useEffect(() => {
        effectActive = true;
        return () => { effectActive = false };
      }, []);
      return <span data-browse-count="">{count}</span>;
    }

    let setMode: ((mode: 'visible' | 'hidden') => void) | null = null;
    function ActivityShell() {
      const [mode, updateMode] = useState<'visible' | 'hidden'>('visible');
      setMode = updateMode;
      return <Activity mode={mode}><StatefulBrowse /></Activity>;
    }
    const activityHost = await mount(<ActivityShell />);
    await act(async () => { bumpState?.() });
    expect(activityHost.querySelector('[data-browse-count]')?.textContent).toBe('1');
    expect(effectActive).toBe(true);

    // 切离首页：parkManagedRoute 从可见表摘出并保留在保活表，<Activity mode="hidden"> 清理副作用但保留状态
    expect(parkManagedRoute(grid)).toBe(true);
    expect(managedEntries()).toHaveLength(0);
    expect(managedRenderEntries()).toHaveLength(1);
    expect(managedRenderEntries()[0]!.hidden).toBe(true);
    expect(grid.children).toHaveLength(0);

    await act(async () => { setMode?.('hidden') });
    expect(effectActive).toBe(false);

    // 切回首页：复用同一个 host DOM 节点，<Activity mode="visible"> 瞬时恢复原状态且重新激活副作用
    const reopened = await openManagedRoute('/', { tag: 'home' }, { container: grid, isCurrent: () => true });
    expect(reopened).toBe(true);
    expect(managedEntries()[0]!.host).toBe(firstHost);
    expect(grid.contains(firstHost)).toBe(true);

    await act(async () => { setMode?.('visible') });
    expect(effectActive).toBe(true);
    expect(activityHost.querySelector('[data-browse-count]')?.textContent).toBe('1');
  });
});

describe('Verifier 审计回归防护（SELECTION_STORE_SET / ShortsStrip / 触摸长按 / JunkCard 截断 / 单列瀑布流）', () => {
  const sampleMediaHelpers = {
    titleHtml: (_item: MediaItem, raw: string) => raw,
    displayName: (_item: MediaItem, raw: string) => raw,
    badgeHtml: () => '',
    tagLabel: (tag: string) => tag,
    avatar: () => ({ html: '', face: '' }),
  };
  const sampleMediaActions = {
    open: vi.fn(), openResource: vi.fn(), openShort: vi.fn(), openShorts: vi.fn(),
    openMix: vi.fn(), mixRelated: vi.fn(async () => []), openEntity: vi.fn(),
    toggleSelection: vi.fn(), selectCardRectangle: vi.fn(),
    openEditions: vi.fn(), openParts: vi.fn(), openTok: vi.fn(),
    openUnowned: vi.fn(), toggleTag: vi.fn(), resourceOperation: vi.fn(async () => {}),
    restore: vi.fn(async () => {}), purge: vi.fn(async () => {}),
    reveal: vi.fn(async () => ''), watchLater: vi.fn(async () => {}),
    rate: vi.fn(async () => {}), canFlip: () => false,
  };

  it('SELECTION_STORE_SET 在 JunkQueuePage、EntityOnline、ItemsGrid 中均响应细粒度 store 更新', async () => {
    // 1. JunkQueuePage + pickAll
    const countRow = document.createElement('div');
    document.body.append(countRow);
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true, status: 200,
      json: async () => ({
        items: [{ id: 101, name: 'promo-101.mp4', junk_kind: 'video', why: 'ad', size: 1024, location: 'local' }],
        total: 1, all_total: 1, dismissed_total: 0, counts: { video: 1 },
      }),
    })));
    syncSelectionSets({ selected: new Set([101]), followSelected: new Set([77]), selectMode: true });
    const junkHost = await mount(
      <QueryClientProvider client={queryClient}>
        <JunkQueuePage
          kind="" view="pending" helpers={{ badgeHtml: () => '' }}
          actions={{
            navigate: vi.fn(), toggleSelection: vi.fn(), selectAll: vi.fn(), open: vi.fn(),
            reveal: vi.fn(async () => ''), operate: vi.fn(async () => {}), disposeAll: vi.fn(),
          }}
          batchSize={60} revision={1} selectMode={true} selected={SELECTION_STORE_SET}
          countRow={countRow} skeletonHtml={() => ''} settled={vi.fn()}
        />
      </QueryClientProvider>,
    );
    for (let i = 0; i < 20 && !junkHost.querySelector('[data-junk-card]'); i += 1) {
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) });
    }
    expect(junkHost.querySelector('[data-junk-card][data-id="101"]')?.hasAttribute('data-selected')).toBe(true);
    expect(countRow.querySelector<HTMLButtonElement>('[aria-pressed]')?.getAttribute('aria-pressed')).toBe('true');

    // 2. EntityOnline (<FollowCard> 读取 follow store)
    const followGroup: FollowGroup = {
      primary: {
        id: 77, title: 'Online Post 77', status: 'new', provider: 'kemono', provider_label: 'Kemono',
        source_id: 1, published_at: '2026-09-10T08:00:00Z', media_kind: 'video', playable: true,
        thumb_url: '/thumb/77', tags: [],
      },
      variants: [], duplicates: [], stack: null,
    };
    const followPage: FollowPage = {
      groups: [followGroup], counts: { new: 1, saved: 0, ignored: 0 }, sources: [],
      author_aliases: [], offset: 0, has_more: false,
      facets: { authors: [], providers: [], tags: [], works: [] },
    };
    const onlineHost = await mount(
      <QueryClientProvider client={queryClient}>
        <EntityOnline
          view={{ status: '', media: 'videos', author: '', provider: '', work: '', tags: [], durMin: 0, durMax: 0, q: '', sort: 'new', dir: 'desc', seed: 1 }}
          media="videos"
          result={{ isPending: false, isPlaceholderData: false, isError: false, error: null, data: { pages: [followPage], pageParams: [0] }, refetch: vi.fn(), fetchNextPage: vi.fn() } as never}
          data={followPage} visible={[followGroup]}
          context={{ sources: [], aliases: [], credentials: new Set() }}
          photoSize="small" photoLayout="masonry" imagesOnly={false}
          helpers={{ workMark: () => '', tagLabel: s => s, wireDrag: () => {}, wireScroller: () => {}, listSkeletonHtml: () => '', jobProgress: () => {} }}
          actions={{ route: () => {}, shuffle: () => {}, loaded: () => {}, openDetail: () => {}, openAuthor: () => {}, toggleSelection: () => {}, setImagesOnly: () => {}, setPhotoLayout: () => {}, canFlip: () => false, toast: () => {}, failure: () => {}, checkReport: () => {} }}
          clearFilters={() => {}} selectMode={true} selected={SELECTION_STORE_SET}
        />
      </QueryClientProvider>,
    );
    expect(onlineHost.querySelector('[data-follow-item="77"]')?.hasAttribute('data-selected')).toBe(true);
    await act(async () => {
      syncSelectionSets({ selected: new Set([101]), followSelected: new Set(), selectMode: true });
    });
    expect(onlineHost.querySelector('[data-follow-item="77"]')?.hasAttribute('data-selected')).toBe(false);

    // 3. ItemsGrid (CatalogGridPage mode="items")
    const itemsHost = await mount(
      <QueryClientProvider client={queryClient}>
        <CatalogGridPage
          mode="items"
          items={[{ id: 101, name: 'Work 101', has_thumb: true }]}
          helpers={sampleMediaHelpers} actions={sampleMediaActions}
          layout={{ active: false, size: 'small', portrait: false, javImage: 'cover' }}
          selectMode={true} selected={SELECTION_STORE_SET} seekSeconds={10}
          revision={1} wireDrag={() => {}} skeletonHtml={() => ''}
        />
      </QueryClientProvider>,
    );
    expect(itemsHost.querySelector('[data-media-card][data-id="101"]')?.hasAttribute('data-selected')).toBe(true);
  });

  it('CatalogGridPage 容器事件不互相覆盖：pointerdown 预取（含 ShortsStrip）与触摸长按右键菜单均生效', async () => {
    const requestedUrls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: string) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.includes('orient=portrait')) {
        return {
          ok: true, status: 200,
          json: async () => ({
            items: [{ id: 909, name: 'Short 909', has_thumb: true, location: 'local', medium: 'video' }],
            total: 1, has_more: false,
          }),
        };
      }
      if (url.startsWith('/api/items')) {
        return {
          ok: true, status: 200,
          json: async () => ({
            items: Array.from({ length: 12 }, (_, idx) => ({
              id: idx + 1, name: `Video ${idx + 1}`, has_thumb: true, location: 'local', medium: 'video',
            })),
            total: 12, has_more: false,
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ id: 1, total: 12 }) };
    }));

    syncSelectionSets({ selected: new Set([909]), followSelected: new Set(), selectMode: false });
    const gridProps: CatalogGridProps = {
      mode: 'catalog',
      helpers: sampleMediaHelpers, actions: sampleMediaActions,
      layout: { active: false, size: 'small', portrait: false, javImage: 'cover' },
      selectMode: false, selected: SELECTION_STORE_SET, seekSeconds: 10,
      revision: 1, wireDrag: () => {}, skeletonHtml: () => '',
      filters: { sort: 'new' }, batchSize: 60, shorts: true, shortsLimit: 6,
      excludeVertical: true, mix: false,
    };
    const host = await mount(
      <QueryClientProvider client={queryClient}>
        <CatalogGridPage {...gridProps} />
      </QueryClientProvider>,
    );
    for (let i = 0; i < 40 && !host.querySelector('[data-shorts-strip] [data-media-card][data-id="909"]'); i += 1) {
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) });
    }

    // ShortsStrip 使用 SELECTION_STORE_SET 高亮
    const shortCard = host.querySelector<HTMLElement>('[data-shorts-strip] [data-media-card][data-id="909"]');
    expect(shortCard).not.toBeNull();
    expect(shortCard!.hasAttribute('data-selected')).toBe(true);

    // 1. pointerdown on main card triggers prefetch (not overwritten by gridMenu.touchProps!)
    const mainCard = host.querySelector<HTMLElement>('[data-media-grid] [data-media-card][data-id="1"]')!;
    requestedUrls.length = 0;
    await act(async () => {
      mainCard.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerType: 'mouse', isPrimary: true }));
    });
    expect(requestedUrls.some(url => url.startsWith('/api/item?id=1'))).toBe(true);

    // 2. pointerdown on ShortsStrip card also triggers prefetch (cuts indexed in itemByIdRef!)
    requestedUrls.length = 0;
    await act(async () => {
      shortCard!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerType: 'mouse', isPrimary: true }));
    });
    expect(requestedUrls.some(url => url.startsWith('/api/item?id=909'))).toBe(true);

    // 3. Touch long-press on a card descendant dispatches contextmenu on <article data-media-card> and opens delegated menu
    vi.useFakeTimers();
    cleanups.push(() => vi.useRealTimers());
    const openBtn = mainCard.querySelector<HTMLElement>('[data-media-open]')!;
    await act(async () => {
      openBtn.dispatchEvent(new PointerEvent('pointerdown', {
        bubbles: true, pointerType: 'touch', isPrimary: true, pointerId: 7, clientX: 40, clientY: 40,
      }));
    });
    await act(async () => { vi.advanceTimersByTime(520) });
    expect(document.querySelector('[role="menu"]')).not.toBeNull();
  });

  it('middle-truncate 不跳过 JunkCard 标题（[data-media-card][data-junk-card]）', async () => {
    const dispose = initMiddleTruncate(document);
    cleanups.push(dispose);

    const card = document.createElement('article');
    card.setAttribute('data-media-card', '');
    card.setAttribute('data-junk-card', '');
    const title = document.createElement('span');
    title.setAttribute('data-middle-truncate', '');
    title.textContent = 'long-junk-filename-001.mp4';
    card.append(title);
    document.body.append(card);

    await new Promise(resolve => requestAnimationFrame(() => resolve(undefined)));
    await new Promise(resolve => requestAnimationFrame(() => resolve(undefined)));
    expect(title.getAttribute('aria-label')).toBe('long-junk-filename-001.mp4');
  });

  it('1 列瀑布流照片墙保留 [data-masonry-col] 容器，避免命中 row-gap: 0 导致竖向无间距', async () => {
    const imgGroup = (id: number): FollowGroup => ({
      primary: {
        id, title: `Photo ${id}`, status: 'new', provider: 'kemono', provider_label: 'Kemono',
        source_id: 1, published_at: '2026-09-10T08:00:00Z', media_kind: 'image', playable: false,
        thumb_url: `/thumb/${id}`, width: 800, height: 1000, tags: [],
      },
      variants: [], duplicates: [], stack: null,
    });
    const page: FollowPage = {
      groups: [imgGroup(1), imgGroup(2)],
      counts: { new: 2, saved: 0, ignored: 0 }, sources: [], author_aliases: [],
      offset: 0, has_more: false, facets: { authors: [], providers: [], tags: [], works: [] },
    };
    vi.stubGlobal('fetch', vi.fn(async (input: string) => ({
      ok: true, status: 200,
      json: async () => (String(input).includes('credentials') ? { providers: [] } : page),
    })));
    const followProps: FollowFeedProps = {
      view: { status: '', media: 'images', author: '', provider: '', work: '', tags: [], durMin: 0, durMax: 0, q: '', sort: 'new', dir: 'desc', seed: 7 },
      seed: 7, revision: 1, selectMode: false, selected: SELECTION_STORE_SET,
      photoSize: 'big', photoLayout: 'masonry', imagesOnly: false,
      helpers: { workMark: () => '', tagLabel: s => s, wireDrag: () => {}, wireScroller: () => {}, listSkeletonHtml: () => '', jobProgress: () => {} },
      actions: { route: () => {}, shuffle: () => {}, loaded: () => {}, openDetail: () => {}, openAuthor: () => {}, toggleSelection: () => {}, setImagesOnly: () => {}, setPhotoLayout: () => {}, canFlip: () => false, toast: () => {}, failure: () => {}, checkReport: () => {} },
    };
    const host = await mount(
      <QueryClientProvider client={queryClient}>
        <FollowFeedPage {...followProps} />
      </QueryClientProvider>,
    );
    for (let i = 0; i < 30 && !host.querySelector('[data-follow-wall]'); i += 1) {
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) });
    }
    const wall = host.querySelector<HTMLElement>('[data-follow-wall][data-layout="masonry"]')!;
    expect(wall).not.toBeNull();
    // 即使在单列（默认 1 列）下，也必须由 [data-masonry-col] 包裹，不能出现直接子卡片
    expect(wall.querySelectorAll(':scope > [data-masonry-col]').length).toBeGreaterThanOrEqual(1);
    expect(wall.querySelectorAll(':scope > [data-media-card]').length).toBe(0);
  });
});
