/* 光晕那一层的写入时机（`src/appearance/glow.ts`）。点选写什么由 `test/react/glow-picker.test.tsx` 走。 */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { applyHomeGlow, paintHomeGlowNow, wireHomeGlowIdle, type GlowSettings } from '../../src/appearance/glow';
import { normalizeHomeGlow } from '../../src/appearance/home-glow';
import { SETTINGS_KEY } from '../../src/appearance/settings';
import { createSettingsStore } from '../../src/settings-store';

const store = () => createSettingsStore<GlowSettings>(SETTINGS_KEY, { homeGlow: { ...normalizeHomeGlow(null), strength: 100 }, accent: 'blue' });
const strength = () => document.querySelector<HTMLElement>('.glowlayer')!.style.getPropertyValue('--glow-strength');

beforeEach(() => { document.body.innerHTML = '<div class="glowlayer"></div>' });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('启动那一次当场写进侧栏那一层，不等下一帧', () => {
  paintHomeGlowNow(store());
  expect(strength()).toBe('1');
  expect(document.querySelector('.glowlayer')!.hasAttribute('data-glow-off')).toBe(false);
  const off = store();
  off.value.homeGlow.on = false;
  paintHomeGlowNow(off);
  expect(document.querySelector('.glowlayer')!.hasAttribute('data-glow-off')).toBe(true);
});

it('拖动时一帧只写一次，写的是那一帧时的值', () => {
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => frames.push(run));
  const current = store();
  for (const value of [80, 60, 40]) { current.value.homeGlow.strength = value; applyHomeGlow(current) }
  expect([frames.length, strength()]).toEqual([1, '']);
  frames.shift()!(0);
  expect(strength()).toBe('0.4');
  current.value.homeGlow.strength = 20; applyHomeGlow(current);
  expect(frames.length).toBe(1);
});

it('首页静置只在光斑叶节点切换 data-drift-idle，不改写 <html> 也不在活跃交互时写 DOM', () => {
  vi.useFakeTimers();
  document.body.innerHTML = [
    '<aside data-sidebar-drawer><div class="glowlayer"></div><span data-glass-drift></span></aside>',
    '<div data-glass-pane id="withDrift"><span data-glass-drift></span></div>',
    '<nav data-glass-pane id="fallbackPane"></nav>',
  ].join('');
  const rootSpy = vi.spyOn(document.documentElement, 'removeAttribute');
  const setSpy = vi.spyOn(document.documentElement, 'setAttribute');
  const controller = new AbortController();
  wireHomeGlowIdle(() => true, controller.signal);

  // 活跃状态下触发交互不触碰 DOM。
  const leaf = document.querySelector<HTMLElement>('.glowlayer')!;
  const leafRemove = vi.spyOn(leaf, 'removeAttribute');
  document.dispatchEvent(new Event('wheel'));
  document.dispatchEvent(new Event('pointerdown'));
  expect(rootSpy).not.toHaveBeenCalled();
  expect(setSpy).not.toHaveBeenCalled();
  expect(leafRemove).not.toHaveBeenCalled();

  // 静置 6 秒后只给叶节点与无 drift 子层的回退宿主标上 data-drift-idle。
  vi.advanceTimersByTime(6000);
  expect(document.documentElement.hasAttribute('data-drift-idle')).toBe(false);
  expect(document.documentElement.hasAttribute('data-home-glow-idle')).toBe(false);
  expect(leaf.hasAttribute('data-drift-idle')).toBe(true);
  expect(document.querySelector('#withDrift')!.hasAttribute('data-drift-idle')).toBe(false);
  expect(document.querySelector('#withDrift > [data-glass-drift]')!.hasAttribute('data-drift-idle')).toBe(true);
  expect(document.querySelector('#fallbackPane')!.hasAttribute('data-drift-idle')).toBe(true);

  // 键盘操作恢复，清除叶节点标记。
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab' }));
  expect(leaf.hasAttribute('data-drift-idle')).toBe(false);
  expect(document.querySelector('#fallbackPane')!.hasAttribute('data-drift-idle')).toBe(false);

  controller.abort();
});
