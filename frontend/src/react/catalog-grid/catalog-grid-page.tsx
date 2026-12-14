/* 馆藏卡片网格：目录与回收站（由路由树画进 `#grid`）、资料页作品区、详情页的接着看。
 *
 * 取数、排法与续页都在这里；打开、选择、稍后看与回收站操作是壳递进来的动作。换筛选或壳要求
 * 重读时查询换键；筛选与排序控件常驻，等待新结果时只在网格铺共用骨架。
 * 内容与骨架交叉淡化；数据到达即可呈现，缓存命中时直接落内容。
 *
 * 网格每接一页经 `onCount` 报一次总数与显示的卡数，读数画在首页筛选条（`catalog-filter` 岛）的
 * 下排。无限滚动见下面的 `LoadMore`：哨兵进入视口下方一屏
 * 内自动取下一页，点它等于手动取；失败在哨兵后面留一条可重试的 Note，之后只有手动才重试。 */
import {
  Fragment, Suspense, ViewTransition, lazy, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
  type ComponentProps, type PointerEvent, type ReactNode, type RefObject,
} from 'react';
import { useInfiniteQuery, useQuery, type InfiniteData, type QueryKey } from '@tanstack/react-query';
import { mergeProps } from 'react-aria';
import { mixFace as mixArtwork, mixLabel, relayoutCovers, wireHoverContainer, type Artwork } from '@peach/card-art';
import { isOverlayPath, peachHistory } from '@peach/history';
import { requestErrorMessage } from '@peach/legacy/core';
import { activityStatusHtml, LOAD_MORE_STATUS } from '@peach/legacy/ui';

import { apiGet } from '../../api';
import { PLAYBACK_PROGRESS_EVENT, type PlaybackProgress } from '../../player/telemetry';
import { LOAD_MORE_MARGIN, RetryNote } from '../components/grid-reveal';
import { SkeletonContent } from '../components/skeleton-content';
import { CatalogColumnFilterChips } from '../components/column-filter-chips';
import { cardRatio, MediaCard, MediaGridDelegationContext, type MediaCardVariant, type MediaGridDelegation } from '../components/media-card';
import { ArtErrorDelegationContext, createArtErrorRegistry, type ArtErrorRegistry } from '../components/art-slot';
import { useMediaContextMenu } from '../components/media-actions';
import { useVirtualGrid, type VirtualGridBox, type VirtualGridMetrics } from '../components/use-virtual-grid';
import { MIX_FLIP_FACES, MixCard } from '../components/mix-card';
import {
  SHORTS_BATCH, arrangeTiles, catalogCardProps, catalogListScope, catalogParams, catalogQuery, catalogSummary, collapseGroups, entityQuery, latestCatalogPages, mixHasPicture,
  replaceCatalogItem, shortsBoundaries, shortsParams, splitSections, type GridPage, type ShortsCut, type Tile,
} from './catalog-grid';
import type { CatalogGridProps, MediaCardLayout, MediaCardHelpers, MediaItem, MediaPage } from './types';
import { catalogListChunk, videoWallChunk } from './catalog-chunks';
import type { VideoWall as VideoWallComponent } from '../video-wall/video-wall';
import type { CatalogListPage as CatalogListPageComponent } from './catalog-list-page';
import { finiteWallFilters, wallHasCover } from '../video-wall/wall-predicate';
import { wallEmpty } from '../video-wall/wall-empty';
import { EmptyStateView } from '../components/empty-state';
import { LibraryCompletionPrompt, meteredPreviewIds, missingPreviewIds } from '../library-processing/library-completion';
import { useCatalogView } from './catalog-view';
import { queryClient } from '../query';
import { registerVisiblePages } from '../result-updates';
import { prefetchItemIntent } from '../item-detail/item-detail';
import { prefetchEntityIntent } from '../entity-page/entity-page';
import { preloadStageChunk } from '../router/resident-chunks';
import { preloadRouteByPath } from '../router/managed-routes';
import { useCatalogListPosition } from './catalog-list-position';
import { catalogColumns } from './catalog-table-columns';
import { ensureNamespaces, hasLoadedNamespace, localeVersion, subscribeLocales, t } from '../../i18n';
import { useRectangleSelection } from '../components/rectangle-selection';
import { SELECTION_STORE_SET, setLogicalCardOrder } from '../../application/selection-store';

const LazyVideoWall = lazy(async () => ({ default: (await videoWallChunk.preload()).VideoWall }));
const LazyCatalogListPage = lazy(async () => ({ default: (await catalogListChunk.preload()).CatalogListPage }));

function VideoWallHost(props: ComponentProps<typeof VideoWallComponent>) {
  if (videoWallChunk.loaded()) {
    const { VideoWall } = videoWallChunk.get();
    return <VideoWall {...props} />;
  }
  return <Suspense fallback={null}><LazyVideoWall {...props} /></Suspense>;
}

function CatalogListHost(props: ComponentProps<typeof CatalogListPageComponent>) {
  if (catalogListChunk.loaded()) {
    const { CatalogListPage } = catalogListChunk.get();
    return <CatalogListPage {...props} />;
  }
  return <Suspense fallback={null}><LazyCatalogListPage {...props} /></Suspense>;
}

const prefersReducedMotion = (): boolean =>
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function CatalogGridPage(props: CatalogGridProps) {
  const view = useCatalogView();
  const [position, setPosition] = useCatalogListPosition(catalogListScope(props));
  const vtMode = prefersReducedMotion() ? 'none' : 'auto';
  if (props.mode === 'items') return <ItemsGrid {...props} />;
  const key = props.mode === 'entity'
    ? `entity:${props.entityKey || ''}:${props.revision}`
    : `catalog:${catalogParams(props.filters || {}, !!props.excludeVertical)}:${props.batchSize || 60}:${props.revision}`;
  if (view === 'list' && !props.wall) {
    return (
      <ViewTransition default="none" enter={vtMode} exit={vtMode}>
        <CatalogListHost key={key} {...props} position={position} setPosition={setPosition} />
      </ViewTransition>
    );
  }
  const scope = props.mode === 'entity' ? 'entity' : `catalog:${!!props.wall}`;
  const encoded = position.filters.column_filters;
  return (
    <ViewTransition default="none" enter={vtMode} exit={vtMode}>
      <GridBody key={scope} {...catalogCardProps(props, encoded)}
        filterBar={!props.wall && encoded ? <CatalogColumnFilterChips encoded={encoded} columns={catalogColumns} tagLabel={props.helpers.tagLabel}
          onChange={next => {
            const filters: Record<string, string> = next ? { column_filters: next } : {};
            setPosition(current => ({ ...current, filters, pagination: { ...current.pagination, pageIndex: 0 } }));
          }} /> : undefined} />
    </ViewTransition>
  );
}

function Icon({ name }: { name: string }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><use href={`#i-${name}`} /></svg>;
}

/** 元信息按实际网格列数选择固定或自然高度。 */
function MediaGrid({ children, selectMode }: { children: ReactNode; selectMode?: boolean }) {
  const grid = useRef<HTMLDivElement>(null);
  const [single, setSingle] = useState(false);
  useLayoutEffect(() => {
    const node = grid.current;
    if (!node) return;
    const measure = () => setSingle(getComputedStyle(node).gridTemplateColumns.split(' ').filter(Boolean).length === 1);
    let raf = 0;
    const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; measure(); }) };
    const observer = new ResizeObserver(schedule);
    observer.observe(node); measure();
    return () => { cancelAnimationFrame(raf); observer.disconnect() };
  }, []);
  return <div ref={grid} data-media-grid="" data-catalog-view-mode="cards" data-single-column={single ? '' : undefined}
    data-select-mode={selectMode ? '' : undefined}>{children}</div>;
}

interface SectionHitResolver {
  node(): HTMLElement | null;
  hitKeys(box: VirtualGridBox): string[];
}

/** 虚拟化卡片网格段：保留真实 CSS Grid 与间距，仅挂载视口及上下预渲染行。 */
function VirtualizedMediaGrid({
  tiles,
  startOffset,
  renderTile,
  sharedMetrics,
  onMetrics,
  registerResolver,
  onVisibleRange,
}: {
  tiles: readonly Tile[];
  startOffset: number;
  renderTile(tile: Tile, globalIndex: number): ReactNode;
  sharedMetrics: VirtualGridMetrics | null;
  onMetrics(metrics: VirtualGridMetrics): void;
  registerResolver(key: number, resolver: SectionHitResolver | null): void;
  onVisibleRange?(start: number, end: number): void;
}) {
  const virtual = useVirtualGrid({
    count: tiles.length,
    estimatedRowHeight: 290,
    estimatedGap: 24,
    overscanRows: 2,
    minVirtualizeCount: 36,
    sharedMetrics,
    onMetrics,
    onVisibleRangeChange: onVisibleRange
      ? (start, end) => onVisibleRange(startOffset + start, startOffset + end)
      : undefined,
  });
  const tilesRef = useRef(tiles);
  tilesRef.current = tiles;
  const hitRef = useRef(virtual.hitIndicesInBox);
  hitRef.current = virtual.hitIndicesInBox;

  useEffect(() => {
    registerResolver(startOffset, {
      node: () => virtual.ref.current,
      hitKeys: box => {
        const indices = hitRef.current(box);
        const list = tilesRef.current;
        const keys: string[] = [];
        for (const i of indices) {
          const tile = list[i];
          if (tile && tile.kind === 'card') keys.push(String(tile.item.id));
        }
        return keys;
      },
    });
    return () => registerResolver(startOffset, null);
  }, [registerResolver, startOffset, virtual.ref]);

  const visibleTiles = virtual.startIndex === 0 && virtual.endIndex === tiles.length
    ? tiles
    : tiles.slice(virtual.startIndex, virtual.endIndex);

  return (
    <div ref={virtual.ref} data-media-grid="" data-catalog-view-mode="cards"
      data-single-column={virtual.singleColumn ? '' : undefined}
      style={virtual.style}>
      {visibleTiles.map((tile, i) => renderTile(tile, startOffset + virtual.startIndex + i))}
    </div>
  );
}

/** 壳手上已有的一批（详情页的接着看）：不取数，只画卡。`next` 那一排的卡直接排进壳的横排。 */
function ItemsGrid(props: CatalogGridProps) {
  const { actions } = props;
  const onOpen = useCallback((item: MediaItem, anchor: HTMLElement) => actions.open(item, anchor), [actions]);
  const variant: MediaCardVariant = props.variant === 'next' ? 'next' : 'grid';
  const useStoreSelection = props.selected === SELECTION_STORE_SET;
  const cards = (props.items || []).map((item) => (
    <MediaCard key={item.id} item={item} variant={variant} layout={props.layout}
      selected={useStoreSelection ? undefined : props.selected.has(item.id)} selectMode={props.selectMode} seekSeconds={props.seekSeconds}
      helpers={props.helpers} actions={actions} onOpen={onOpen} />
  ));
  if (variant === 'next') return <div data-media-next-row="">{cards}</div>;
  return <MediaGrid selectMode={props.selectMode}>{cards}</MediaGrid>;
}

const readCovered = () => isOverlayPath(peachHistory.navigation.location.pathname);
const listenCovered = (notify: () => void) => peachHistory.listen(notify);

/** 详情或队列压在网格上时（真实地址是覆盖地址）网格停订：结果版本变了也不在背后把已加载的每一页重取一遍，
 *  看片期间后台任务每写一次账本就是一整轮。揭开那一刻，期间被失效过才重取一次。 */
function useCoveredPause(queryKey: QueryKey): boolean {
  const covered = useSyncExternalStore(listenCovered, readCovered);
  const was = useRef(covered);
  useEffect(() => {
    const uncovered = was.current && !covered;
    was.current = covered;
    if (uncovered && queryClient.getQueryState(queryKey)?.isInvalidated) {
      void queryClient.refetchQueries({ queryKey, exact: true });
    }
  }, [covered, queryKey]);
  return covered;
}

/** 心跳回执里的观看进度改写缓存里那张卡：心跳不推账本版本，网格不会为它重取。 */
function usePlaybackProgress(): void {
  useEffect(() => {
    const update = (event: Event) => {
      const { id, ...progress } = (event as CustomEvent<PlaybackProgress>).detail;
      replaceCatalogItem(id, progress);
    };
    document.addEventListener(PLAYBACK_PROGRESS_EVENT, update);
    return () => { document.removeEventListener(PLAYBACK_PROGRESS_EVENT, update) };
  }, []);
}

/** 一次查询的整个生命周期：骨架、首屏、续页、竖屏带与读数。 */
function GridBody(props: CatalogGridProps & { filterBar?: ReactNode }) {
  const { helpers, actions, layout } = props;
  const entity = props.mode === 'entity';
  const trash = !entity && props.filters?.state === 'trash';
  const query = entity ? entityQuery(props) : catalogQuery(props);
  /* 资料页的第一页由壳和页头一起取来：同步落进这一代的缓存，首帧就是卡片，不再发一遍。 */
  const [retained] = useState(() => props.wall ? latestCatalogPages(query.queryKey) : undefined);
  const queryIdentity = JSON.stringify(query.queryKey);
  const restored = useMemo(() => props.restoreNavigation ? latestCatalogPages(query.queryKey) : undefined,
    [queryIdentity, props.restoreNavigation]);
  const initialData = restored || retained || (entity && props.initial
    ? { pages: [{ ...props.initial, items: props.initial.items || [], offset: 0 }], pageParams: [0] }
    : undefined);
  const covered = useCoveredPause(query.queryKey);
  const result = useInfiniteQuery<GridPage, Error, InfiniteData<GridPage, number>, QueryKey, number>({
    queryKey: query.queryKey,
    queryFn: ({ pageParam, signal }) => query.queryFn({ pageParam, signal }),
    initialPageParam: 0,
    getNextPageParam: query.getNextPageParam,
    initialData,
    staleTime: entity || props.restoreNavigation ? Infinity : 0,
    refetchOnMount: entity && retained ? 'always' : false,
    subscribed: !covered,
  });
  usePlaybackProgress();
  const progressive = !entity && !trash && !props.wall;
  const summaryParams = catalogParams(props.filters || {}, !!props.excludeVertical);
  const summary = useQuery({
    queryKey: ['catalog-summary', summaryParams, props.revision || 0],
    queryFn: ({ signal }) => catalogSummary(summaryParams, signal),
    enabled: progressive && !!result.data,
  });

  /* 一次取数落定就告诉壳一次，成功、为空、失败都算：壳里 `await` 这次重读的调用方据此放行。 */
  const settledRevision = useRef<number | null>(null);
  useEffect(() => {
    if (result.isPending || result.isPlaceholderData || settledRevision.current === props.revision) return;
    settledRevision.current = props.revision;
    props.settled?.(props.revision);
  }, [result.isPending, result.isPlaceholderData, props.revision]);

  const { tiles, pageStarts } = useMemo(() => arrangeTiles(result.data?.pages || [], {
    collapse: props.groupCollapse !== false, mix: !!props.mix && !trash, javImage: layout.javImage,
  }), [result.data, props.groupCollapse, props.mix, trash, layout.javImage]);
  const shownItems = useMemo(
    () => tiles.flatMap(tile => (tile.kind === 'card' ? [tile.item] : [])),
    [tiles],
  );
  const shown = shownItems.length;
  const total = Number(result.data?.pages[0]?.total ?? summary.data?.total ?? shown);
  const finiteWall = entity || finiteWallFilters(props.filters);
  const wallAvailable = !trash && !props.selectMode && !!actions.wallPlayer && !!actions.wallDetails;
  const wallPool = useMemo(
    () => (props.wall ? shownItems.filter(wallHasCover) : []),
    [props.wall, shownItems],
  );
  const body = useRef<HTMLDivElement | null>(null);
  const cuts = useShortsStrips(props, result.isPlaceholderData ? undefined : result.data, tiles, pageStarts, body);
  /* 状态条数的是这一页画出来的全部卡：主网格加上插在中间的竖屏带。竖屏格只用视频帧，
     按帧图判断有没有图；筛竖屏时主网格本身也是竖屏格。 */
  const portrait = !!layout.portrait;
  const { missing, metered } = useMemo(() => {
    if (trash) return { missing: [] as number[], metered: [] as number[] };
    const shortItems = cuts.flatMap(cut => cut.items);
    const merge = (a: number[], b: number[]) => (b.length ? [...new Set([...a, ...b])] : a);
    return {
      missing: merge(missingPreviewIds(shownItems, layout.javImage, portrait),
        missingPreviewIds(shortItems, layout.javImage, true)),
      metered: merge(meteredPreviewIds(shownItems, layout.javImage, portrait),
        meteredPreviewIds(shortItems, layout.javImage, true)),
    };
  }, [trash, shownItems, cuts, layout.javImage, portrait]);
  const sections = useMemo(() => splitSections(tiles, cuts), [tiles, cuts]);
  useEffect(() => {
    const ids = shownItems.map(item => item.id);
    setLogicalCardOrder('catalog', ids);
    return () => { setLogicalCardOrder('catalog', []) };
  }, [shownItems]);

  /* 读数排到微任务里报：壳画读数会顺带重排页头与选中态，那一路可能走到批量条的 `flushSync`，
     提交阶段里它画不出来。微任务在浏览器绘制前跑完；这一代已卸下就不报。 */
  useLayoutEffect(() => {
    if (!result.data || result.isPlaceholderData) return;
    if (progressive && !summary.data) return;
    let live = true;
    queueMicrotask(() => { if (live) props.onCount?.(total, shown) });
    return () => { live = false };
  }, [result.data, result.isPlaceholderData, total, shown, progressive, summary.data]);
  useEffect(() => { if (progressive && summary.isError) props.onCountFailed?.() }, [progressive, summary.isError]);
  const failed = !result.isPending && !result.data;
  useLayoutEffect(() => {
    if (!failed) return;
    let live = true;
    queueMicrotask(() => { if (live) props.onCountFailed?.() });
    return () => { live = false };
  }, [failed]);

  const open = useCallback((item: MediaItem, anchor: HTMLElement) => actions.open(item, anchor), [actions]);
  const openResource = useCallback(
    (item: MediaItem, anchor: HTMLElement) => actions.openResource(item, anchor), [actions]);
  const openShort = useCallback((item: MediaItem) => actions.openShort(item), [actions]);

  /* 续页压过后台重读：结果版本一变，壳会作废这份查询，无限查询随即把已接上的每一页按顺序重取
     一遍。续页若搭这一趟的车，就得等它取完全部 N 页，而且等完也不会多出一页。所以续页先停掉
     路上的重读、直接取下一页；被停掉的那次刷新等下一次结果版本变化再补。 */
  const loadNext = useCallback(async () => {
    const next = await result.fetchNextPage();
    if (next.isFetchNextPageError) throw next.error;
  }, [result.fetchNextPage]);

  const useStoreSelection = props.selected === SELECTION_STORE_SET;
  const card = useCallback((tile: Tile, globalIndex: number) => tile.kind === 'mix'
    ? <HomeMix key={`mix:${tile.seed.id}`} seed={tile.seed} layout={layout} helpers={helpers} actions={actions} />
    : (
      <MediaCard key={tile.item.id} item={tile.item} grouped={props.groupCollapse !== false}
        variant={trash && tile.item.medium && tile.item.medium !== 'video' ? 'resource' : 'grid'} layout={layout}
        selected={useStoreSelection ? undefined : props.selected.has(tile.item.id)} selectMode={props.selectMode} seekSeconds={props.seekSeconds}
        helpers={helpers} actions={actions} onOpen={trash ? openResource : open} cardIndex={globalIndex} />
    ), [actions, helpers, layout, open, openResource, props.groupCollapse, props.selectMode, props.selected, props.seekSeconds, trash, useStoreSelection]);

  /* 网格级右键菜单、悬停预览与图片 error 捕获委托：整面网格只挂一份菜单 hook、一条悬停监听与一条捕获监听。 */
  const gridMenu = useMediaContextMenu();
  const gridDelegation = useMemo<MediaGridDelegation>(() => ({
    delegatedHover: true,
    onContextMenu: (event, item, selected, onOpen, onLaterChange) =>
      gridMenu.onContextMenu(event, { item, actions, selected, onOpen, onLaterChange }),
    onKeyDown: (event, item, selected, onOpen, onLaterChange) =>
      gridMenu.onKeyDown(event, { item, actions, selected, onOpen, onLaterChange }),
  }), [actions, gridMenu.onContextMenu, gridMenu.onKeyDown]);

  const itemByIdRef = useRef(new Map<number, MediaItem>());
  useEffect(() => {
    const map = new Map<number, MediaItem>();
    for (const item of shownItems) map.set(item.id, item);
    for (const cut of cuts) {
      for (const item of cut.items) map.set(item.id, item);
    }
    itemByIdRef.current = map;
  }, [shownItems, cuts]);

  const [sectionsHost, setSectionsHost] = useState<HTMLDivElement | null>(null);
  const [artRegistry, setArtRegistry] = useState<ArtErrorRegistry | null>(null);
  useEffect(() => {
    if (!sectionsHost) { setArtRegistry(null); return }
    const created = createArtErrorRegistry(sectionsHost);
    const stopHover = wireHoverContainer(sectionsHost, el => {
      const id = Number(el.dataset.id);
      const item = itemByIdRef.current.get(id);
      return item && (!item.medium || item.medium === 'video') ? item : null;
    });
    setArtRegistry(created.registry);
    return () => { stopHover(); created.dispose(); setArtRegistry(null) };
  }, [sectionsHost]);

  const [sharedMetrics, setSharedMetrics] = useState<VirtualGridMetrics | null>(null);
  const sectionResolvers = useRef(new Map<number, SectionHitResolver>());
  const registerResolver = useCallback((key: number, resolver: SectionHitResolver | null) => {
    if (resolver) sectionResolvers.current.set(key, resolver);
    else sectionResolvers.current.delete(key);
  }, []);

  // 登记视口内的可见页范围，供 result-updates 仅重取可见 1-2 页；滚动回曾标脏的离屏页时按需补刷单页。
  const dirtyPagesRef = useRef<Set<number>>(new Set());
  const visiblePageRangeRef = useRef<{ firstPage: number; lastPage: number }>({ firstPage: 0, lastPage: 0 });
  const queryRef = useRef(query);
  queryRef.current = query;
  const pageStartsRef = useRef(pageStarts);
  pageStartsRef.current = pageStarts;

  const pageForTileIndex = useCallback((tileIndex: number): number => {
    const starts = pageStartsRef.current;
    if (!starts.length) return 0;
    let page = 0;
    for (let i = 0; i < starts.length; i++) {
      if (starts[i]! <= tileIndex) page = i;
      else break;
    }
    return page;
  }, []);

  const handleVisibleRange = useCallback((startTile: number, endTile: number) => {
    const firstPage = pageForTileIndex(startTile);
    const lastPage = pageForTileIndex(Math.max(startTile, endTile - 1));
    visiblePageRangeRef.current = { firstPage, lastPage };
    if (!dirtyPagesRef.current.size) return;
    const toRefresh: number[] = [];
    for (let p = firstPage; p <= lastPage; p++) {
      if (dirtyPagesRef.current.delete(p)) toRefresh.push(p);
    }
    if (!toRefresh.length) return;
    const current = queryRef.current;
    const cached = queryClient.getQueryData<InfiniteData<GridPage, number>>(current.queryKey);
    if (!cached) return;
    void Promise.all(toRefresh.map(async pageIdx => {
      const param = cached.pageParams[pageIdx];
      if (param === undefined) return null;
      try {
        return { pageIdx, page: await current.queryFn({ pageParam: param, signal: new AbortController().signal }) };
      } catch {
        return null;
      }
    })).then(entries => {
      queryClient.setQueryData<InfiniteData<GridPage, number>>(current.queryKey, data => {
        if (!data) return data;
        const nextPages = [...data.pages];
        let changed = false;
        for (const entry of entries) {
          if (entry && entry.pageIdx < nextPages.length) {
            nextPages[entry.pageIdx] = entry.page;
            changed = true;
          }
        }
        return changed ? { ...data, pages: nextPages } : data;
      });
    });
  }, [pageForTileIndex]);

  useEffect(() => registerVisiblePages(query.queryKey, {
    get firstPage() { return visiblePageRangeRef.current.firstPage },
    get lastPage() { return visiblePageRangeRef.current.lastPage },
    refetchPage: (pageParam) => queryRef.current.queryFn({ pageParam: Number(pageParam ?? 0), signal: new AbortController().signal }),
    onPagesDirty: dirty => { dirtyPagesRef.current = new Set(dirty) },
  }), [queryIdentity]);

  // 指针按下时提前预取条目详情/舞台 chunk 或实体资料/路由 chunk（比 click 提前 ~80-120ms），命中后舞台零等待即开。
  const onPointerDownCapture = useCallback((event: PointerEvent<HTMLDivElement>) => {
    if (props.selectMode || event.button !== 0 || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target;
    if (!(target instanceof Element)) return;
    const entityEl = target.closest<HTMLElement>('[data-entity-kind]');
    if (entityEl?.dataset.entityKind && entityEl.dataset.entityName) {
      prefetchEntityIntent(entityEl.dataset.entityKind, entityEl.dataset.entityName);
      preloadRouteByPath('/performers/*');
      return;
    }
    const cardEl = target.closest<HTMLElement>('[data-media-card][data-id]');
    if (!cardEl || cardEl.dataset.variant === 'resource') return;
    const id = Number(cardEl.dataset.id);
    const item = itemByIdRef.current.get(id);
    if (item && item.location !== 'online' && item.disposal !== 'trash') {
      prefetchItemIntent(id);
      preloadStageChunk();
    }
  }, [props.selectMode]);

  const virtualHits = useCallback((box: { left: number; right: number; top: number; bottom: number; host: DOMRect }): string[] | null => {
    if (!sharedMetrics || sharedMetrics.rowHeight <= 0) return null;
    const keys: string[] = [];
    for (const resolver of sectionResolvers.current.values()) {
      const el = resolver.node();
      if (!el) continue;
      const rect = el.getBoundingClientRect();
      const dx = rect.left - box.host.left;
      const dy = rect.top - box.host.top;
      const localBox = {
        left: box.left - dx,
        right: box.right - dx,
        top: box.top - dy,
        bottom: box.bottom - dy,
      };
      if (localBox.right <= 0 || localBox.bottom <= 0) continue;
      keys.push(...resolver.hitKeys(localBox));
    }
    return keys;
  }, [sharedMetrics]);

  const rectangle = useRectangleSelection(!result.isPlaceholderData && actions.selectCardRectangle
    ? (keys, add) => actions.selectCardRectangle?.(keys.map(Number), add) : undefined,
    { selecting: props.selectMode, cacheGeometry: true,
      virtualHits: sharedMetrics && sharedMetrics.rowHeight > 0 ? virtualHits : undefined,
      items: ':scope > [data-media-grid] > [data-media-card][data-id]', start: '[data-media-grid]' });
  // 空态引导文案在惰性命名空间 `onboarding` 中：仅在网格无条目且未装入时按需补载并刷新空态。
  const needsOnboardingLocale = Boolean(result.data && !tiles.length && !hasLoadedNamespace('onboarding'));
  const onboardingLocaleVersion = useSyncExternalStore(
    needsOnboardingLocale ? subscribeLocales : () => () => {},
    needsOnboardingLocale ? localeVersion : () => 0,
  );
  void onboardingLocaleVersion;
  useEffect(() => {
    if (needsOnboardingLocale) void ensureNamespaces(['onboarding']).catch(() => {});
  }, [needsOnboardingLocale]);

  const content = () => {
    if (wallAvailable && props.wall) return <VideoWallHost
      key={finiteWall ? 'finite' : 'explore'}
      sessionKey={entity ? `entity:${props.entityKey || ''}` : `catalog:${catalogParams(props.filters || {}, !!props.excludeVertical)}`}
      items={wallPool} finite={finiteWall} hasMore={!!result.hasNextPage} busy={result.isFetchingNextPage}
      loading={result.isPending || (!result.data && result.isFetching)}
      error={!result.data && !result.isPending ? requestErrorMessage(result.error) : ''}
      retry={() => void result.refetch()}
      empty={result.data && !wallPool.length ? wallEmpty({
        libraryEmpty: !!result.data.pages[0]?.libraryEmpty, matches: total, hasMore: !!result.hasNextPage,
        catalogEmpty: props.empty?.({ trash, libraryEmpty: !!result.data.pages[0]?.libraryEmpty }) ?? undefined,
      }) : null}
      loadMore={loadNext} actions={actions} helpers={helpers} javImage={layout.javImage} />;
    if (result.isPending) return null;
    if (!result.data) {
      return <RetryNote message={requestErrorMessage(result.error)} onRetry={() => void result.refetch()} />;
    }
    if (!tiles.length) {
      const empty = props.empty?.({ trash, libraryEmpty: !!result.data.pages[0]?.libraryEmpty });
      return <div data-media-empty="">{empty ? <EmptyStateView content={empty} /> : null}</div>;
    }
    const sectionsEvents = mergeProps(
      { onPointerDownCapture },
      props.selectMode ? undefined : gridMenu.touchProps,
      rectangle,
    );
    return (
      <>
        {gridMenu.menu}
        <MediaGridDelegationContext.Provider value={gridDelegation}>
          <ArtErrorDelegationContext.Provider value={artRegistry}>
            <div ref={setSectionsHost} data-media-sections="" data-select-mode={props.selectMode ? '' : undefined}
              {...sectionsEvents}>
              {sections.map((section) => (
                <Fragment key={section.start}>
                  <VirtualizedMediaGrid
                    tiles={section.tiles}
                    startOffset={section.start}
                    renderTile={card}
                    sharedMetrics={sharedMetrics}
                    onMetrics={setSharedMetrics}
                    registerResolver={registerResolver}
                    onVisibleRange={handleVisibleRange}
                  />
                  {section.strip ? <ShortsStrip cut={section.strip} props={props} onOpen={openShort} /> : null}
                </Fragment>
              ))}
            </div>
          </ArtErrorDelegationContext.Provider>
        </MediaGridDelegationContext.Provider>
        {result.hasNextPage
          ? <LoadMore key={result.data.pages.length} entity={entity} load={loadNext}
            enabled={() => !result.isPlaceholderData && props.canLoadMore?.() !== false} />
          : null}
      </>
    );
  };

  return (
    <div ref={body} data-media-body="" aria-busy={result.isFetching && !result.isFetchingNextPage}>
      {props.filterBar ? <div className="mb-3">{props.filterBar}</div> : null}
      <LibraryCompletionPrompt assetIds={missing} meteredIds={metered} />
      {props.wall ? content() : <SkeletonContent pending={result.isPending} skeletonHtml={props.skeletonHtml}>
        {content()}
      </SkeletonContent>}
    </div>
  );
}

/** 续页。目录是一颗滚到附近就自己取的哨兵，资料页是一枚「载入更多」键，两者判据相同。
 *  每接上一页就按新键重挂一次，失败状态不跨页。资料页照片墙与关注页的翻页也用这一枚；关注页那枚键
 *  带字形，`children` 换掉键上的字。 */
export function LoadMore({ entity, load, enabled, children }: {
  entity: boolean; load: () => Promise<void>; enabled: () => boolean; children?: ReactNode;
}) {
  const node = useRef<HTMLElement | null>(null);
  const observer = useRef<IntersectionObserver | null>(null);
  const busy = useRef(false);
  const failed = useRef(false);
  const [state, setState] = useState<{ busy: boolean; error: string }>({ busy: false, error: '' });
  const latest = useRef({ load, enabled });
  latest.current = { load, enabled };
  const run = useCallback(async (manual: boolean) => {
    const el = node.current;
    if (busy.current || !el?.isConnected || el.closest('[inert]') || (!manual && failed.current) || !latest.current.enabled()) return;
    busy.current = true;
    failed.current = false;
    setState({ busy: true, error: '' });
    try {
      await latest.current.load();
      if (node.current) setState({ busy: false, error: '' });
    } catch (error) {
      failed.current = true;
      if (node.current) setState({ busy: false, error: requestErrorMessage(error) });
    } finally {
      busy.current = false;
    }
    /* 这一趟没接上新页（例如被并进别的取数）时哨兵不会重挂，而一直待在视口里的哨兵不会再收到
       相交通知：重新观察一次，让观察器按当前位置再判一遍。 */
    const watching = observer.current;
    if (!failed.current && watching && node.current?.isConnected) {
      watching.unobserve(node.current);
      watching.observe(node.current);
    }
  }, []);
  const attach = useCallback((el: HTMLElement | null) => { node.current = el }, []);
  useEffect(() => {
    const el = node.current;
    if (!el) return undefined;
    const watching = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void run(false);
    }, { rootMargin: LOAD_MORE_MARGIN });
    observer.current = watching;
    watching.observe(el);
    return () => { watching.disconnect(); observer.current = null };
  }, [run]);
  const aria = state.busy ? { 'aria-busy': true, 'aria-disabled': true } as const : {};
  return (
    <>
      {entity
        ? <button ref={attach} type="button" data-entity-more="" {...aria} onClick={() => void run(true)}>{children ?? t('catalog:shared.loadMore')}</button>
        /* 失败时只留下面那条重试：哨兵收起但不卸下，重试接上之后照旧由它续页。 */
        : <div ref={attach} data-load-more="" {...aria} hidden={Boolean(state.error)} onClick={() => void run(true)}
          dangerouslySetInnerHTML={{ __html: activityStatusHtml('linear-dots', LOAD_MORE_STATUS) }} />}
      {state.error ? <RetryNote message={state.error} onRetry={() => void run(true)} /> : null}
    </>
  );
}

/** 竖屏带：每接一页请求一条，落点在这一页新增的那几行之间的行边界上随机取一个。
 *  请求跟着主列表的筛选与排序走；一条都没有、或这一页剪不出行边界，偏移量按遗留层归零或不动。
 *  分卷与版本按主网格同一个开关折叠（`collapseGroups`），一组跨几条带也只留第一次出现的那一张。 */
function useShortsStrips(
  props: CatalogGridProps, data: InfiniteData<GridPage, number> | undefined,
  tiles: readonly Tile[], pageStarts: readonly number[], body: RefObject<HTMLElement | null>,
): ShortsCut[] {
  type Saved = { cuts: ShortsCut[]; offset: number; handled: number };
  const limit = props.shortsLimit || SHORTS_BATCH;
  const cacheKey = ['catalog-short-layout', catalogParams(props.filters || {}, !!props.excludeVertical), limit];
  const stamp = `${cacheKey[1]}:${limit}:${props.revision}`;
  const create = () => {
    const saved = props.restoreNavigation ? queryClient.getQueryData<Saved>(cacheKey) : undefined;
    const groups = { parts: new Set<string>(), editions: new Set<string>() };
    if (saved) collapseGroups(saved.cuts.flatMap(cut => cut.items), groups, props.groupCollapse !== false);
    return { stamp, cuts: saved?.cuts || [], offset: saved?.offset || 0, handled: saved?.handled || 0,
      groups, controllers: [] as AbortController[] };
  };
  const run = useRef<ReturnType<typeof create> | null>(null);
  if (!run.current) run.current = create();
  const [cutState, setCutState] = useState(() => ({ stamp, cuts: run.current!.cuts }));
  const [arrived, setArrived] = useState<{ stamp: string; page: number; total: number; items: MediaItem[]; more: boolean } | null>(null);
  if (run.current.stamp !== stamp) {
    run.current = create();
    setCutState({ stamp, cuts: run.current.cuts });
    setArrived(null);
  }
  const own = run.current;
  const cuts = cutState.cuts;
  useEffect(() => () => own.controllers.forEach(controller => controller.abort()), [own]);
  useEffect(() => {
    const pages = data?.pages.length || 0;
    if (!props.shorts || own.handled >= pages) return;
    own.handled = pages;
    const controller = new AbortController();
    own.controllers.push(controller);
    const page = pages - 1;
    apiGet<MediaPage>(`/api/items?${shortsParams(props.filters || {}, own.offset, limit)}`, controller.signal)
      .then((strip) => {
        if (run.current !== own || controller.signal.aborted) return;
        const items = strip.items || [];
        if (!items.length) { own.offset = 0; return }
        setArrived({ stamp, page, total: Number(strip.total || 0), items, more: strip.has_more !== false });
      })
      /* 竖屏带是穿插进来的附加内容，取不到就不插，主列表照常。 */
      .catch(() => {});
  }, [data, own]);
  useLayoutEffect(() => {
    if (!arrived || arrived.stamp !== stamp) return;
    setArrived(null);
    const start = cuts.reduce((at, cut) => Math.max(at, cut.at), 0);
    const sections = body.current?.querySelectorAll<HTMLElement>('[data-media-sections] > [data-media-grid]');
    const last = sections?.[sections.length - 1];
    const columns = last ? Math.max(1, getComputedStyle(last).gridTemplateColumns.split(' ').length) : 1;
    const addedFrom = Math.max(0, (pageStarts[arrived.page] ?? 0) - start);
    const boundaries = shortsBoundaries(tiles.length - start, addedFrom, columns);
    if (!boundaries.length) return;
    /* 落点定了才折叠：剪不出落点的这一批下次照原偏移量重取，不能先记成已出现。 */
    const items = collapseGroups(arrived.items, own.groups, props.groupCollapse !== false);
    own.offset = arrived.more ? own.offset + limit : 0;
    if (!items.length) return;
    const at = start + (boundaries[Math.floor(Math.random() * boundaries.length)] ?? 0);
    const next = [...cuts, { at, total: arrived.total, items }];
    own.cuts = next;
    queryClient.setQueryData<Saved>(cacheKey, { cuts: next, offset: own.offset, handled: own.handled });
    setCutState({ stamp, cuts: next });
  }, [arrived]);
  return cuts;
}

function ShortsStrip({ cut, props, onOpen }: {
  cut: ShortsCut; props: CatalogGridProps; onOpen: (item: MediaItem) => void;
}) {
  const row = useRef<HTMLDivElement | null>(null);
  const { wireDrag } = props;
  const useStoreSelection = props.selected === SELECTION_STORE_SET;
  useEffect(() => { if (row.current) wireDrag(row.current) }, [wireDrag]);
  return (
    <section data-shorts-strip="">
      <h2>
        {t('catalog:shortsStrip.title')} <span data-shorts-count="">{t('catalog:shortsStrip.count', { count: cut.total })}</span>
        <button type="button" data-shorts-enter="" onClick={() => props.actions.openShorts()}>
          <Icon name="gallery-vertical-end" /><span>{t('catalog:shortsStrip.enterImmersive')}</span>
        </button>
      </h2>
      <div ref={row} data-shorts-row="">
        {cut.items.map((item) => (
          <MediaCard key={item.id} item={item} variant="short" layout={props.layout} grouped={props.groupCollapse !== false}
            selected={useStoreSelection ? undefined : props.selected.has(item.id)} selectMode={props.selectMode} seekSeconds={props.seekSeconds}
            helpers={props.helpers} actions={props.actions} onOpen={onOpen} />
        ))}
      </div>
    </section>
  );
}

/** Mix 的一张画面：番号版式开着时番号作品按这一屏的大图／小图取，其余一律按小图。 */
function mixFace(item: MediaItem, layout: MediaCardLayout, eager: boolean): Artwork {
  return mixArtwork(item, layout.active && item.is_jav ? layout.size : 'small', eager, layout.javImage);
}

/** 目录每一页第 8 位的那张 Mix：以种子为首的相似作品。整张卡是点击区，悬停逐张翻过那一叠。 */
function HomeMix({ seed, layout, helpers, actions }: {
  seed: MediaItem; layout: MediaCardLayout; helpers: MediaCardHelpers; actions: CatalogGridProps['actions'];
}) {
  const faces = useRef(new Map<string, string>());
  const latest = useRef(layout);
  latest.current = layout;
  const label = mixLabel(seed, helpers.tagLabel);
  const flipImages = useCallback(async () => {
    const current = latest.current;
    const related = await actions.mixRelated(seed.id);
    const list = [seed, ...related].filter((item) => mixHasPicture(item, current.javImage)).slice(0, MIX_FLIP_FACES);
    faces.current = new Map(list.map((item) => [String(item.id), mixFace(item, current, true).html]));
    return list.map((item) => String(item.id));
  }, [seed, actions]);
  const jav = layout.active && !!seed.is_jav;
  const size = jav ? layout.size : 'small';
  const artwork = mixFace(seed, layout, false);
  return (
    <MixCard data-mix-seed={String(seed.id)} name={`Mix · ${label}`}
      caption={t('catalog:homeMix.caption', { name: helpers.displayName(seed, seed.name || '') })} count={0} badge="Mix" glyph wholeCard
      poster={null} artwork={artwork}
      artworkIdentity={size === 'small' ? artwork.html : mixFace(seed, { ...layout, size: 'small' }, false).html}
      relayoutArt={(root) => relayoutCovers(root, size)}
      ratio={cardRatio(seed, 'grid', layout)}
      flipImages={flipImages} faceHtml={(id) => faces.current.get(id) || ''} canFlip={actions.canFlip}
      faces={[]} onOpenEntity={actions.openEntity}
      onOpen={(anchor) => actions.openMix(seed.id, anchor)} openLabel={t('catalog:homeMix.open', { label })} />
  );
}
