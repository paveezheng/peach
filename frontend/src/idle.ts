/* 浏览器空闲期调度：把非首屏探测与低优后台任务延后到主线程与关键请求落定之后。 */

type IdleWindow = Window & {
  requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
  cancelIdleCallback?: (id: number) => void;
};

/** 排进下一次浏览器空闲窗口执行；返回取消函数。若传入 `signal`，中止时自动取消。 */
export function scheduleIdle(task: () => void, options: { timeout?: number; delay?: number; signal?: AbortSignal } = {}): () => void {
  const { timeout = 600, delay = 250, signal } = options;
  if (signal?.aborted) return () => {};
  let done = false;
  let idleId: number | null = null;
  let timerId: ReturnType<typeof setTimeout> | null = null;
  const cancel = () => {
    if (done) return;
    done = true;
    const win = window as IdleWindow;
    if (idleId !== null && typeof win.cancelIdleCallback === 'function') win.cancelIdleCallback(idleId);
    if (timerId !== null) clearTimeout(timerId);
    idleId = null;
    timerId = null;
  };
  const run = () => {
    if (done || signal?.aborted) return;
    done = true;
    idleId = null;
    timerId = null;
    task();
  };
  signal?.addEventListener('abort', cancel, { once: true });
  const win = window as IdleWindow;
  if (typeof win.requestIdleCallback === 'function') {
    idleId = win.requestIdleCallback(run, { timeout });
  } else {
    timerId = setTimeout(run, delay);
  }
  return cancel;
}
