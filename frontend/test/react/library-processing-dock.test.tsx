import { act, type ReactElement } from 'react';
import { QueryClientProvider, notifyManager } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { queryClient } from '../../src/react/query';
import { LIBRARY_PROCESSING_KEY, type LibraryProcessingData } from '../../src/react/library-processing/library-processing';
import { LibraryProcessingDock } from '../../src/react/library-processing/library-processing-dock';
import { ProcessingNoticePanel } from '../../src/react/library-processing/library-processing-notice';
import { setProcessingNoticeVisible } from '../../src/react/library-processing/processing-notice-visibility';
import { mount } from './render';

const sonner = vi.hoisted(() => ({ custom: vi.fn(), dismiss: vi.fn() }));
vi.mock('sonner', () => ({ toast: sonner }));
notifyManager.setScheduler(notify => notify());
beforeEach(() => { sonner.custom.mockClear(); sonner.dismiss.mockClear() });
afterEach(() => { queryClient.clear(); localStorage.clear(); sessionStorage.clear() });

async function open(state: LibraryProcessingData) {
  queryClient.setQueryData(LIBRARY_PROCESSING_KEY, state);
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => state })));
  await mount(<QueryClientProvider client={queryClient}><LibraryProcessingDock toast={vi.fn()} /></QueryClientProvider>);
}

it('页面打开时历史失败留在数据管理，不自动弹出任务卡', async () => {
  await open({ status: 'failed', job_id: 'old', issue_count: 7276,
    completed_at: Date.now() / 1000 - 4 * 86400, error: '7276 项需要处理' });
  expect(sonner.custom).not.toHaveBeenCalled();
  expect(sonner.dismiss).not.toHaveBeenCalled();
});

it('任务状态回来之前不发收起；画出过的任务卡在任务结束时才收', async () => {
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));
  await mount(<QueryClientProvider client={queryClient}><LibraryProcessingDock toast={vi.fn()} /></QueryClientProvider>);
  expect(sonner.dismiss).not.toHaveBeenCalled();
  await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY, { status: 'paused', job_id: 'current' }) });
  expect(sonner.custom).toHaveBeenCalled();
  expect(sonner.dismiss).not.toHaveBeenCalled();
  await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY, { status: 'complete', job_id: 'current' }) });
  expect(sonner.dismiss).toHaveBeenCalledWith('peach-library-processing');
});

it('本次观察到的任务失败持续显示，关闭后保持收起', async () => {
  await open({ status: 'running', job_id: 'current' });
  const renderToast = sonner.custom.mock.calls.at(-1)?.[0] as () => ReactElement;
  const options = sonner.custom.mock.calls.at(-1)?.[1] as { onDismiss(): void };
  const panelHost = await mount(<QueryClientProvider client={queryClient}>{renderToast()}</QueryClientProvider>);
  sonner.custom.mockClear();
  const failed = { status: 'failed', job_id: 'current', completed_at: Date.now() / 1000 - 600, error: '连接中断' };
  await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY, failed) });
  // 同一张浮层直接原地同步失败态，不重复调 toast.custom 也不收起。
  expect(sonner.dismiss).not.toHaveBeenCalled();
  expect(sonner.custom).not.toHaveBeenCalled();
  expect(panelHost.querySelector('[data-processing-dock]')?.getAttribute('role')).toBe('alert');
  await act(async () => options.onDismiss());
  sonner.custom.mockClear();
  await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY, { ...failed, issue_count: 1 }) });
  expect(sonner.custom).not.toHaveBeenCalled();
});

it('轮询更新进度不重复调用 toast.custom，浮层原地更新读数', async () => {
  await open({ status: 'running', job_id: 'poll-steady', checked: 1, total: 10 });
  expect(sonner.custom).toHaveBeenCalledTimes(1);
  const renderToast = sonner.custom.mock.calls[0]![0] as () => ReactElement;
  const panelHost = await mount(<QueryClientProvider client={queryClient}>{renderToast()}</QueryClientProvider>);
  for (let checked = 2; checked <= 6; checked += 1) {
    await act(async () => {
      queryClient.setQueryData(LIBRARY_PROCESSING_KEY, { status: 'running', job_id: 'poll-steady', checked, total: 10 });
    });
  }
  expect(sonner.custom).toHaveBeenCalledTimes(1);
  expect(panelHost.textContent).toContain('6 / 10');
});

it('任务浮层尺寸观察合并到下一帧，跳过自身写回与卡内读数跳动', async () => {
  let onResize: ResizeObserverCallback | null = null;
  vi.stubGlobal('ResizeObserver', class {
    constructor(cb: ResizeObserverCallback) { onResize = cb }
    observe() {}
    unobserve() {}
    disconnect() {}
  });
  const frames: FrameRequestCallback[] = [];
  vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation((cb) => { frames.push(cb); return frames.length });
  vi.spyOn(globalThis, 'cancelAnimationFrame').mockImplementation(() => {});
  const toasts = document.createElement('div');
  toasts.id = 'toasts';
  document.body.append(toasts);
  let measuredHeight = 140.4;
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.hasAttribute('data-processing-dock') ? measuredHeight : 0;
  });
  try {
    const host = await mount(
      <QueryClientProvider client={queryClient}>
        <ProcessingNoticePanel state={{ status: 'running', job_id: 'measure-1', checked: 1, total: 10 }} measure />
      </QueryClientProvider>,
    );
    toasts.append(host);
    await Promise.resolve();
    await act(async () => { while (frames.length) frames.shift()!(16) });
    // 初始测量向上取整为整数像素，避免浮点字符串抖动。
    expect(document.documentElement.style.getPropertyValue('--processing-toast-space')).toBe('153px');

    // 尺寸观察回调不写回根节点样式，而是排到下一帧统一写回。
    measuredHeight = 200.2;
    onResize!([], {} as ResizeObserver);
    expect(document.documentElement.style.getPropertyValue('--processing-toast-space')).toBe('153px');
    expect(frames).toHaveLength(1);
    await act(async () => { frames.shift()!(16) });
    expect(document.documentElement.style.getPropertyValue('--processing-toast-space')).toBe('213px');
    await Promise.resolve();
    // 自身写入 `--processing-toast-space` 与无关根变量不触发重排帧。
    expect(frames).toHaveLength(0);
    document.documentElement.style.setProperty('--sidebar-width', '300px');
    await Promise.resolve();
    expect(frames).toHaveLength(0);
    // 卡内进度节点增删不触发整卡重算。
    const tick = document.createElement('span');
    host.querySelector('[data-processing-dock]')!.append(tick);
    await Promise.resolve();
    expect(frames).toHaveLength(0);
    // 其它底边占位变量变化会排一帧重新检查拥挤态。
    document.documentElement.style.setProperty('--miniplayer-space', '220px');
    await Promise.resolve();
    expect(frames).toHaveLength(1);
  } finally {
    toasts.remove();
    document.documentElement.style.removeProperty('--processing-toast-space');
    document.documentElement.style.removeProperty('--sidebar-width');
    document.documentElement.style.removeProperty('--miniplayer-space');
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it('刚刚失败的短任务仍可显示', async () => {
  await open({ status: 'failed', job_id: 'fresh', completed_at: Date.now() / 1000 - 10 });
  expect(sonner.custom).toHaveBeenCalled();
});

it('运行任务隐藏后状态更新保持隐藏，恢复时显示当前进度', async () => {
  await open({ status: 'running', job_id: 'hide-current', checked: 1 });
  const options = sonner.custom.mock.calls.at(-1)?.[1] as { onDismiss(): void; dismissible: boolean };
  expect(options.dismissible).toBe(false);
  await act(async () => options.onDismiss());
  sonner.custom.mockClear();
  for (const status of ['running', 'pausing', 'paused', 'running', 'failed']) {
    await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY,
      { status, job_id: 'hide-current', checked: 9 }) });
    expect(sonner.custom).not.toHaveBeenCalled();
  }
  expect(queryClient.getQueryData<LibraryProcessingData>(LIBRARY_PROCESSING_KEY)?.checked).toBe(9);
  await act(async () => setProcessingNoticeVisible('hide-current', true));
  expect(sonner.custom).toHaveBeenCalled();
});

it('页面挂载时读取当前任务的隐藏选择，新任务正常显示', async () => {
  setProcessingNoticeVisible('saved', false);
  await open({ status: 'running', job_id: 'saved' });
  expect(sonner.custom).not.toHaveBeenCalled();
  await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY, { status: 'running', job_id: 'next' }) });
  expect(sonner.custom).toHaveBeenCalled();
});

it('隐藏任务完成后仍给一次完成回执', async () => {
  const receipt = vi.fn();
  const state = { status: 'running', job_id: 'hidden-completion' };
  queryClient.setQueryData(LIBRARY_PROCESSING_KEY, state);
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => state })));
  setProcessingNoticeVisible(state.job_id, false);
  await mount(<QueryClientProvider client={queryClient}><LibraryProcessingDock toast={receipt} /></QueryClientProvider>);
  await act(async () => { queryClient.setQueryData(LIBRARY_PROCESSING_KEY, { ...state, status: 'complete' }) });
  expect(receipt).toHaveBeenCalledTimes(1);
  expect(sonner.custom).not.toHaveBeenCalled();
});
