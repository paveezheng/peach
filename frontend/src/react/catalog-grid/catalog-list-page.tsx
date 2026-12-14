"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import {
  createColumnHelper, flexRender, rowPaginationFeature, rowSelectionFeature, rowSortingFeature,
  columnOrderingFeature, columnVisibilityFeature, tableFeatures, useTable, type RowSelectionState,
} from '@tanstack/react-table';
import { fmtDur, fmtSize, requestErrorMessage } from '@peach/legacy/core';
import { Checkbox } from '@/components/base/checkbox/checkbox';
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from '@/components/base/table/table';
import { ChevronSortDown } from '@/components/foundations/icons/chevrons';
import { EmptyStateView } from '../components/empty-state';
import { apiGet } from '../../api';
import { useLibraryTints } from '../components/library-tint';
import { catalogListSkeletonCellHtml } from '../../catalog-content-skeleton';
import { DataTableFrame } from '../components/data-table-frame';
import { DataTableFooter, DataTableSort } from '../components/table-controls';
import { RetryNote } from '../components/grid-reveal';
import { LibraryCompletionPrompt, meteredPreviewIds, missingPreviewIds } from '../library-processing/library-completion';
import { completionRowRemembered, rememberCompletionRow } from '../library-processing/completion-row';
import { catalogListScope, catalogParams, mergeCatalogColumns } from './catalog-grid';
import type { CatalogListPosition } from './catalog-list-position';
import type { Dispatch, SetStateAction } from 'react';
import type { CatalogGridProps, MediaItem, MediaPage } from './types';
import { useCatalogTablePreferences } from './catalog-column-widths';
import { catalogColumns } from './catalog-table-columns';
import { CatalogRating, catalogTableDate } from './catalog-table-controls';
import { CatalogColumnFilter, CatalogColumnRangeFilter } from './catalog-column-filter';
import { ListIdentity, ListLibrary, ListPeople, useCatalogArtworkWindow } from './catalog-list-cells';
import { isColumnRangeKey } from '../../column-filters';
import { TableColumnControls, TableColumnResizer } from '../components/table-column-controls';
import { IndexSearch } from '../index/index-search';
import { TableToolbar } from '../components/table-toolbar';
import { TableSelectionHeader } from '../components/table-selection-header';
import { t } from '../../i18n';
import { MediaRowActions, useMediaContextMenu } from '../components/media-actions';
import { useSelectionSet } from '../../application/selection-store';
import './catalog-list.css';

const features = tableFeatures({ rowSortingFeature, rowSelectionFeature, rowPaginationFeature, columnVisibilityFeature, columnOrderingFeature });
const COLUMN_ORDER = catalogColumns.map(column => column.id);
const sortOptions = [
  { id: 'name', label: t('catalog:catalogList.sortName') }, { id: 'dur', label: t('catalog:catalogList.duration') }, { id: 'size', label: t('catalog:catalogList.size') },
  { id: 'new', label: t('catalog:catalogList.dateAdded') }, { id: 'release', label: t('catalog:catalogList.releaseDate') },
  { id: 'rating', label: t('catalog:shared.rating') }, { id: 'o', label: t('catalog:catalogList.climaxCount') },
  { id: 'plays', label: t('catalog:catalogList.plays') }, { id: 'played', label: t('catalog:catalogList.lastWatched') },
];
/** 服务端对完整筛选结果排序、分页；选择集及批量栏归现有馆藏控制器。 */
export function CatalogListPage(props: CatalogGridProps & {
  position: CatalogListPosition;
  setPosition: Dispatch<SetStateAction<CatalogListPosition>>;
}) {
  'use no memo';
  const selected = useSelectionSet(props.selected, 'catalog');
  const openItem = props.filters?.state === 'trash' ? props.actions.openResource : props.actions.open;
  const context = useMediaContextMenu();
  const contextProps = (item: MediaItem) => ({ item, actions: props.actions, selected: selected.has(item.id),
    onOpen: openItem });
  const preferences = useCatalogTablePreferences();
  const tableTop = useRef<HTMLDivElement>(null);
  const filterHost = props.mode === 'entity' ? '#index' : props.filters?.state === 'trash' ? '#trashFilter' : '#catalogFilter';
  const tints = useLibraryTints();
  const params = catalogParams(props.filters || {}, false);
  const scope = catalogListScope(props);
  const { position: state, setPosition: setState } = props;
  const { sorting, pagination, filters } = state;
  const changeFilters = (next: CatalogListPosition['filters']) =>
    setState(now => ({ ...now, filters: next, pagination: { ...now.pagination, pageIndex: 0 } }));
  const filterScope = { ...props.filters, ...props.facetScope };
  const offset = pagination.pageIndex * pagination.pageSize;
  const sort = sorting[0];
  const result = useQuery({
    queryKey: ['catalog-grid', 'table', scope, params, props.revision, pagination, sorting, filters],
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<MediaPage & { libraryEmpty?: boolean }> => {
      const options = { limit: pagination.pageSize, sort: sort?.id, dir: sort ? sort.desc ? 'desc' : 'asc' : undefined, filters };
      if (props.mode === 'entity') return props.fetchPage?.(offset, signal, options) || { items: [], total: 0 };
      const query = new URLSearchParams(params);
      for (const [key, value] of Object.entries(filters)) {
        query.set(key, key === 'column_filters' ? mergeCatalogColumns(query.get(key) || undefined, value) : value);
      }
      query.set('offset', String(offset));
      query.set('limit', String(options.limit));
      query.delete('count');
      if (options.sort) query.set('sort', options.sort);
      if (options.dir) query.set('dir', options.dir);
      const page = await apiGet<MediaPage>(`/api/items?${query}`, signal);
      /* 与卡片网格同一判据（`fetchCatalogPage`）：第一页为空、又不是回收站，再问整个馆藏有没有东西，空态据此分「还没有作品」与「没有符合的」。 */
      if (offset || page.items?.length || filters.table_q || props.filters?.state === 'trash') return page;
      return { ...page, libraryEmpty: (await apiGet<MediaPage>('/api/items?limit=1&thumb=0', signal)).total === 0 };
    },
  });
  const items = result.data?.items || [];
  const watchArtwork = useCatalogArtworkWindow();
  const artworkWindow = items.length >= 50 && typeof IntersectionObserver !== 'undefined' ? watchArtwork : undefined;
  const total = Number(result.data?.total || 0);
  const { missing, metered } = useMemo(() => (props.filters?.state === 'trash'
    ? { missing: [] as number[], metered: [] as number[] }
    : {
      missing: missingPreviewIds(items, props.layout.javImage),
      metered: meteredPreviewIds(items, props.layout.javImage),
    }), [props.filters?.state, items, props.layout.javImage]);
  const [completionReserved] = useState(completionRowRemembered);
  useEffect(() => { if (result.data && !result.isPlaceholderData) rememberCompletionRow(missing.length > 0 || metered.length > 0) },
    [result.data, result.isPlaceholderData, missing.length, metered.length]);
  useLayoutEffect(() => {
    if (result.isFetching) return;
    let live = true;
    queueMicrotask(() => {
      if (!live) return;
      props.settled?.(props.revision);
      if (result.data) props.onCount?.(total, items.length);
      else props.onCountFailed?.();
    });
    return () => { live = false };
  }, [result.data, result.isFetching, props.revision]);
  useEffect(() => {
    if (!result.data || result.isPlaceholderData || offset < total || pagination.pageIndex === 0) return;
    setState(now => ({ ...now, pagination: { ...now.pagination, pageIndex: Math.max(0, Math.ceil(total / now.pagination.pageSize) - 1) } }));
  }, [result.data, result.isPlaceholderData, offset, total, pagination.pageIndex]);
  const rowSelection: RowSelectionState = useMemo(
    () => (props.selectMode ? Object.fromEntries([...selected].map(id => [String(id), true])) : {}),
    [props.selectMode, selected],
  );
  const columns = useMemo(() => {
    const helper = createColumnHelper<typeof features, MediaItem>();
    /* 列的先后照 `catalogColumns`，与骨架、「显示列」里的顺序同一份。 */
    return helper.columns([
      helper.display({ id: 'select', header: ({ table }) => <TableSelectionHeader table={table} label={t('catalog:catalogList.selectAllOnPage')} disabled={result.isPlaceholderData} />,
      cell: ({ row }) => <Checkbox data-table-selection="" slot={null} aria-label={t('catalog:catalogList.selectRow', { name: props.helpers.displayName(row.original, row.original.name || '') })}
        isDisabled={result.isPlaceholderData}
        isSelected={row.getIsSelected()} onChange={on => row.toggleSelected(on)} /> }),
      helper.accessor(item => item.name || '', { id: 'name', header: t('catalog:shared.video'), enableSorting: true,
        cell: ({ row }) => <ListIdentity item={row.original} helpers={props.helpers} javImage={props.layout.javImage}
          disabled={result.isPlaceholderData} watchArtwork={artworkWindow} onOpen={event => {
            if (props.selectMode) props.actions.toggleSelection(row.original.id, event.shiftKey);
            else openItem(row.original, event.currentTarget);
          }} /> }),
      helper.display({ id: 'library', header: t('catalog:shared.library'), cell: ({ row }) => <ListLibrary item={row.original} /> }),
      helper.display({ id: 'actions', header: t('catalog:mediaActions.label'), cell: ({ row }) =>
        <MediaRowActions item={row.original} actions={props.actions} selected={row.getIsSelected()} onOpen={openItem} disabled={result.isPlaceholderData} /> }),
      helper.display({ id: 'people', header: t('catalog:shared.performers'), cell: ({ row }) => <ListPeople item={row.original} selectMode={props.selectMode} openEntity={props.actions.openEntity} openUnowned={props.actions.openUnowned} /> }),
      /* 标签与卡片同一套：关注条目的标签不可点，其余点一下按这个标签筛选。 */
      helper.display({ id: 'tags', header: t('catalog:shared.tags'), cell: ({ row }) => {
        const item = row.original;
        const tags = item.follow_tags || item.tags || [];
        return tags.length
          ? <div data-media-tags="" data-list-tags="" onClick={event => {
            const tag = (event.target as HTMLElement).closest<HTMLElement>('[data-tag]');
            if (tag && !props.selectMode) props.actions.toggleTag(tag.dataset.tag || '');
          }}>
            {tags.map(tag => <button key={tag} type="button" data-media-tag="" disabled={!!item.follow_item_id}
              data-tag={item.follow_item_id ? undefined : tag}>{props.helpers.tagLabel(tag)}</button>)}
          </div>
          : '—';
      } }),
      helper.display({ id: 'code', header: t('catalog:shared.code'), cell: ({ row }) => row.original.code || '—' }),
      helper.accessor(item => item.duration, { id: 'dur', header: t('catalog:catalogList.duration'), enableSorting: true,
        cell: ({ row }) => fmtDur(row.original.duration) || '—' }),
      helper.display({ id: 'resolution', header: t('catalog:catalogList.resolution'), cell: ({ row }) => {
        const { width, height } = row.original;
        return width && height ? `${width} × ${height}` : '—';
      } }),
      helper.accessor(item => item.size, { id: 'size', header: t('catalog:catalogList.size'), enableSorting: true,
        cell: ({ row }) => row.original.size == null ? '—' : fmtSize(row.original.size) }),
      helper.accessor(item => item.rating, { id: 'rating', header: t('catalog:shared.rating'), enableSorting: true,
        cell: ({ row }) => <CatalogRating item={row.original} actions={props.actions} /> }),
      helper.accessor(item => item.play_count, { id: 'plays', header: t('catalog:catalogList.plays'), enableSorting: true,
        cell: ({ row }) => Number(row.original.play_count || 0).toLocaleString() }),
      helper.accessor(item => item.o_count, { id: 'o', header: t('catalog:catalogList.climaxCount'), enableSorting: true,
        cell: ({ row }) => Number(row.original.o_count || 0).toLocaleString() }),
      helper.accessor(item => item.last_played, { id: 'played', header: t('catalog:catalogList.lastWatched'), enableSorting: true,
        cell: ({ row }) => catalogTableDate(row.original.last_played) }),
      helper.accessor(item => item.first_seen, { id: 'new', header: t('catalog:catalogList.dateAdded'), enableSorting: true,
        cell: ({ row }) => catalogTableDate(row.original.first_seen) }),
      helper.accessor(item => item.release_date, { id: 'release', header: t('catalog:catalogList.releaseDate'), enableSorting: true,
        cell: ({ row }) => row.original.release_date || '—' }),
    ]).sort((a, b) => COLUMN_ORDER.indexOf(a.id!) - COLUMN_ORDER.indexOf(b.id!));
  }, [props.helpers, props.actions, props.layout, props.selectMode, openItem, result.isPlaceholderData, artworkWindow]);
  const table = useTable({
    features, columns, data: items, getRowId: item => String(item.id),
    manualSorting: true, manualPagination: true, rowCount: total,
    state: { sorting, pagination, rowSelection, columnOrder: preferences.columnOrder,
      columnVisibility: { ...preferences.visibility, select: props.selectMode } },
    onColumnVisibilityChange: preferences.change,
    onSortingChange: updater => setState(now => ({
      ...now,
      sorting: typeof updater === 'function' ? updater(now.sorting) : updater,
      pagination: { ...now.pagination, pageIndex: 0 },
    })),
    onPaginationChange: updater => setState(now => ({ ...now,
      pagination: typeof updater === 'function' ? updater(now.pagination) : updater })),
    enableRowSelection: true,
    onRowSelectionChange: updater => {
      const next = typeof updater === 'function' ? updater(rowSelection) : updater;
      for (const item of items) {
        if (Boolean(next[String(item.id)]) !== selected.has(item.id)) props.actions.toggleSelection(item.id, false);
      }
    },
  });
  /* 一部都没有时与卡片网格同一份空态（壳给的 `empty`：回收站、馆藏全空、筛选无结果各一种），
     不画空表格与列设置；资料页不给空态，它自己在作品区外说「还没有视频」。 */
  if (result.data && !result.isPlaceholderData && !result.isError && total === 0 && !Object.keys(filters).length) {
    const empty = props.empty?.({ trash: props.mode !== 'entity' && props.filters?.state === 'trash',
      libraryEmpty: !!(result.data as { libraryEmpty?: boolean }).libraryEmpty });
    return <div data-catalog-view-mode="list" data-media-empty="">{empty ? <EmptyStateView content={empty} /> : null}</div>;
  }
  return <>
    {result.isPending
      ? completionReserved ? <i data-completion-skeleton="" aria-hidden="true" className="skeleton-sheen" /> : null
      : <LibraryCompletionPrompt assetIds={missing} meteredIds={metered} />}
    <div data-catalog-view-mode="list" data-table-surface="" data-catalog-table="" aria-busy={result.isFetching || undefined} className="flex min-w-0 flex-col gap-4"
    onKeyDown={event => {
      const row = (event.target as HTMLElement).closest<HTMLElement>('[data-catalog-row]');
      const item = row && items.find(item => item.id === Number(row.dataset.id));
      if (item && !result.isPlaceholderData) context.onKeyDown(event, contextProps(item), row);
    }}>
    {context.menu}
    <TableToolbar responsive data-catalog-table-tools="" label={t('catalog:catalogList.toolbar')}>
      <div data-toolbar-heading="">
        <h3 className="text-title-2-medium text-text-primary" data-copy-key="catalog.catalogList.listLabel">{t('catalog:catalogList.listLabel')}</h3>
        {result.data && <span className="text-body-2-regular tabular-nums text-text-secondary">{total.toLocaleString()} {t('catalog:catalogList.footerUnit')}</span>}
      </div>
      <div data-toolbar-search="">
        <IndexSearch fullWidth label={t('catalog:videoWall.searchPlaceholder')} value={filters.table_q || ''}
          onQuery={value => setState(now => {
            const next = { ...now.filters };
            if (value) next.table_q = value;
            else delete next.table_q;
            return { ...now, filters: next, pagination: { ...now.pagination, pageIndex: 0 } };
          })} />
      </div>
        <div data-toolbar-actions="">
          <TableColumnControls preferences={preferences} />
          <DataTableSort label={t('catalog:catalogList.listLabel')} options={sortOptions} sorting={sorting}
            onChange={next => table.setSorting(next)} />
        </div>
    </TableToolbar>
    {result.isError ? <RetryNote message={requestErrorMessage(result.error)} onRetry={() => void result.refetch()} /> : null}
    <DataTableFrame ref={tableTop} follow preferences={preferences} onRowClick={props.selectMode ? id => { if (!result.isPlaceholderData) props.actions.toggleSelection(Number(id), false) } : undefined}
      rectangleSelecting={props.selectMode} onRectangle={!result.isPlaceholderData && items.length > 0 && props.actions.selectCardRectangle
        ? (keys, add) => props.actions.selectCardRectangle?.(keys.map(Number), add) : undefined}>
      <Table aria-label={t('catalog:catalogList.listLabel')}
        sortDescriptor={sort ? { column: sort.id, direction: sort.desc ? 'descending' : 'ascending' } : undefined}
        onSortChange={next => table.setSorting([{ id: String(next.column), desc: next.direction === 'descending' }])}>
        <TableHeader>{table.getHeaderGroups()[0]!.headers.map(header =>
          <TableColumn key={header.id} id={header.id} isRowHeader={header.id === 'name'} allowsSorting={header.column.getCanSort()}
            {...preferences.columnProps(header.id)}>
            {({ sortDirection }) => <>
            <span className="flex items-center gap-0.5">
              {isColumnRangeKey(header.id)
                ? <CatalogColumnRangeFilter column={header.id} label={String(header.column.columnDef.header)}
                    filters={filters} scope={filterScope} revision={props.revision} onChange={changeFilters} />
                : ['people', 'library', 'tags', 'rating', 'resolution'].includes(header.id)
                ? <CatalogColumnFilter column={header.id as 'people' | 'library' | 'tags' | 'rating' | 'resolution'} label={String(header.column.columnDef.header)}
                    filters={filters} scope={filterScope} revision={props.revision} tagLabel={props.helpers.tagLabel}
                    onChange={changeFilters} />
                : flexRender(header.column.columnDef.header, header.getContext())}
              {header.column.getCanSort() ? <span data-sort-indicator data-direction={sortDirection || undefined}><ChevronSortDown /></span> : null}
            </span>
            <TableColumnResizer preferences={preferences} id={header.id} fixedDivider={header.id === 'actions'} />
            </>}
          </TableColumn>)}
          <TableColumn id="remaining-space" aria-label={t('catalog:catalogList.rowSpacer')} data-table-space="" width={preferences.spaceWidth} minWidth={0} />
        </TableHeader>
        <TableBody renderEmptyState={() => result.isError ? t('catalog:catalogList.loadFailed') : t('catalog:catalogList.noMatches')}>
          {/* 等数据时在真实表格里画骨架行，格子内容与壳的首屏骨架同一份，接管时不换结构。 */}
          {result.isPending || result.isPlaceholderData ? Array.from({ length: 6 }, (_, index) => <TableRow key={`skeleton-${index}`} id={`skeleton-${index}`}
            data-list-skeleton-row="" aria-hidden="true">
            {table.getHeaderGroups()[0]!.headers.map(header => <TableCell key={header.id}>
              <span dangerouslySetInnerHTML={{ __html: catalogListSkeletonCellHtml(header.id) }} />
            </TableCell>)}
            <TableCell data-table-space="" />
          </TableRow>) : table.getRowModel().rows.map(row => <TableRow key={row.id} id={row.id} data-catalog-row="" data-id={row.original.id}
            data-guide-video={(!row.original.medium || row.original.medium === 'video') && row.original.location !== 'online' && !String(row.original.name || '').toLowerCase().endsWith('.iso') ? '' : undefined}
            data-library={tints.get(row.original.library_id || '')?.color ? row.original.library_id : undefined}
            data-board-selected={row.getIsSelected() || undefined}
            {...(props.selectMode || result.isPlaceholderData ? undefined : context.touchProps)}
            onContextMenu={event => { if (!result.isPlaceholderData) context.onContextMenu(event, contextProps(row.original)) }}>
            {row.getVisibleCells().map(cell => <TableCell key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</TableCell>)}
            <TableCell data-table-space="" />
          </TableRow>)}
        </TableBody>
      </Table>
    </DataTableFrame>
    {result.data ? <DataTableFooter label={t('catalog:catalogList.listLabel')} total={total} pagination={pagination}
      scrollTarget={tableTop} stickyHeader={() => document.querySelector<HTMLElement>(`${filterHost} [data-filter-frame]`)}
      onChange={next => table.setPagination(next)} unit={t('catalog:catalogList.footerUnit')} pageUnit={t('catalog:catalogList.footerPageUnit')} /> : null}
  </div></>;
}
