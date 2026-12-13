/* 首屏启动聚合（`/api/bootstrap`）：一次请求取回来源状态、同步设置、媒体库列表与教程进度，
 * 回填各自共享缓存；后端暂不提供或返回异常时自动静默降级回原有独立接口。 */
import { apiGet } from '../api';
import type { LibraryRow } from '../library-catalog';
import type { GuideProgress } from '../onboarding/guide-state';
import { PROFILE_SETTINGS_KEY } from '../table-column-order';
import { queryClient } from './client';
import { MEDIA_SOURCES_KEY, type MediaSourcesData } from './media-sources';

export const BOOTSTRAP_URL = '/api/bootstrap';
export const LIBRARIES_KEY = ['libraries'] as const;
export const TUTORIAL_PROGRESS_KEY = ['tutorial-progress'] as const;

export interface BootstrapLibrariesData {
  libraries: LibraryRow[];
}

export interface BootstrapData {
  sources?: MediaSourcesData;
  settings?: Record<string, unknown>;
  libraries?: BootstrapLibrariesData;
  tutorial_progress?: GuideProgress;
}

let pendingBootstrap: Promise<BootstrapData | null> | null = null;
let bootTutorialProgress: GuideProgress | null = null;

function seedBootstrapCaches(data: BootstrapData): void {
  if (data.sources && Array.isArray(data.sources.sources)) {
    queryClient.setQueryData(MEDIA_SOURCES_KEY, data.sources);
  }
  if (data.settings && typeof data.settings === 'object' && !Array.isArray(data.settings)) {
    queryClient.setQueryData(PROFILE_SETTINGS_KEY, data.settings);
  }
  if (data.libraries && Array.isArray(data.libraries.libraries)) {
    queryClient.setQueryData(LIBRARIES_KEY, data.libraries);
  }
  if (data.tutorial_progress && typeof data.tutorial_progress === 'object') {
    queryClient.setQueryData(TUTORIAL_PROGRESS_KEY, data.tutorial_progress);
    bootTutorialProgress = data.tutorial_progress;
  }
}

/** 启动阶段优先拉一次 `/api/bootstrap`；若端点不存在（404）或失败则返回 `null`，调用方无缝降级。 */
export function loadBootstrap(signal?: AbortSignal): Promise<BootstrapData | null> {
  if (signal?.aborted) return Promise.resolve(null);
  if (pendingBootstrap) return pendingBootstrap;
  const current = apiGet<BootstrapData>(BOOTSTRAP_URL, signal)
    .then((data) => {
      if (signal?.aborted || !data || typeof data !== 'object') return null;
      seedBootstrapCaches(data);
      return data;
    })
    .catch(() => null)
    .finally(() => {
      if (pendingBootstrap === current) pendingBootstrap = null;
    });
  pendingBootstrap = current;
  return current;
}

/** 等在途的启动聚合落定（若当前没有在途启动请求则立刻返回 `null`），避免并行消费者重复打单独接口。 */
export function awaitPendingBootstrap(): Promise<BootstrapData | null> {
  return pendingBootstrap ?? Promise.resolve(null);
}

/** 消费一次由 `/api/bootstrap` 预热的教程进度，后续显式刷新仍直读 `/api/tutorial-progress`。 */
export function consumeBootstrapTutorialProgress(): GuideProgress | null {
  const value = bootTutorialProgress;
  bootTutorialProgress = null;
  return value;
}

/** 重置启动聚合状态（应用卸载与测试清理用）。 */
export function resetBootstrapState(): void {
  pendingBootstrap = null;
  bootTutorialProgress = null;
}
