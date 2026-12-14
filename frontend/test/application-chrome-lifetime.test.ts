import { afterEach, expect, it, vi } from 'vitest';

const probes = vi.hoisted(() => ({
  menus: vi.fn(() => ({ setOpen: vi.fn(), isOpen: () => false, dispose: vi.fn() })),
  paintGlow: vi.fn(), theme: vi.fn(), openDrawer: vi.fn(),
  preferences: {
    appSettings: { theme: 'dark', homeGlow: { on: false } }, saveSettings: vi.fn(), settingsStore: {},
    sidebarChrome: null as Record<string, unknown> | null,
    placeSidebarHead: undefined as (() => void) | undefined,
    syncGlassOptics: undefined as (() => void) | undefined,
  },
}));
vi.mock('../src/ui-kit', () => ({ closeAnchoredMenu: vi.fn(), wireAnchoredMenu: probes.menus }));
vi.mock('../src/application/layout.js', () => ({ narrowShell: () => false, openDrawer: probes.openDrawer, openSettings: vi.fn() }));
vi.mock('../src/application/playlists.js', () => ({ openConfigurationSection: vi.fn() }));
vi.mock('../src/application/preferences.js', () => ({ preferencesState: probes.preferences }));
vi.mock('../src/appearance/theme', () => ({ applyTheme: probes.theme }));
vi.mock('../src/appearance/glow', () => ({ paintGlowButton: probes.paintGlow }));
vi.mock('../src/react/application-residents', () => ({ loadGlowPicker: () => Promise.resolve() }));

afterEach(async () => {
  const effects = await import('../src/application/effects');
  effects.applicationEffects.dispose();
  document.body.innerHTML = ''; document.documentElement.classList.remove('dark');
  vi.restoreAllMocks(); vi.unstubAllGlobals();
});

it('侧栏原生节点复位、自建节点清退，交给组件的头尾接口随卸载撤回', async () => {
  probes.menus.mockClear(); probes.paintGlow.mockClear(); probes.preferences.sidebarChrome = null;
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Firefox');
  document.body.innerHTML = '<header><a id="brandHome"><span class="mark"></span><h1>原品牌</h1></a><button id="filterBtn"></button><button id="settingsBtn"></button><i id="tail"></i></header><aside id="drawer"><div id="drawerScroll"><div data-sidebar-head></div></div></aside><main id="main"></main>';
  const nativeNodes = ['brandHome', 'filterBtn', 'settingsBtn'].map(id => document.getElementById(id)!);
  const original = nativeNodes.map(node => ({ parent: node.parentNode, next: node.nextSibling }));
  document.documentElement.classList.add('dark');
  const effects = await import('../src/application/effects');
  effects.renewApplicationEffects();
  const chrome = await import('../src/application/chrome.js'); chrome.installChrome25();

  /* 组件接管前底栏已是完整骨架：明暗两档、配色钮（当场按配色画好）与挪进来的设置钮。 */
  const foot = document.querySelector('#drawer > .board-sidebar-foot')!;
  expect(foot.querySelectorAll('[data-sidebar-foot-skeleton]')).toHaveLength(2);
  expect(foot.querySelector('[data-theme-toggle="dark"] [data-board-theme="dark"]')?.getAttribute('aria-pressed')).toBe('true');
  expect(foot.querySelector('[data-sidebar-foot-actions] > #settingsBtn')).toBe(nativeNodes[2]);
  expect(probes.paintGlow).toHaveBeenCalledWith(foot.querySelector('[data-glow-toggle]'), probes.preferences.appSettings.homeGlow);
  const handed = probes.preferences.sidebarChrome as Record<string, unknown> | null;
  expect(handed?.foot).toBe(foot);
  expect(handed?.libraryMenu).toBe(document.querySelector('#boardLibraryMenu'));

  const scope = effects.applicationEffects;
  document.querySelector('[data-sidebar-head]')!.remove();
  scope.dispose();
  for (const [index, node] of nativeNodes.entries()) {
    expect(node.parentNode).toBe(original[index]?.parent);
    expect(node.nextSibling).toBe(original[index]?.next);
  }
  expect(nativeNodes[0]?.querySelector('h1')?.textContent).toBe('原品牌');
  expect(document.querySelectorAll('#boardLibraryMenu,#boardGlowMenu,.board-sidebar-foot,.board-library-chevron')).toHaveLength(0);
  expect(probes.menus.mock.results.every(result => result.type === 'return' && result.value.dispose.mock.calls.length === 1)).toBe(true);
  expect(probes.preferences.sidebarChrome).toBeNull();
  effects.renewApplicationEffects();
  chrome.installChrome25();
  expect(document.querySelectorAll('#boardLibraryMenu')).toHaveLength(1);
  effects.applicationEffects.dispose();
});

it('Chromium 光学玻璃走兄弟合成与单叶圆钮、共享滤镜池、响应高对比并防过渡尾帧回退竞态', async () => {
  probes.menus.mockClear(); probes.paintGlow.mockClear(); probes.preferences.sidebarChrome = null;
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 Chrome/134.0.0.0');
  const fakeContext = {
    createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
    putImageData: vi.fn(),
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(fakeContext as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/png;base64,AA==');
  const idleQueue: IdleRequestCallback[] = [];
  vi.stubGlobal('requestIdleCallback', (cb: IdleRequestCallback) => idleQueue.push(cb));
  vi.stubGlobal('cancelIdleCallback', () => { idleQueue.length = 0 });
  const flushIdle = () => {
    while (idleQueue.length) idleQueue.shift()!({ didTimeout: false, timeRemaining: () => 16 });
  };
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb));
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  const flushFrames = () => {
    while (frames.length) frames.shift()!(0);
  };
  const mediaListeners = new Set<() => void>();
  let contrastMore = false;
  vi.stubGlobal('matchMedia', () => ({
    get matches() { return contrastMore; },
    addEventListener: (_type: string, fn: () => void) => mediaListeners.add(fn),
    removeEventListener: (_type: string, fn: () => void) => mediaListeners.delete(fn),
  }));
  const resizeCallbacks = new Map<Element, ResizeObserverCallback>();
  class StubResizeObserver {
    #cb: ResizeObserverCallback;
    constructor(cb: ResizeObserverCallback) { this.#cb = cb; }
    observe = vi.fn((el: Element) => { resizeCallbacks.set(el, this.#cb); });
    unobserve = vi.fn((el: Element) => { resizeCallbacks.delete(el); });
    disconnect = vi.fn();
  }
  vi.stubGlobal('ResizeObserver', StubResizeObserver);

  document.body.innerHTML = [
    '<header class="top">',
    '<a id="brandHome"><span class="mark"></span><h1>原品牌</h1></a>',
    '<button class="ib" id="filterBtn"></button>',
    '<button class="ib" id="btnA"><span data-glass-refract></span></button>',
    '<button class="ib" id="btnB"><span data-glass-refract></span></button>',
    '<button class="ib" id="settingsBtn"></button>',
    '</header>',
    '<aside id="drawer" data-sidebar-drawer><div id="drawerScroll"><div data-sidebar-head></div></div></aside>',
    '<nav data-settings-nav data-glass-pane></nav>',
    '<aside data-shortcuts-sidebar data-glass-pane></aside>',
    '<main id="main"></main>',
  ].join('');
  const setBox = (el: HTMLElement, w: number, h: number) => {
    Object.defineProperty(el, 'clientWidth', { configurable: true, value: w });
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: h });
  };
  const btnA = document.getElementById('btnA')!;
  const btnB = document.getElementById('btnB')!;
  const drawer = document.getElementById('drawer')!;
  const settingsNav = document.querySelector<HTMLElement>('[data-settings-nav]')!;
  const shortcutsSidebar = document.querySelector<HTMLElement>('[data-shortcuts-sidebar]')!;
  setBox(btnA, 40, 40); setBox(btnB, 40, 40); setBox(drawer, 260, 800); setBox(settingsNav, 220, 500); setBox(shortcutsSidebar, 274, 520);

  const effects = await import('../src/application/effects');
  effects.renewApplicationEffects();
  const chrome = await import('../src/application/chrome.js');
  chrome.installChrome25();
  flushIdle();

  const refractA = btnA.querySelector<HTMLElement>(':scope > [data-glass-refract]')!;
  const refractB = btnB.querySelector<HTMLElement>(':scope > [data-glass-refract]')!;
  const drawerBackdrop = drawer.querySelector<HTMLElement>(':scope > [data-glass-backdrop]')!;
  const drawerRefract = drawer.querySelector<HTMLElement>(':scope > [data-glass-refract]')!;

  // 顶栏 40×40 圆钮走 single 单叶模式（无额外 backdrop 子层），两枚同尺寸共享一枚 <filter>。
  expect(btnA.dataset.opticSurface).toBe('single');
  expect(btnA.querySelector(':scope > [data-glass-backdrop]')).toBeNull();
  expect(refractA.dataset.active).toBe('true');
  expect(refractA.style.getPropertyValue('--glass-refract')).toMatch(/^blur\(14px\) url\("#peach-optic-\d+"\) saturate\(160%\) var\(--glass-lume\)$/);
  expect(refractB.style.getPropertyValue('--glass-refract')).toBe(refractA.style.getPropertyValue('--glass-refract'));

  // 大面积抽屉走 sibling 兄弟合成模式：backdrop 纯模糊 + refract 单次折射。
  expect(drawer.dataset.opticSurface).toBe('sibling');
  expect(drawer.style.getPropertyValue('--glass-optic')).toBe('blur(14px)');
  expect(drawerBackdrop.dataset.active).toBe('true');
  expect(drawerRefract.dataset.active).toBe('true');
  expect(drawerRefract.style.getPropertyValue('--glass-refract')).toMatch(/^url\("#peach-optic-\d+"\)$/);

  // 自身为滚动容器的设置导航保留内联滤镜（避免绝对定位玻璃随内容滚走）；非滚动的收藏侧栏走兄弟合成 + GPU 漂移层。
  expect(settingsNav.style.getPropertyValue('--glass-optic')).toMatch(/^blur\(14px\) url\("#peach-optic-\d+"\)$/);
  expect(settingsNav.querySelector(':scope > [data-glass-drift]')).toBeNull();
  expect(shortcutsSidebar.dataset.opticSurface).toBe('sibling');
  expect(shortcutsSidebar.querySelector(':scope > [data-glass-backdrop]')?.getAttribute('data-active')).toBe('true');
  expect(shortcutsSidebar.querySelector<HTMLElement>(':scope > [data-glass-refract]')?.style.getPropertyValue('--glass-refract')).toMatch(/^url\("#peach-optic-\d+"\)$/);
  expect(shortcutsSidebar.querySelector(':scope > [data-glass-drift]')).not.toBeNull();
  expect(document.querySelectorAll('defs > filter').length).toBe(4);

  // 回归：侧栏收起过渡最后一帧 RO 排队的 fallback rAF 绝不能在 transitionend 补画后抹掉终态 60px 贴图。
  const runEvent = new Event('transitionrun', { bubbles: true });
  Object.defineProperty(runEvent, 'propertyName', { value: 'width' });
  drawer.dispatchEvent(runEvent);
  expect(drawerRefract.dataset.active).toBeUndefined();
  // 模拟过渡尾帧 RO 回调在 transitionend 前触发。
  setBox(drawer, 60, 800);
  resizeCallbacks.get(drawer)?.([], {} as ResizeObserver);
  const endEvent = new Event('transitionend', { bubbles: true });
  Object.defineProperty(endEvent, 'propertyName', { value: 'width' });
  drawer.dispatchEvent(endEvent);
  flushFrames();
  expect(drawerRefract.dataset.active).toBe('true');
  const settledId = /#(peach-optic-\d+)/.exec(drawerRefract.style.getPropertyValue('--glass-refract'))?.[1];
  expect(document.getElementById(settledId || '')?.querySelector('feImage')?.getAttribute('width')).toBe('60');

  // 顶栏焦点属性替代 `html:has(.top :focus)`。
  btnA.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
  expect(document.documentElement.hasAttribute('data-top-focus')).toBe(true);
  btnA.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: document.getElementById('main') }));
  expect(document.documentElement.hasAttribute('data-top-focus')).toBe(false);

  // 开启 prefers-contrast: more 后停用折射、卸掉兄弟合成标记并释放池中滤镜；关闭后自动恢复。
  contrastMore = true;
  mediaListeners.forEach(fn => fn());
  expect(drawer.dataset.opticSurface).toBeUndefined();
  expect(drawerBackdrop.dataset.active).toBeUndefined();
  expect(refractA.dataset.active).toBeUndefined();
  expect(drawerRefract.dataset.active).toBeUndefined();
  expect(document.querySelectorAll('defs > filter').length).toBe(0);

  contrastMore = false;
  mediaListeners.forEach(fn => fn());
  flushIdle();
  expect(drawer.dataset.opticSurface).toBe('sibling');
  expect(drawerBackdrop.dataset.active).toBe('true');
  expect(refractA.dataset.active).toBe('true');
  expect(drawerRefract.dataset.active).toBe('true');
  expect(document.querySelectorAll('defs > filter').length).toBe(4);

  effects.applicationEffects.dispose();
  expect(drawer.querySelector(':scope > [data-glass-backdrop]')).toBeNull();
  expect(drawer.querySelector(':scope > [data-glass-refract]')).toBeNull();
  expect(shortcutsSidebar.querySelector(':scope > [data-glass-drift]')).toBeNull();
  expect(drawer.dataset.opticSurface).toBeUndefined();
  expect(drawer.dataset.drawerBackdrop).toBeUndefined();
  expect(refractA.dataset.active).toBeUndefined();
  expect(btnA.style.getPropertyValue('--glass-optic')).toBe('');
});

it('桌面抽屉按三处溢出条相交与 42px 间距在 live / edge / solid 模式间切换，并同步 selection-dock 属性', async () => {
  probes.menus.mockClear(); probes.paintGlow.mockClear(); probes.preferences.sidebarChrome = null;
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 Chrome/134.0.0.0');
  const fakeContext = {
    createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
    putImageData: vi.fn(),
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(fakeContext as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/png;base64,AA==');
  const idleQueue: IdleRequestCallback[] = [];
  vi.stubGlobal('requestIdleCallback', (cb: IdleRequestCallback) => idleQueue.push(cb));
  vi.stubGlobal('cancelIdleCallback', () => { idleQueue.length = 0 });
  const flushIdle = () => { while (idleQueue.length) idleQueue.shift()!({ didTimeout: false, timeRemaining: () => 16 }); };
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb));
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  const flushFrames = () => { while (frames.length) frames.shift()!(0); };
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  class StubResizeObserver { observe = vi.fn(); unobserve = vi.fn(); disconnect = vi.fn(); }
  vi.stubGlobal('ResizeObserver', StubResizeObserver);
  let ioCallback: IntersectionObserverCallback | null = null;
  const ioObserved = new Set<Element>();
  class StubIntersectionObserver {
    constructor(cb: IntersectionObserverCallback) { ioCallback = cb; }
    observe = vi.fn((el: Element) => { ioObserved.add(el); });
    unobserve = vi.fn((el: Element) => { ioObserved.delete(el); });
    disconnect = vi.fn(() => { ioObserved.clear(); });
  }
  vi.stubGlobal('IntersectionObserver', StubIntersectionObserver);

  document.body.innerHTML = [
    '<header class="top"><a id="brandHome"><span class="mark"></span><h1>原品牌</h1></a><button class="ib" id="filterBtn"></button><button class="ib" id="settingsBtn"></button></header>',
    '<aside id="drawer" data-sidebar-drawer><div id="drawerScroll"><div data-sidebar-head></div></div></aside>',
    '<main id="main"><div id="grid"></div><section data-shorts-strip></section></main>',
  ].join('');
  const drawer = document.getElementById('drawer')!;
  const main = document.getElementById('main')!;
  const grid = document.getElementById('grid')!;
  const shorts = document.querySelector<HTMLElement>('[data-shorts-strip]')!;
  Object.defineProperty(drawer, 'clientWidth', { configurable: true, value: 260 });
  Object.defineProperty(drawer, 'clientHeight', { configurable: true, value: 800 });
  const rect = (left: number, top: number, width: number, height: number): DOMRect =>
    ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) } as DOMRect);
  let gridLeft = 300;
  let shortsTop = 100;
  vi.spyOn(drawer, 'getBoundingClientRect').mockImplementation(() => rect(12, 12, 260, 800));
  vi.spyOn(main, 'getBoundingClientRect').mockImplementation(() => rect(284, 0, 1156, 1600));
  vi.spyOn(grid, 'getBoundingClientRect').mockImplementation(() => rect(gridLeft, 200, 1000, 1200));
  vi.spyOn(shorts, 'getBoundingClientRect').mockImplementation(() => rect(0, shortsTop, 1440, 220));

  const effects = await import('../src/application/effects');
  effects.renewApplicationEffects();
  const chrome = await import('../src/application/chrome.js');
  chrome.installChrome25();
  flushIdle();
  flushFrames();

  // 无溢出条相交且间距 300 - 272 = 28px < 42px -> edge 模式（仅最右 42px 贴图）。
  expect(ioObserved.has(shorts)).toBe(true);
  expect(drawer.dataset.drawerBackdrop).toBe('edge');
  const backdrop = drawer.querySelector<HTMLElement>(':scope > [data-glass-backdrop]')!;
  const edgeId = /#(peach-optic-\d+)/.exec(backdrop.style.getPropertyValue('--glass-edge-optic'))?.[1];
  expect(document.getElementById(edgeId || '')?.querySelector('feImage')?.getAttribute('width')).toBe('42');

  // 居中宽屏内容距抽屉右缘 360 - 272 = 88px >= 42px -> solid 模式（零滤镜，零 backdrop RenderPass）。
  gridLeft = 360;
  window.dispatchEvent(new Event('resize'));
  flushFrames();
  expect(drawer.dataset.drawerBackdrop).toBe('solid');
  expect(backdrop.style.getPropertyValue('--glass-edge-optic')).toBe('');
  expect(document.querySelectorAll('defs > filter').length).toBe(0);

  // 竖屏带进入视口并延伸到抽屉底下 -> 立即恢复 live 全幅玻璃。
  ioCallback!([{ target: shorts, isIntersecting: true } as unknown as IntersectionObserverEntry], {} as IntersectionObserver);
  flushFrames();
  expect(drawer.dataset.drawerBackdrop).toBe('live');
  const refract = drawer.querySelector<HTMLElement>(':scope > [data-glass-refract]')!;
  const liveId = /#(peach-optic-\d+)/.exec(refract.style.getPropertyValue('--glass-refract'))?.[1];
  expect(document.getElementById(liveId || '')?.querySelector('feImage')?.getAttribute('width')).toBe('260');

  // 开启「限制首页横滑范围」后忽略溢出条 -> 重新回到 solid 旁路。
  document.documentElement.setAttribute('data-contain-home-scroll', '');
  await Promise.resolve();
  flushFrames();
  expect(drawer.dataset.drawerBackdrop).toBe('solid');

  // 挂载 `[data-selection-dock]` 同步切换 `html[data-selection-dock-open]`。
  expect(document.documentElement.hasAttribute('data-selection-dock-open')).toBe(false);
  const dock = document.createElement('div');
  dock.setAttribute('data-selection-dock', '');
  document.body.append(dock);
  await Promise.resolve();
  await Promise.resolve();
  expect(document.documentElement.hasAttribute('data-selection-dock-open')).toBe(true);
  dock.remove();
  await Promise.resolve();
  await Promise.resolve();
  expect(document.documentElement.hasAttribute('data-selection-dock-open')).toBe(false);

  document.documentElement.removeAttribute('data-contain-home-scroll');
  effects.applicationEffects.dispose();
  expect(drawer.dataset.drawerBackdrop).toBeUndefined();
});
