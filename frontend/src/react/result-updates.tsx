/** 页面持续读取已提交结果；仅使发生变化的资料缓存失效。新到的入库通知弹 toast。
 *  这也是全站唯一常驻的那一处检查：在排在跑的任务（`running_tasks`）由它带来，别的页面只读缓存
 *  （`running-tasks.ts`），据此决定要不要开始盯自己那份进度。 */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useQuery, type InfiniteData, type QueryKey } from '@tanstack/react-query';
import type { ShellActions } from './router/shell-actions';
import { consumeBootstrapResultVersions } from '../query';
import { subscribeResultEvents } from '../application/sse-client';

import {
  fetchResultUpdates, RESULT_BUSY_POLL_MS, RESULT_IDLE_POLL_MS, RESULT_UPDATES_KEY, type ActivityData, type IngestNotice,
  type ResultUpdatesData,
} from './activity/tasks';
import { withBackoff } from '../polling';
import { queryClient } from './query';
import { showToast } from './toaster';
import { t } from '../i18n';
import { appSettingsStore } from '../appearance/settings';
import { browserNoticePermission, deliverBrowserNotices, type BrowserNotice } from './browser-notifications';

const CATALOG = ['catalog-grid', 'catalog-folders', 'item', 'item-related', 'item-queue',
  'entity', 'entity-items', 'entity-photos', 'entity-route', 'index', 'stats',
  'quality-goals', 'duplicates', 'orphan-records', 'trash-summary', 'junk-summary', 'immerse-list'];
const CATALOG_POSTERS = ['catalog-grid', 'item', 'item-related', 'item-queue', 'entity-items'];
const FOLLOW = ['follow-feed', 'follow-item', 'follow-manage', 'follow', 'entity', 'index'];
const DISCOVERIES = ['feed-new', 'jav-discoveries', 'jav-releases', 'jav-detail', 'wants', 'index'];
/* 每个版本键刷新的页面，要覆盖服务端按表缓存的那几页实际读到的表：统计页读关注条目与来源
   算在线播放，口味页读关注来源推账号，所以它们也跟着 `follow` 刷新。对照见
   `tests/test_ledger_revision.py` 的 `ResultVersionTablesTests`。 */
const READINGS: Record<string, string[]> = {
  catalog: [...CATALOG, ...FOLLOW, 'review', 'taste', 'library-processing'],
  follow: [...FOLLOW, 'stats', 'taste'],
  discoveries: DISCOVERIES,
  review: ['review'],
  library_processing: ['library-processing'],
  covers: [...CATALOG, ...DISCOVERIES, 'review', 'avatar-choices'],
  avatars: [...CATALOG, ...FOLLOW, ...DISCOVERIES, 'review', 'taste', 'avatar-choices'],
  logos: [...CATALOG, 'jav-discoveries', 'jav-releases', 'jav-detail'],
  posters: CATALOG_POSTERS,
};

const ENTITY_PROFILE_HEADS = new Set([
  'entity', 'entity-route', 'entity-items', 'entity-photos', 'index', 'index-profile-edit',
  'catalog-grid', 'catalog-summary', 'item', 'item-related', 'item-queue', 'avatar-choices',
]);
const TAG_OPERATION_HEADS = new Set([
  'index', 'tag-management', 'catalog-grid', 'catalog-summary', 'follow-feed', 'entity', 'entity-items', 'item',
]);

/** 按精确域键失效实体资料相关缓存，避免整库 `invalidateQueries()` 误伤无关查询。 */
export function invalidateEntityProfileQueries(): Promise<void> {
  return queryClient.invalidateQueries({
    predicate: query => ENTITY_PROFILE_HEADS.has(String(query.queryKey[0])),
  });
}

/** 按精确域键失效标签管理相关缓存，避免整库 `invalidateQueries()` 误伤无关查询。 */
export function invalidateTagQueries(): Promise<void> {
  return queryClient.invalidateQueries({
    predicate: query => TAG_OPERATION_HEADS.has(String(query.queryKey[0])),
  });
}

export interface VisiblePageWindow {
  firstPage: number;
  lastPage: number;
  refetchPage(pageParam: unknown): Promise<unknown>;
  onPagesDirty?(dirtyPages: ReadonlySet<number>): void;
}

const visiblePageWindows = new Map<string, VisiblePageWindow>();

/** 登记无限查询当前处于视口内的页码范围：结果版本推送时仅重取这 1–2 个可见页，消除 O(P) 串行重取风暴。 */
export function registerVisiblePages(queryKey: QueryKey, windowInfo: VisiblePageWindow): () => void {
  const hash = JSON.stringify(queryKey);
  visiblePageWindows.set(hash, windowInfo);
  return () => {
    if (visiblePageWindows.get(hash) === windowInfo) visiblePageWindows.delete(hash);
  };
}

export function createResultRefresher() {
  const pending = new Set<string>();
  let running: Promise<void> | null = null;
  return (before: Record<string, string>, next: Record<string, string>): Promise<void> => {
    for (const key of Object.keys(next)) {
      if (next[key] !== before[key]) for (const head of READINGS[key] || []) pending.add(head);
    }
    if (!running && pending.size) {
      running = (async () => {
        while (pending.size) {
          const heads = new Set(pending);
          pending.clear();
          const basePredicate = (query: { queryKey: readonly unknown[] }) => heads.has(String(query.queryKey[0]))
            && (query.queryKey[0] !== 'follow-manage' || query.queryKey.length === 1 || query.queryKey[1] === 'feeds');
          const matched = queryClient.getQueryCache().findAll({ predicate: basePredicate });
          const windowHandled = new Set<string>();
          const visibleJobs: Promise<void>[] = [];

          for (const query of matched) {
            const hash = JSON.stringify(query.queryKey);
            const win = visiblePageWindows.get(hash);
            const data = query.state.data as InfiniteData<unknown, unknown> | undefined;
            if (!win || !query.isActive() || !data || !Array.isArray(data.pages) || data.pages.length <= 2) continue;
            windowHandled.add(hash);
            const start = Math.max(0, Math.min(win.firstPage, data.pages.length - 1));
            const end = Math.max(start, Math.min(win.lastPage, data.pages.length - 1));
            const dirty = new Set<number>();
            for (let p = 0; p < data.pages.length; p++) if (p < start || p > end) dirty.add(p);
            win.onPagesDirty?.(dirty);
            visibleJobs.push((async () => {
              await queryClient.invalidateQueries({ queryKey: query.queryKey, exact: true, refetchType: 'none' });
              const indices: number[] = [];
              for (let p = start; p <= end; p++) indices.push(p);
              const refreshed = await Promise.all(indices.map(async pageIdx => {
                const param = data.pageParams?.[pageIdx];
                try {
                  return { pageIdx, page: await win.refetchPage(param) };
                } catch {
                  return null;
                }
              }));
              queryClient.setQueryData<InfiniteData<unknown, unknown>>(query.queryKey, current => {
                if (!current || !Array.isArray(current.pages)) return current;
                const nextPages = [...current.pages];
                let changed = false;
                for (const entry of refreshed) {
                  if (entry && entry.pageIdx < nextPages.length) {
                    nextPages[entry.pageIdx] = entry.page;
                    changed = true;
                  }
                }
                return changed ? { ...current, pages: nextPages } : current;
              });
            })());
          }

          const filters = {
            predicate: (query: { queryKey: readonly unknown[] }) =>
              basePredicate(query) && !windowHandled.has(JSON.stringify(query.queryKey)),
          };
          const inFlightHeads = new Set(
            queryClient.getQueryCache().findAll(filters)
              .filter(query => query.isActive() && query.state.fetchStatus === 'fetching')
              .map(query => String(query.queryKey[0])),
          );
          await Promise.all([
            queryClient.invalidateQueries(filters, { cancelRefetch: false }),
            ...visibleJobs,
          ]);
          for (const head of inFlightHeads) pending.add(head);
        }
      })().finally(() => { running = null });
    }
    return running || Promise.resolve();
  };
}

const escape = (value: string) => value.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);

/** 一轮轮询里到了超过这么多部就合成一条，同步一批文件时不刷屏。 */
const NOTICE_BURST = 3;

const noticeText = (item: IngestNotice) => {
  const name = escape(item.label || t('shell:ingestToast.fallbackName'));
  return item.kind === 'download' ? t('shell:ingestToast.downloadDone', { name }) : t('shell:ingestToast.newFile', { name });
};

/** 新到的入库通知弹成 toast，点「打开」进这部作品。首轮与服务重启后（`epoch` 变了）只记基线，不补弹。
 *  `show` 为假（设置里关掉了入库通知）时照样往前记基线、不弹：再打开时不把关着那段的补弹出来。 */
export function announceIngests(seen: { epoch: string; last: number } | null,
  notices: ActivityData['ingest_notices'], openItem: ShellActions['openItem'], show = true): { epoch: string; last: number } | null {
  if (!notices) return seen;
  const last = notices.items.reduce((max, item) => Math.max(max, item.id), 0);
  if (!seen || seen.epoch !== notices.epoch) return { epoch: notices.epoch, last };
  const fresh = show ? notices.items.filter((item) => item.id > seen.last) : [];
  if (fresh.length > NOTICE_BURST) {
    showToast(`ingest-${notices.epoch}-${last}`, { html: t('shell:ingestToast.burst', { count: fresh.length }), alert: false, timeout: 8000, action: null });
  } else {
    for (const item of fresh) {
      showToast(`ingest-${notices.epoch}-${item.id}`, { html: noticeText(item), alert: false, timeout: 8000,
        action: { label: t('shell:shared.open'), run: () => openItem(item.asset_id) } });
    }
  }
  return { epoch: notices.epoch, last: Math.max(seen.last, last) };
}

/** 有任务在排在跑时五秒一次，闲着十秒一次；读失败按 4、8、16、30 秒退避，成功一次就回到常规间隔。 */
export const resultUpdatesInterval = withBackoff<ResultUpdatesData>((data) =>
  (data?.busy ? RESULT_BUSY_POLL_MS : RESULT_IDLE_POLL_MS));

export function ResultUpdates({ openItem, navigate }:
  Pick<ShellActions, 'openItem'> & Partial<Pick<ShellActions, 'navigate'>>) {
  'use no memo';
  const preferences = appSettingsStore();
  useSyncExternalStore(preferences.subscribe, preferences.version);
  const browser = preferences.value.browserNotices && browserNoticePermission() === 'granted';
  const [sseConnected, setSseConnected] = useState(false);
  useEffect(() => subscribeResultEvents<ResultUpdatesData>({
    taskNotices: browser,
    onConnectionChange: setSseConnected,
    onPayload: payload => {
      queryClient.setQueryData<ResultUpdatesData>(RESULT_UPDATES_KEY, payload);
    },
  }), [browser]);
  const query = useQuery({
    queryKey: RESULT_UPDATES_KEY,
    queryFn: ({ signal }) => fetchResultUpdates(signal, browser),
    refetchInterval: sseConnected ? false : resultUpdatesInterval,
    refetchIntervalInBackground: !sseConnected && browser,
  });
  const previous = useRef<Record<string, string> | undefined>(consumeBootstrapResultVersions() ?? undefined);
  const announced = useRef<{ epoch: string; last: number } | null>(null);
  const seenTasks = useRef<Set<string> | null>(null);
  const [refresh] = useState(createResultRefresher);
  const versions = query.data?.result_versions;
  const notices = query.data?.ingest_notices;
  const tasks = query.data?.task_notices;
  useEffect(() => {
    if (!versions) return;
    if (previous.current) void refresh(previous.current, versions);
    previous.current = versions;
  }, [versions, refresh]);
  useEffect(() => {
    const seen = announced.current;
    const events: BrowserNotice[] = [];
    if (browser && notices && seen?.epoch === notices.epoch) {
      for (const item of notices.items) {
        if (item.kind === 'download' && item.id > seen.last) {
          events.push({ id: `peach-download-${notices.epoch}-${item.id}`, kind: 'download', href: `/assets/${item.asset_id}` });
        }
      }
    }
    if (!browser) seenTasks.current = null;
    if (browser && tasks) {
      const next = new Set<string>();
      for (const task of tasks) {
        const id = `peach-task-${task.id}-${task.finished_at}`;
        next.add(id);
        const ended = Date.parse(task.finished_at);
        const started = task.started_at ? Date.parse(task.started_at) : NaN;
        if (seenTasks.current && !seenTasks.current.has(id)
          && (task.status === 'failed' || ended - started >= 30_000)) {
          events.push({ id, kind: task.status === 'failed' ? 'failed' : 'completed', href: `/tasks#run-${task.id}` });
        }
      }
      seenTasks.current = next;
    }
    if (browser) deliverBrowserNotices(events, navigate ?? (href => window.location.assign(href)));
    announced.current = announceIngests(seen, notices, openItem,
      preferences.value.ingestToasts && document.visibilityState === 'visible');
  }, [notices, tasks, openItem, navigate, browser, preferences]);
  return null;
}
