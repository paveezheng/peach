/* 首屏启动聚合（`/api/bootstrap`）：一次请求取回来源状态、同步设置、媒体库列表与教程进度，
 * 回填各自共享缓存；后端暂不提供或返回异常时自动静默降级回原有独立接口。 */
import { apiGet } from '../api';
import type { LibraryRow } from '../library-catalog';
import type { GuideProgress } from '../onboarding/guide-state';
import { PROFILE_SETTINGS_KEY } from '../table-column-order';
import { queryClient } from './client';
import { MEDIA_SOURCES_KEY, type MediaSourcesData } from './media-sources';

export const BOOTSTRAP_URL = '/api/bootstrap';
export const INLINE_BOOTSTRAP_ID = 'peach-bootstrap';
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
  configurable?: boolean;
  result_versions?: Record<string, string>;
}

let pendingBootstrap: Promise<BootstrapData | null> | null = null;
let bootTutorialProgress: GuideProgress | null = null;
let bootConfigurable: boolean | null = null;
let bootResultVersions: Record<string, string> | null = null;
let inlineConsumed = false;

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
  if (typeof data.configurable === 'boolean') {
    bootConfigurable = data.configurable;
  }
  if (data.result_versions && typeof data.result_versions === 'object') {
    bootResultVersions = data.result_versions;
  }
}

/** 同步消费 HTML 内联的 `<script type="application/json" id="peach-bootstrap">`，首屏零 RTT 拿到聚合状态。 */
export function readInlineBootstrap(): BootstrapData | null {
  if (inlineConsumed || typeof document === 'undefined') return null;
  const el = document.getElementById(INLINE_BOOTSTRAP_ID);
  if (!el) return null;
  inlineConsumed = true;
  try {
    const parsed = JSON.parse(el.textContent || '') as BootstrapData;
    if (!parsed || typeof parsed !== 'object') return null;
    seedBootstrapCaches(parsed);
    return parsed;
  } catch {
    return null;
  }
}

/** 启动阶段优先消费 HTML 内联 bootstrap，否则拉一次 `/api/bootstrap`；失败则返回 `null` 无缝降级。 */
export function loadBootstrap(signal?: AbortSignal): Promise<BootstrapData | null> {
  if (signal?.aborted) return Promise.resolve(null);
  const inline = readInlineBootstrap();
  if (inline) return Promise.resolve(inline);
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

/** 读取由内联或 `/api/bootstrap` 预热的 `configurable` 标志，免去首屏额外的 `/healthz` 请求。 */
export function bootstrapConfigurable(): boolean | null {
  return bootConfigurable;
}

/** 消费一次由内联或 `/api/bootstrap` 预热的 `result_versions` 基线。 */
export function consumeBootstrapResultVersions(): Record<string, string> | null {
  const value = bootResultVersions;
  bootResultVersions = null;
  return value;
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
  bootConfigurable = null;
  bootResultVersions = null;
  inlineConsumed = false;
}
