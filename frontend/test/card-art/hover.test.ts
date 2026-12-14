/* 卡片悬停预览：起不起、什么时候进入长悬停、怎么收掉。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { configureHoverPreview, releaseHover, releaseHoverPreviews, wireHover, wireHoverContainer } from '../../src/card-art/hover';

const settings = { hoverDelaySeconds: 0, selecting: false, censored: false, enabled: true };

function card(): HTMLElement {
  const el = document.createElement('div');
  el.dataset.mediaCard = '';
  el.innerHTML = '<div data-media-pic=""></div>';
  document.body.append(el);
  return el;
}

const enter = (el: Element, relatedTarget: Element | null = null) =>
  el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true, relatedTarget }));
const leave = (el: HTMLElement) => el.dispatchEvent(new MouseEvent('mouseleave'));

beforeEach(() => {
  Object.assign(settings, { hoverDelaySeconds: 0, selecting: false, censored: false, enabled: true });
  configureHoverPreview({
    selecting: () => settings.selecting,
    censored: () => settings.censored,
    enabled: () => settings.enabled,
    delaySeconds: () => settings.hoverDelaySeconds,
  });
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
});

describe('悬停放大设置', () => {
  it('关闭时不启动计时，开启后按延迟放大', () => {
    const el = card();
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: true });
    enter(el);
    vi.advanceTimersByTime(10000);
    expect(el.hasAttribute('data-previewing')).toBe(false);
    leave(el);
    settings.hoverDelaySeconds = 3;
    enter(el);
    vi.advanceTimersByTime(340);
    expect(el.hasAttribute('data-previewing')).toBe(false);
    el.querySelector('img.ui-hvframes')!.dispatchEvent(new Event('load'));
    expect(el.hasAttribute('data-previewing')).toBe(true);
    vi.advanceTimersByTime(2999);
    expect(el.hasAttribute('data-longhover')).toBe(false);
    vi.advanceTimersByTime(1);
    expect(el.hasAttribute('data-longhover')).toBe(true);
    leave(el);
    expect(el.hasAttribute('data-previewing')).toBe(false);
    expect(el.hasAttribute('data-longhover')).toBe(false);
  });

  it('移入署名时收起作品预览，回到封面时重新开始', () => {
    const el = card();
    el.insertAdjacentHTML('beforeend', '<div data-media-meta><button data-media-who>艺人</button></div>');
    const picture = el.querySelector('[data-media-pic]')!;
    const artist = el.querySelector('[data-media-who]')!;
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: true });
    enter(artist);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
    enter(picture, artist);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('img.ui-hvframes')).not.toBeNull();
    enter(artist, picture);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
  });

  it('计时中关闭后不进入放大状态：延时到点时再读一次设置', () => {
    settings.hoverDelaySeconds = 3;
    const el = card();
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: true });
    enter(el);
    vi.advanceTimersByTime(340);
    el.querySelector('img.ui-hvframes')!.dispatchEvent(new Event('load'));
    settings.hoverDelaySeconds = 0;
    vi.advanceTimersByTime(3000);
    expect(el.hasAttribute('data-longhover')).toBe(false);
  });
});

describe('远端源只扫接触印相', () => {
  it('计费的本地或 SMB 来源也只用缓存预览帧', () => {
    for (const location of ['local', 'smb']) {
      const el = card();
      wireHover(el, { id: 7, location, cost: 'metered', has_thumb: true });
      enter(el);
      vi.advanceTimersByTime(340);
      expect(el.querySelector('video')).toBeNull();
      expect(el.querySelector('img.ui-hvframes')?.getAttribute('src')).toBe('/thumb?id=7');
      leave(el);
    }
  });

  it('停满 340 ms 才起扫视图，快速划过、滚动中不起；同一时间只保留一张卡，离开清空在途加载', () => {
    const preloads: HTMLImageElement[] = [];
    const RealImage = globalThis.Image;
    vi.stubGlobal('Image', class { constructor() { const img = new RealImage(); preloads.push(img); return img; } });
    const scrolling = window as unknown as { __scrolling?: boolean };
    const first = card();
    const second = card();
    wireHover(first, { id: 1, location: '115', has_thumb: true });
    wireHover(second, { id: 2, location: '115', has_thumb: true });
    // 快速滑过不发请求
    enter(first);
    vi.advanceTimersByTime(339);
    expect(first.querySelector('img.ui-hvframes')).toBeNull();
    leave(first);
    vi.advanceTimersByTime(500);
    expect(first.querySelector('img.ui-hvframes')).toBeNull();
    // 滚动中不起
    scrolling.__scrolling = true;
    enter(first);
    vi.advanceTimersByTime(340);
    expect(first.querySelector('img.ui-hvframes')).toBeNull();
    scrolling.__scrolling = false;
    // 悬停 340ms 后启动单次 /thumb 3x3 精灵图，零额外预载请求；移到第二张卡时收掉第一张卡（单活）
    enter(first);
    vi.advanceTimersByTime(340);
    const layer = first.querySelector<HTMLImageElement>('img.ui-hvframes')!;
    expect(layer.getAttribute('src')).toBe('/thumb?id=1');
    layer.dispatchEvent(new Event('load'));
    vi.advanceTimersByTime(430);
    expect(preloads).toHaveLength(0);
    enter(second);
    vi.advanceTimersByTime(340);
    expect(first.querySelector('img.ui-hvframes')).toBeNull();
    expect(layer.getAttribute('src')).toBe('');
    expect(second.querySelector('img.ui-hvframes')?.getAttribute('src')).toBe('/thumb?id=2');
    delete scrolling.__scrolling;
    vi.unstubAllGlobals();
  });

  it('叠一层扫视图，不碰封面那张图；移开就撤掉', () => {
    const el = card();
    el.querySelector('[data-media-pic]')!.innerHTML = '<img class="poster cover" src="/cover?code=A">';
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: true });
    expect(el.dataset.hoverMode).toBe('frames');
    enter(el);
    vi.advanceTimersByTime(340);
    const layer = el.querySelector<HTMLImageElement>('img.ui-hvframes');
    expect(layer?.getAttribute('src')).toBe('/thumb?id=7');
    expect(layer?.hidden).toBe(true);
    layer?.dispatchEvent(new Event('load'));
    expect(layer?.hidden).toBe(false);
    expect(el.querySelector('img.cover')?.getAttribute('src')).toBe('/cover?code=A');
    leave(el);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
  });

  it('不支持 object-view-box 时回退到逐格 /poster，下一格先拉到手再换上去', () => {
    const preloads: HTMLImageElement[] = [];
    const RealImage = globalThis.Image;
    vi.stubGlobal('CSS', { ...globalThis.CSS, supports: () => false });
    vi.stubGlobal('Image', class { constructor() { const img = new RealImage(); preloads.push(img); return img; } });
    const el = card();
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: true });
    enter(el);
    vi.advanceTimersByTime(340);
    const layer = el.querySelector<HTMLImageElement>('img.ui-hvframes')!;
    vi.advanceTimersByTime(430);
    expect(preloads).toHaveLength(0);
    layer.dispatchEvent(new Event('load'));
    vi.advanceTimersByTime(430);
    expect(preloads.map(img => img.getAttribute('src'))).toEqual(['/poster?id=7&c=5']);
    vi.advanceTimersByTime(430);
    expect(preloads).toHaveLength(1);
    expect(layer.getAttribute('src')).toBe('/poster?id=7&c=4');
    preloads[0]!.onload!(new Event('load'));
    expect(new URL(layer.src).search).toBe('?id=7&c=5');
    vi.advanceTimersByTime(430);
    expect(preloads[1]!.getAttribute('src')).toBe('/poster?id=7&c=6');
    preloads[1]!.onerror!(new Event('error'));
    vi.advanceTimersByTime(430);
    expect(preloads[2]!.getAttribute('src')).toBe('/poster?id=7&c=6');
    vi.unstubAllGlobals();
  });

  it('没有接触印相就不挂预览', () => {
    const el = card();
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: false });
    enter(el);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
  });

  it('首图与回退均失败撤掉图层和倒计时，保留封面；重新进入可以再取图', () => {
    settings.hoverDelaySeconds = 3;
    const el = card();
    el.querySelector('[data-media-pic]')!.innerHTML = '<img class="cover" src="/cover?id=7">';
    wireHover(el, { id: 7, location: '115', has_thumb: true });
    enter(el);
    vi.advanceTimersByTime(340);
    const layer = el.querySelector('img.ui-hvframes')!;
    expect(layer.getAttribute('src')).toBe('/thumb?id=7');
    layer.dispatchEvent(new Event('error'));
    // /thumb 失败自动回退到 /poster?id=7&c=4，若回退也失败再撤掉图层。
    expect(layer.getAttribute('src')).toBe('/poster?id=7&c=4');
    layer.dispatchEvent(new Event('error'));
    vi.advanceTimersByTime(5000);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
    expect(el.hasAttribute('data-previewing')).toBe(false);
    expect(el.hasAttribute('data-longhover')).toBe(false);
    expect(el.querySelector('img.cover')?.getAttribute('src')).toBe('/cover?id=7');
    leave(el); enter(el);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('img.ui-hvframes')).not.toBeNull();
  });

  it('卡片换资源后撤掉旧图层、计时与监听，只请求当前资源', () => {
    settings.hoverDelaySeconds = 3;
    const el = card();
    wireHover(el, { id: 7, location: '115', has_thumb: true });
    enter(el);
    vi.advanceTimersByTime(340);
    const old = el.querySelector('img.ui-hvframes')!;
    wireHover(el, { id: 8, location: '115', has_thumb: false });
    old.dispatchEvent(new Event('load'));
    enter(el); vi.advanceTimersByTime(5000);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
    expect(el.hasAttribute('data-longhover')).toBe(false);
    wireHover(el, { id: 9, location: '115', has_thumb: true });
    enter(el);
    vi.advanceTimersByTime(340);
    expect(el.querySelectorAll('img.ui-hvframes')).toHaveLength(1);
    expect(el.querySelector('img.ui-hvframes')?.getAttribute('src')).toBe('/thumb?id=9');
  });

  it('多选或遮挡时不起', () => {
    const el = card();
    wireHover(el, { id: 7, location: 'pikpak', has_thumb: true });
    settings.selecting = true;
    enter(el);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
    settings.selecting = false;
    settings.censored = true;
    enter(el);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
  });
});

describe('本地文件拉真视频', () => {
  it('停 340 ms 才起一段静音视频，同一时间只留一个', () => {
    const first = card();
    const second = card();
    wireHover(first, { id: 1, location: 'local' });
    wireHover(second, { id: 2, location: 'local' });
    expect(first.dataset.hoverMode).toBe('video');
    enter(first);
    vi.advanceTimersByTime(339);
    expect(first.querySelector('video.hv')).toBeNull();
    vi.advanceTimersByTime(1);
    const video = first.querySelector<HTMLVideoElement>('video.hv');
    expect(video?.getAttribute('src')).toBe('/hover-preview?id=1');
    expect(video?.muted).toBe(true);
    // 预切预览尚未生成或失败时无缝回退到 /stream?id=1。
    video!.dispatchEvent(new Event('error'));
    expect(video?.getAttribute('src')).toBe('/stream?id=1');
    enter(second);
    vi.advanceTimersByTime(340);
    expect(first.querySelector('video.hv')).toBeNull();
    expect(second.querySelector('video.hv')?.getAttribute('src')).toBe('/hover-preview?id=2');
  });

  it('支持 object-view-box 时远端接触印相走单次 /thumb 3x3 精灵步进，支持容器级悬停委托', () => {
    const origSupports = globalThis.CSS?.supports;
    vi.stubGlobal('CSS', { ...globalThis.CSS, supports: (prop: string) => prop === 'object-view-box' });
    const container = document.createElement('div');
    const el = document.createElement('div');
    el.dataset.mediaCard = '';
    el.dataset.id = '42';
    el.innerHTML = '<div data-media-pic=""></div>';
    container.append(el);
    document.body.append(container);
    const stop = wireHoverContainer(container, cardEl => cardEl === el ? { id: 42, location: 'pikpak', has_thumb: true } : null);
    try {
      enter(el);
      vi.advanceTimersByTime(340);
      const layer = el.querySelector<HTMLImageElement>('img.ui-hvframes')!;
      expect(layer.getAttribute('src')).toBe('/thumb?id=42');
      expect(layer.dataset.hoverSprite).toBe('3x3');
      const initialBox = layer.style.getPropertyValue('object-view-box');
      layer.dispatchEvent(new Event('load'));
      vi.advanceTimersByTime(430);
      expect(layer.style.getPropertyValue('object-view-box')).not.toBe(initialBox);
    } finally {
      stop();
      if (origSupports) vi.stubGlobal('CSS', { ...globalThis.CSS, supports: origSupports });
      else vi.unstubAllGlobals();
    }
  });

  it('预览视频取得首帧后才覆盖封面', () => {
    const el = card();
    wireHover(el, { id: 1, location: 'local' });
    enter(el);
    vi.advanceTimersByTime(340);
    const video = el.querySelector<HTMLVideoElement>('video.hv')!;
    let frame: (() => void) | undefined;
    Object.defineProperty(video, 'requestVideoFrameCallback', { value: (done: () => void) => { frame = done; return 1 } });
    video.dispatchEvent(new Event('loadedmetadata'));
    expect(video.hasAttribute('data-playing')).toBe(false);
    video.dispatchEvent(new Event('loadeddata'));
    expect(video.hasAttribute('data-playing')).toBe(false);
    frame?.();
    expect(video.hasAttribute('data-playing')).toBe(true);
    leave(el);
    expect(el.querySelector('video')).toBeNull();
  });

  it('滚动中划过的卡不起；到点时正在滚动也不放', () => {
    const scrolling = window as unknown as { __scrolling?: boolean };
    const el = card();
    wireHover(el, { id: 1, location: 'local' });
    scrolling.__scrolling = true;
    enter(el);
    vi.advanceTimersByTime(340);
    expect(el.querySelector('video.hv')).toBeNull();
    scrolling.__scrolling = false;
    enter(el);
    scrolling.__scrolling = true;
    vi.advanceTimersByTime(340);
    expect(el.querySelector('video.hv')).toBeNull();
    delete scrolling.__scrolling;
  });

  it('关掉「卡片悬停时播放视频预览」后只留静态图：本地不发 /stream，远端不扫接触印相，到点也不放', () => {
    settings.enabled = false;
    settings.hoverDelaySeconds = 3;
    const local = card(), remote = card();
    wireHover(local, { id: 1, location: 'local' });
    wireHover(remote, { id: 2, location: 'pikpak', has_thumb: true });
    enter(local); enter(remote);
    vi.advanceTimersByTime(5000);
    expect(local.querySelector('video')).toBeNull();
    expect(remote.querySelector('img.ui-hvframes')).toBeNull();
    expect(local.hasAttribute('data-previewing') || remote.hasAttribute('data-previewing')).toBe(false);
    leave(local);
    settings.enabled = true;
    enter(local);
    settings.enabled = false;
    vi.advanceTimersByTime(340);
    expect(local.querySelector('video')).toBeNull();
  });

  it('遮挡在防抖期间打开，到点也不放', () => {
    const el = card();
    wireHover(el, { id: 1, location: 'local' });
    enter(el);
    settings.censored = true;
    vi.advanceTimersByTime(340);
    expect(el.querySelector('video.hv')).toBeNull();
  });
});

describe('收掉预览', () => {
  it('releaseHover 收掉这张卡自己的预览；releaseHoverPreviews 留下 except 那张', () => {
    const kept = card();
    const dropped = card();
    wireHover(kept, { id: 1, location: 'pikpak', has_thumb: true });
    wireHover(dropped, { id: 2, location: 'pikpak', has_thumb: true });
    enter(kept);
    vi.advanceTimersByTime(340);
    expect(kept.querySelector('img.ui-hvframes')).not.toBeNull();
    // 直接给 dropped 挂一层预览以测试 releaseHoverPreviews 保留 except
    const extra = document.createElement('img');
    extra.className = 'ui-hvframes';
    dropped.querySelector('[data-media-pic]')!.append(extra);
    releaseHoverPreviews(document, kept);
    expect(kept.querySelector('img.ui-hvframes')).not.toBeNull();
    expect(dropped.querySelector('img.ui-hvframes')).toBeNull();
    releaseHover(kept);
    expect(kept.querySelector('img.ui-hvframes')).toBeNull();
  });

  it('卡片重画过、回调跟着旧元素走了，留在画面上的扫视图照样收掉', () => {
    const el = card();
    el.querySelector('[data-media-pic]')!.innerHTML = '<img class="ui-hvframes" src="/poster?id=1&c=4">';
    releaseHoverPreviews();
    expect(el.querySelector('img.ui-hvframes')).toBeNull();
  });

  it('无活动预览时滚动收尾走 O(1) 快速路径，不执行全树 querySelectorAll', () => {
    for (let i = 0; i < 12; i++) wireHover(card(), { id: 100 + i, location: 'local' });
    const spy = vi.spyOn(document, 'querySelectorAll');
    releaseHoverPreviews();
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });
});
