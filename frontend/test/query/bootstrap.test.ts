/* 首屏聚合 `/api/bootstrap` 的缓存回填、并发行去重与 404 优雅降级。 */
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  awaitPendingBootstrap, BOOTSTRAP_URL, LIBRARIES_KEY, loadBootstrap, MEDIA_SOURCES_KEY, queryClient,
  resetBootstrapState, TUTORIAL_PROGRESS_KEY,
} from '@peach/query';
import { readGuideProgress } from '../../src/onboarding/guide-state';
import { PROFILE_SETTINGS_KEY } from '../../src/table-column-order';

afterEach(() => {
  resetBootstrapState();
  queryClient.clear();
  vi.unstubAllGlobals();
});

const SAMPLE_BOOTSTRAP = {
  sources: { sources: [{ location: 'local', online: true }, { location: '115', online: false }] },
  settings: { homeLayout: 'big', sidebarOrder: ['', 'jav'] },
  libraries: { libraries: [{ id: 'lib-1', name: '默认库' }] },
  tutorial_progress: { version: 1 as const, campaign: 'welcome-1', invited: true, completed: true, chapters: {} },
};

describe('首屏聚合 bootstrap', () => {
  it('一次拉取 /api/bootstrap 后同时回填 sources/settings/libraries/tutorial_progress 缓存', async () => {
    const fetcher = vi.fn(async (url: string) => {
      if (url === BOOTSTRAP_URL) return { ok: true, status: 200, json: async () => SAMPLE_BOOTSTRAP };
      return { ok: true, status: 200, json: async () => ({ ...SAMPLE_BOOTSTRAP.tutorial_progress, completed: false }) };
    });
    vi.stubGlobal('fetch', fetcher);

    const data = await loadBootstrap();
    expect(data).toEqual(SAMPLE_BOOTSTRAP);
    expect(queryClient.getQueryData(MEDIA_SOURCES_KEY)).toEqual(SAMPLE_BOOTSTRAP.sources);
    expect(queryClient.getQueryData(PROFILE_SETTINGS_KEY)).toEqual(SAMPLE_BOOTSTRAP.settings);
    expect(queryClient.getQueryData(LIBRARIES_KEY)).toEqual(SAMPLE_BOOTSTRAP.libraries);
    expect(queryClient.getQueryData(TUTORIAL_PROGRESS_KEY)).toEqual(SAMPLE_BOOTSTRAP.tutorial_progress);

    // 首次 readGuideProgress 直接消费预热值，不再发第二次请求
    expect(await readGuideProgress()).toEqual(SAMPLE_BOOTSTRAP.tutorial_progress);
    expect(fetcher).toHaveBeenCalledTimes(1);
    // 后续显式读取仍请求 /api/tutorial-progress 获取最新账本状态
    const refreshed = await readGuideProgress();
    expect(refreshed.completed).toBe(false);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[1]![0]).toBe('/api/tutorial-progress');
  });

  it('并发行 awaitPendingBootstrap 复用在途请求，避免启动并行消费者重复打单独接口', async () => {
    let resolveFetch!: (value: unknown) => void;
    const fetcher = vi.fn(() => new Promise((resolve) => { resolveFetch = resolve }));
    vi.stubGlobal('fetch', fetcher);

    const first = loadBootstrap();
    const waiter = awaitPendingBootstrap();
    const guide = readGuideProgress();
    expect(fetcher).toHaveBeenCalledTimes(1);

    resolveFetch({ ok: true, status: 200, json: async () => SAMPLE_BOOTSTRAP });
    expect(await first).toEqual(SAMPLE_BOOTSTRAP);
    expect(await waiter).toEqual(SAMPLE_BOOTSTRAP);
    expect(await guide).toEqual(SAMPLE_BOOTSTRAP.tutorial_progress);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('后端返回 404 或异常时静默返回 null，调用方可无缝回退到独立接口', async () => {
    const fetcher = vi.fn(async (url: string) => {
      if (url === BOOTSTRAP_URL) return { ok: false, status: 404, json: async () => ({ detail: 'Not Found' }) };
      return { ok: true, status: 200, json: async () => SAMPLE_BOOTSTRAP.tutorial_progress };
    });
    vi.stubGlobal('fetch', fetcher);

    expect(await loadBootstrap()).toBeNull();
    expect(queryClient.getQueryData(MEDIA_SOURCES_KEY)).toBeUndefined();
    expect(queryClient.getQueryData(PROFILE_SETTINGS_KEY)).toBeUndefined();
    expect(queryClient.getQueryData(LIBRARIES_KEY)).toBeUndefined();

    // 教程进度回退到 /api/tutorial-progress
    expect(await readGuideProgress()).toEqual(SAMPLE_BOOTSTRAP.tutorial_progress);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual([BOOTSTRAP_URL, '/api/tutorial-progress']);
  });
});
