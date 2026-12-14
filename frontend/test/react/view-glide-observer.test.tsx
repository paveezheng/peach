import { useRef } from 'react';
import { expect, it, vi } from 'vitest';

import { useViewGlide } from '../../src/react/components/use-view-glide';
import { mountRoot } from './render';

function DrawerLike({ activeKey, showRow = true }: { activeKey: string; showRow?: boolean }) {
  const pane = useRef<HTMLSpanElement>(null);
  const row = useRef<HTMLDivElement>(null);
  useViewGlide(pane, row, 'button[aria-pressed="true"]', activeKey, { axis: 'y' });
  return (
    <aside data-sidebar-drawer="">
      <div className="ovtrack ov-y" />
      <div className="ui-ov-edges" />
      <span data-glass-drift="" />
      <span data-glass-backdrop="" />
      <span data-glass-refract="" />
      <span ref={pane} data-sidebar-glide="" />
      <div id="drawerScroll">
        <div data-sidebar-head="" />
        {showRow ? (
          <div ref={row} data-sidebar-nav="">
            <button type="button" aria-pressed={activeKey === 'a'}>A</button>
            <button type="button" aria-pressed={activeKey === 'b'}>B</button>
          </div>
        ) : null}
      </div>
    </aside>
  );
}

it('跳过滑动玻璃与覆盖装饰层，key 变化不拆建 ResizeObserver，且重测延迟到下一帧', async () => {
  let instances = 0;
  let onResize: ResizeObserverCallback | null = null;
  const observed = new Set<Element>();
  const disconnects = vi.fn();
  vi.stubGlobal('ResizeObserver', class {
    constructor(cb: ResizeObserverCallback) { instances += 1; onResize = cb }
    observe(target: Element) { observed.add(target) }
    unobserve(target: Element) { observed.delete(target) }
    disconnect() { disconnects(); observed.clear() }
  });
  const frames: FrameRequestCallback[] = [];
  vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation((cb) => { frames.push(cb); return frames.length });
  vi.spyOn(globalThis, 'cancelAnimationFrame').mockImplementation(() => {});

  const mounted = await mountRoot(<DrawerLike activeKey="a" />);
  const host = mounted.host;
  expect(instances).toBe(1);
  // 真实容器与相邻结构在观察集合里，装饰层与自身玻璃面板被排除。
  expect(observed.has(host.querySelector('[data-sidebar-drawer]')!)).toBe(true);
  expect(observed.has(host.querySelector('#drawerScroll')!)).toBe(true);
  expect(observed.has(host.querySelector('[data-sidebar-head]')!)).toBe(true);
  expect(observed.has(host.querySelector('[data-sidebar-nav]')!)).toBe(true);
  expect(observed.has(host.querySelector('[data-sidebar-glide]')!)).toBe(false);
  expect(observed.has(host.querySelector('.ovtrack')!)).toBe(false);
  expect(observed.has(host.querySelector('.ui-ov-edges')!)).toBe(false);
  expect(observed.has(host.querySelector('[data-glass-drift]')!)).toBe(false);
  expect(observed.has(host.querySelector('[data-glass-backdrop]')!)).toBe(false);
  expect(observed.has(host.querySelector('[data-glass-refract]')!)).toBe(false);

  // 切换选中项或弹层重新打开导致 key 变化时，不拆建 ResizeObserver。
  await mounted.rerender(<DrawerLike activeKey="b" />);
  expect(instances).toBe(1);
  expect(disconnects).not.toHaveBeenCalled();

  // ResizeObserver 回调只排一帧，不在回调内同步读写布局。
  const readRect = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect');
  frames.length = 0;
  onResize!([], {} as ResizeObserver);
  expect(readRect).not.toHaveBeenCalled();
  expect(frames).toHaveLength(1);
});

it('条件渲染的控件组晚到时增量补齐观察目标', async () => {
  const observed = new Set<Element>();
  vi.stubGlobal('ResizeObserver', class {
    observe(target: Element) { observed.add(target) }
    unobserve(target: Element) { observed.delete(target) }
    disconnect() { observed.clear() }
  });
  const mounted = await mountRoot(<DrawerLike activeKey="off" showRow={false} />);
  expect(observed.size).toBe(0);
  await mounted.rerender(<DrawerLike activeKey="a" showRow />);
  expect(observed.has(mounted.host.querySelector('[data-sidebar-nav]')!)).toBe(true);
  expect(observed.has(mounted.host.querySelector('[data-sidebar-glide]')!)).toBe(false);
});
