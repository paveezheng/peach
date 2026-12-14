import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRoot } from 'react-dom/client';
import { act } from 'react';
import { createElement } from 'react';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import {
  bakeBlurRgba,
  clearBakedBlurCache,
  coverAnchor,
  frameCardArt,
  getBakedBlurCacheSize,
} from '../src/card-art/framing';
import {
  bakeAmbientFrameRgba,
  buildAmbientMaskAlpha,
  mountPlayerAmbient,
} from '../src/player/controls';
import { configurePlayer } from '../src/player/host';
import { useFolderStickyOffset } from '../src/react/catalog-folders/use-folder-sticky-offset';
import {
  buildThemeMaskAlpha,
  getThemeRevealMask,
  resetThemeRevealMaskCache,
} from '../src/theme-transition';

/** 合成多频彩色测试图（含平滑渐变、锐利边界与高饱和色块），用于严格度量预烘焙模糊的 PSNR。 */
function makeSyntheticRgba(width: number, height: number): Uint8ClampedArray {
  const out = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    const v = y / Math.max(1, height - 1);
    for (let x = 0; x < width; x++) {
      const u = x / Math.max(1, width - 1);
      const block = (u > 0.25 && u < 0.72 && v > 0.18 && v < 0.78) ? 1 : 0;
      const r = Math.round(35 + 170 * u + 40 * block * Math.sin(u * Math.PI * 3));
      const g = Math.round(50 + 130 * (1 - v) + 55 * (1 - block) * Math.cos(v * Math.PI * 2));
      const b = Math.round(65 + 145 * Math.sin((u + v) * Math.PI) + 30 * block);
      const p = (y * width + x) * 4;
      out[p] = Math.max(0, Math.min(255, r));
      out[p + 1] = Math.max(0, Math.min(255, g));
      out[p + 2] = Math.max(0, Math.min(255, b));
      out[p + 3] = 255;
    }
  }
  return out;
}

/** 区域平均下采样（精确模拟 GPU/Canvas 盒式降采样）。 */
function downsampleArea(src: Uint8ClampedArray, sw: number, sh: number, dw: number, dh: number): Uint8ClampedArray {
  const dst = new Uint8ClampedArray(dw * dh * 4);
  const scaleX = sw / dw, scaleY = sh / dh;
  for (let y = 0; y < dh; y++) {
    const y0 = Math.floor(y * scaleY), y1 = Math.max(y0 + 1, Math.min(sh, Math.ceil((y + 1) * scaleY)));
    for (let x = 0; x < dw; x++) {
      const x0 = Math.floor(x * scaleX), x1 = Math.max(x0 + 1, Math.min(sw, Math.ceil((x + 1) * scaleX)));
      let r = 0, g = 0, b = 0, a = 0, n = 0;
      for (let sy = y0; sy < y1; sy++) {
        for (let sx = x0; sx < x1; sx++) {
          const p = (sy * sw + sx) * 4;
          r += src[p]!; g += src[p + 1]!; b += src[p + 2]!; a += src[p + 3]!; n++;
        }
      }
      const q = (y * dw + x) * 4;
      dst[q] = Math.round(r / n);
      dst[q + 1] = Math.round(g / n);
      dst[q + 2] = Math.round(b / n);
      dst[q + 3] = Math.round(a / n);
    }
  }
  return dst;
}

/** 双线性放大（精确模拟 GPU 纹理采样器放大预烘焙低分辨率贴图）。 */
function upsampleBilinear(src: Uint8ClampedArray, sw: number, sh: number, dw: number, dh: number): Uint8ClampedArray {
  const dst = new Uint8ClampedArray(dw * dh * 4);
  for (let y = 0; y < dh; y++) {
    const fy = Math.max(0, Math.min(sh - 1, ((y + 0.5) * sh) / dh - 0.5));
    const y0 = Math.floor(fy), y1 = Math.min(sh - 1, y0 + 1), wy = fy - y0;
    for (let x = 0; x < dw; x++) {
      const fx = Math.max(0, Math.min(sw - 1, ((x + 0.5) * sw) / dw - 0.5));
      const x0 = Math.floor(fx), x1 = Math.min(sw - 1, x0 + 1), wx = fx - x0;
      const p00 = (y0 * sw + x0) * 4, p10 = (y0 * sw + x1) * 4;
      const p01 = (y1 * sw + x0) * 4, p11 = (y1 * sw + x1) * 4;
      const q = (y * dw + x) * 4;
      for (let c = 0; c < 4; c++) {
        const top = src[p00 + c]! * (1 - wx) + src[p10 + c]! * wx;
        const bot = src[p01 + c]! * (1 - wx) + src[p11 + c]! * wx;
        dst[q + c] = Math.round(top * (1 - wy) + bot * wy);
      }
    }
  }
  return dst;
}

/** 精确 2D 可分离连续高斯参考核 + 亮度/饱和度滤镜（作为全分辨率真实基准）。 */
function referenceGaussianRgba(
  src: Uint8ClampedArray,
  width: number,
  height: number,
  sigma: number,
  options: { brightness?: number; saturate?: number } = {},
): Uint8ClampedArray {
  const radius = Math.ceil(sigma * 3);
  const kernel = new Float32Array(radius * 2 + 1);
  let sum = 0;
  for (let k = -radius; k <= radius; k++) {
    const w = Math.exp(-(k * k) / (2 * sigma * sigma));
    kernel[k + radius] = w;
    sum += w;
  }
  for (let i = 0; i < kernel.length; i++) kernel[i] = kernel[i]! / sum;

  const horiz = new Float32Array(width * height * 3);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      let r = 0, g = 0, b = 0;
      for (let k = -radius; k <= radius; k++) {
        const sx = Math.max(0, Math.min(width - 1, x + k));
        const p = (y * width + sx) * 4;
        const w = kernel[k + radius]!;
        r += src[p]! * w; g += src[p + 1]! * w; b += src[p + 2]! * w;
      }
      const j = (y * width + x) * 3;
      horiz[j] = r; horiz[j + 1] = g; horiz[j + 2] = b;
    }
  }

  const brightness = options.brightness ?? 1;
  const s = options.saturate ?? 1;
  const useSat = Math.abs(s - 1) > 1e-4;
  const m00 = 0.213 + 0.787 * s, m01 = 0.715 - 0.715 * s, m02 = 0.072 - 0.072 * s;
  const m10 = 0.213 - 0.213 * s, m11 = 0.715 + 0.285 * s, m12 = 0.072 - 0.072 * s;
  const m20 = 0.213 - 0.213 * s, m21 = 0.715 - 0.715 * s, m22 = 0.072 + 0.928 * s;

  const out = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      let r = 0, g = 0, b = 0;
      for (let k = -radius; k <= radius; k++) {
        const sy = Math.max(0, Math.min(height - 1, y + k));
        const j = (sy * width + x) * 3;
        const w = kernel[k + radius]!;
        r += horiz[j]! * w; g += horiz[j + 1]! * w; b += horiz[j + 2]! * w;
      }
      if (useSat) {
        const nr = m00 * r + m01 * g + m02 * b;
        const ng = m10 * r + m11 * g + m12 * b;
        const nb = m20 * r + m21 * g + m22 * b;
        r = nr; g = ng; b = nb;
      }
      const p = (y * width + x) * 4;
      out[p] = Math.max(0, Math.min(255, Math.round(r * brightness)));
      out[p + 1] = Math.max(0, Math.min(255, Math.round(g * brightness)));
      out[p + 2] = Math.max(0, Math.min(255, Math.round(b * brightness)));
      out[p + 3] = 255;
    }
  }
  return out;
}

function computePsnr(a: Uint8ClampedArray, b: Uint8ClampedArray, channels = 4): number {
  let mse = 0;
  const pixels = a.length / 4;
  for (let i = 0; i < pixels; i++) {
    const p = i * 4;
    for (let c = 0; c < channels; c++) {
      const diff = a[p + c]! - b[p + c]!;
      mse += diff * diff;
    }
  }
  mse /= pixels * channels;
  if (mse === 0) return Infinity;
  return 10 * Math.log10((255 * 255) / mse);
}

function setImgDims(img: HTMLImageElement, w: number, h: number, complete = true): void {
  Object.defineProperty(img, 'naturalWidth', { configurable: true, value: w });
  Object.defineProperty(img, 'naturalHeight', { configurable: true, value: h });
  Object.defineProperty(img, 'complete', { configurable: true, value: complete });
}

afterEach(() => {
  clearBakedBlurCache();
  resetThemeRevealMaskCache();
  document.body.innerHTML = '';
  document.body.removeAttribute('style');
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('G1/G2 卡片就绪状态、48×27 烘焙模糊补底 LRU 缓存与像素等价性', () => {
  it('16:9 匹配封面标 data-art-ready 且不加黑边；4:3 留白封面标 data-letterbox；竖屏封面不标黑边', () => {
    document.body.innerHTML = [
      '<div data-media-pic id="match" style="--card-ratio:16/9"><span data-media-art><img src="/thumb?id=1"></span></div>',
      '<div data-media-pic id="letter" style="--card-ratio:16/9"><span data-media-art><img src="/thumb?id=2"></span></div>',
      '<div data-media-pic data-pic-portrait id="portrait" style="--card-ratio:9/16"><span data-media-art><img src="/thumb?id=3"></span></div>',
    ].join('');
    const matchPic = document.getElementById('match')!;
    const letterPic = document.getElementById('letter')!;
    const portraitPic = document.getElementById('portrait')!;
    setImgDims(matchPic.querySelector('img')!, 640, 360);
    setImgDims(letterPic.querySelector('img')!, 400, 300);
    setImgDims(portraitPic.querySelector('img')!, 480, 860);

    frameCardArt(document.body);

    expect(matchPic.hasAttribute('data-art-ready')).toBe(true);
    expect(matchPic.hasAttribute('data-letterbox')).toBe(false);
    expect(letterPic.hasAttribute('data-art-ready')).toBe(true);
    expect(letterPic.hasAttribute('data-letterbox')).toBe(true);
    expect(portraitPic.hasAttribute('data-art-ready')).toBe(true);
    expect(portraitPic.hasAttribute('data-letterbox')).toBe(false);
  });

  it('烘焙 48×27 模糊补底命中 blob: LRU（上限 256 自动 revokeObjectURL），跨源污染回退 CSS 滤镜', async () => {
    vi.stubGlobal('OffscreenCanvas', undefined);
    let blobSeq = 0;
    const created: string[] = [];
    const revoked: string[] = [];
    vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
      const url = `blob:peach-blur-${++blobSeq}`;
      created.push(url);
      return url;
    });
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
      revoked.push(url);
    });
    let taintNext = false;
    const fakeCtx = {
      clearRect: vi.fn(),
      drawImage: vi.fn(),
      getImageData: vi.fn((w: number, h: number) => {
        if (taintNext) throw new DOMException('Tainted canvas', 'SecurityError');
        return { data: makeSyntheticRgba(w, h) };
      }),
      putImageData: vi.fn(),
    };
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(fakeCtx as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (cb: BlobCallback) {
      cb(new Blob(['webp'], { type: 'image/webp' }));
    });

    // 1. 首次烘焙写入 blob URL 并标 data-cover-blur="baked"；同源第二张卡同步命中缓存。
    document.body.innerHTML = '<div data-media-pic id="p1" style="--card-ratio:16/9"><img class="poster cover whole" src="/cover?code=TEST-1&thumb=2"></div>'
      + '<div data-media-pic id="p2" style="--card-ratio:16/9"><img class="poster cover whole" src="/cover?code=TEST-1&thumb=2"></div>';
    const p1 = document.getElementById('p1')!;
    const p2 = document.getElementById('p2')!;
    const i1 = p1.querySelector('img')!;
    const i2 = p2.querySelector('img')!;
    setImgDims(i1, 800, 538);
    setImgDims(i2, 800, 538);

    coverAnchor(i1, 16 / 9);
    await Promise.resolve();
    await Promise.resolve();
    expect(p1.dataset.coverBlur).toBe('baked');
    expect(p1.style.getPropertyValue('--cover-blur')).toBe('url("blob:peach-blur-1")');

    coverAnchor(i2, 16 / 9);
    expect(p2.dataset.coverBlur).toBe('baked');
    expect(p2.style.getPropertyValue('--cover-blur')).toBe('url("blob:peach-blur-1")');
    expect(created).toHaveLength(1);

    // 2. 跨源画布污染时保持原 CSS 滤镜回退，不抛错。
    taintNext = true;
    const cross = document.createElement('div');
    cross.setAttribute('data-media-pic', '');
    cross.innerHTML = '<img class="poster cover whole" src="https://cdn.example/cover.jpg">';
    document.body.append(cross);
    setImgDims(cross.querySelector('img')!, 800, 538);
    coverAnchor(cross.querySelector('img')!, 16 / 9);
    await Promise.resolve();
    expect(cross.dataset.coverBlur).toBe('');
    expect(cross.style.getPropertyValue('--cover-blur')).toContain('https://cdn.example/cover.jpg');

    // 3. 写入 259 张新图（总计 260 张），LRU 严守 256 上限并回收最早的 4 个 blob URL。
    taintNext = false;
    for (let k = 2; k <= 260; k++) {
      const box = document.createElement('div');
      box.setAttribute('data-media-pic', '');
      box.innerHTML = `<img class="poster cover whole" src="/cover?code=LRU-${k}&thumb=2">`;
      document.body.append(box);
      setImgDims(box.querySelector('img')!, 800, 538);
      coverAnchor(box.querySelector('img')!, 16 / 9);
    }
    await Promise.resolve();
    await Promise.resolve();
    expect(getBakedBlurCacheSize()).toBe(256);
    expect(revoked).toHaveLength(4);
    expect(revoked[0]).toBe('blob:peach-blur-1');
  });

  it('48×27 烘焙模糊补底双线性放大到 384×216 相对全分辨率高斯参考 PSNR > 48 dB', () => {
    const fullW = 384, fullH = 216, smallW = 48, smallH = 27;
    const sigmaSmall = 2.9;
    const scale = fullW / smallW; // 8x
    const srcFull = makeSyntheticRgba(fullW, fullH);
    const reference = referenceGaussianRgba(srcFull, fullW, fullH, sigmaSmall * scale, { brightness: 0.5, saturate: 1 });

    const srcSmall = downsampleArea(srcFull, fullW, fullH, smallW, smallH);
    bakeBlurRgba(srcSmall, smallW, smallH, sigmaSmall, { brightness: 0.5, saturate: 1 });
    const upsampled = upsampleBilinear(srcSmall, smallW, smallH, fullW, fullH);

    const psnr = computePsnr(upsampled, reference, 3);
    expect(psnr).toBeGreaterThan(48);
  });
});

describe('G3 播放器 64×36 烘焙氛围光作用域隔离与像素等价性', () => {
  it('真实舞台中 --video-glow 只写入无子节点 [data-stage-glow] 与直接消费容器，不污染根 <dialog>，且采样走 16×9 CPU 画布', () => {
    document.body.innerHTML = [
      '<dialog id="stage" data-stage data-ambient>',
      '  <div data-stage-scroll>',
      '    <div data-stage-media><canvas data-ambient-canvas width="64" height="36"></canvas><video></video></div>',
      '    <aside data-stage-side></aside>',
      '    <section data-detail-continuation></section>',
      '  </div>',
      '</dialog>',
    ].join('');
    const stage = document.querySelector<HTMLDialogElement>('[data-stage]')!;
    const side = document.querySelector<HTMLElement>('[data-stage-side]')!;
    const continuation = document.querySelector<HTMLElement>('[data-detail-continuation]')!;
    const video = document.querySelector('video')!;
    configurePlayer({
      stage: () => stage,
      settings: () => ({ ambientMode: true, theaterMode: false, miniplayer: true, detailAutoplay: false, javImage: 'cover', seekSeconds: 10 }),
      saveSettings: () => {},
      toast: () => {},
      loadSourceStatus: async () => ({}),
      offlineReason: () => '',
    });
    Object.defineProperties(video, { readyState: { value: 2 }, paused: { value: true } });

    const contextCalls: Array<{ w: number; h: number; opts: unknown }> = [];
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (this: HTMLCanvasElement, _type: string, opts?: unknown) {
      contextCalls.push({ w: this.width, h: this.height, opts });
      return {
        drawImage: vi.fn(),
        clearRect: vi.fn(),
        getImageData: () => ({ data: new Uint8ClampedArray([90, 140, 200, 255]) }),
      } as unknown as CanvasRenderingContext2D;
    });

    const stop = mountPlayerAmbient(video);
    const glowBackdrop = stage.querySelector<HTMLElement>(':scope > [data-stage-glow]');
    expect(glowBackdrop).not.toBeNull();
    expect(stage.style.getPropertyValue('--video-glow')).toBe('');
    expect(glowBackdrop?.style.getPropertyValue('--video-glow')).toBe('rgb(90 140 200)');
    expect(side.style.getPropertyValue('--video-glow')).toBe('rgb(90 140 200)');
    expect(continuation.style.getPropertyValue('--video-glow')).toBe('rgb(90 140 200)');
    expect(contextCalls.some(c => c.w === 16 && c.h === 9 && (c.opts as { willReadFrequently?: boolean })?.willReadFrequently === true)).toBe(true);

    stop();
    expect(stage.querySelector(':scope > [data-stage-glow]')).toBeNull();
    expect(side.style.getPropertyValue('--video-glow')).toBe('');
    expect(continuation.style.getPropertyValue('--video-glow')).toBe('');
  });

  it('64×36 预烘焙氛围帧（模糊+1.45×饱和+椭圆渐晕）双线性放大到 320×180 相对全分辨率参考 PSNR > 48 dB', () => {
    const fullW = 320, fullH = 180, smallW = 64, smallH = 36;
    const sigmaSmall = 2.2;
    const scale = fullW / smallW; // 5x
    const srcFull = makeSyntheticRgba(fullW, fullH);
    const refBlur = referenceGaussianRgba(srcFull, fullW, fullH, sigmaSmall * scale, { brightness: 1, saturate: 1.45 });
    const refMask = buildAmbientMaskAlpha(fullW, fullH);
    for (let i = 0; i < refMask.length; i++) refBlur[i * 4 + 3] = refMask[i]!;

    const srcSmall = downsampleArea(srcFull, fullW, fullH, smallW, smallH);
    bakeAmbientFrameRgba(srcSmall, smallW, smallH, sigmaSmall);
    const upsampled = upsampleBilinear(srcSmall, smallW, smallH, fullW, fullH);

    // 按预乘 alpha 合成到深色画框上的最终可见像素对比，严格反映实际屏上显示。
    const compositeOverBlack = (rgba: Uint8ClampedArray) => {
      const vis = new Uint8ClampedArray(rgba.length);
      for (let i = 0; i < rgba.length; i += 4) {
        const a = rgba[i + 3]! / 255;
        vis[i] = Math.round(rgba[i]! * a);
        vis[i + 1] = Math.round(rgba[i + 1]! * a);
        vis[i + 2] = Math.round(rgba[i + 2]! * a);
        vis[i + 3] = 255;
      }
      return vis;
    };
    const psnr = computePsnr(compositeOverBlack(upsampled), compositeOverBlack(refBlur), 3);
    expect(psnr).toBeGreaterThan(48);
  });
});

describe('G4 useFolderStickyOffset 局部写入、整数防抖与读先于写批处理', () => {
  it('只写目录树宿主而非 document.body，无变化滚动不重复写入且不重读 main paddingBottom', () => {
    document.body.innerHTML = [
      '<div id="catalogFilter"><div data-catalog-frame></div></div>',
      '<main id="main"><aside id="catalogFoldersTree"></aside></main>',
      '<div id="reactHost"></div>',
    ].join('');
    const filter = document.querySelector<HTMLElement>('[data-catalog-frame]')!;
    const tree = document.getElementById('catalogFoldersTree')!;
    const main = document.getElementById('main')!;
    const reactHost = document.getElementById('reactHost')!;
    filter.style.top = '72px';
    main.style.paddingBottom = '90px';
    vi.spyOn(filter, 'getBoundingClientRect').mockReturnValue({ top: 72, height: 96, bottom: 168, left: 0, right: 800, width: 800, x: 0, y: 72, toJSON: () => ({}) } as DOMRect);
    let treeTop = 184;
    vi.spyOn(tree, 'getBoundingClientRect').mockImplementation(() => ({ top: treeTop, height: 400, bottom: treeTop + 400, left: 0, right: 224, width: 224, x: 0, y: treeTop, toJSON: () => ({}) } as DOMRect));
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    class StubResizeObserver { observe = vi.fn(); disconnect = vi.fn(); }
    vi.stubGlobal('ResizeObserver', StubResizeObserver);

    const setSpy = vi.spyOn(tree.style, 'setProperty');
    const bodySetSpy = vi.spyOn(document.body.style, 'setProperty');

    function Probe() {
      useFolderStickyOffset(true);
      return null;
    }

    const root = createRoot(reactHost);
    act(() => { root.render(createElement(Probe)); });

    expect(bodySetSpy).not.toHaveBeenCalled();
    expect(document.body.style.getPropertyValue('--folder-sticky-top')).toBe('');
    expect(tree.style.getPropertyValue('--folder-sticky-top')).toBe('184px');
    expect(tree.style.getPropertyValue('--folder-available-height')).toBe('610px');
    const initialWrites = setSpy.mock.calls.length;

    // 滚动但位置未跨整数像素：零额外样式写入。
    window.dispatchEvent(new Event('scroll'));
    while (frames.length) frames.shift()!(0);
    expect(setSpy.mock.calls.length).toBe(initialWrites);

    // 目录树实际滚动上移：仅更新变化的 `--folder-available-height`。
    treeTop = 200;
    window.dispatchEvent(new Event('scroll'));
    while (frames.length) frames.shift()!(0);
    expect(tree.style.getPropertyValue('--folder-available-height')).toBe('594px');
    expect(setSpy.mock.calls.length).toBe(initialWrites + 1);

    act(() => { root.unmount(); });
    expect(tree.style.getPropertyValue('--folder-sticky-top')).toBe('');
    expect(tree.style.getPropertyValue('--folder-available-height')).toBe('');
  });
});

describe('G7 主题切换 256×256 预烘焙径向遮罩缓存与解析等价性', () => {
  it('画布可用时只烘焙一次并缓存 PNG data-URI，不可用时回退 CSS radial-gradient', () => {
    const getContextSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      putImageData: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/png;base64,MASKDATA');

    const first = getThemeRevealMask();
    const second = getThemeRevealMask();
    expect(first).toBe('url("data:image/png;base64,MASKDATA")');
    expect(second).toBe(first);
    expect(getContextSpy).toHaveBeenCalledTimes(1);

    resetThemeRevealMaskCache();
    getContextSpy.mockReturnValue(null);
    expect(getThemeRevealMask()).toBe('radial-gradient(circle closest-side,#000 78%,#0006 88%,transparent)');
  });

  it('256×256 预烘焙遮罩双线性放大到 1024×1024 相对解析径向渐变 PSNR > 50 dB', () => {
    const smallAlpha = buildThemeMaskAlpha(256);
    const smallRgba = new Uint8ClampedArray(256 * 256 * 4);
    for (let i = 0; i < smallAlpha.length; i++) smallRgba[i * 4 + 3] = smallAlpha[i]!;

    const upRgba = upsampleBilinear(smallRgba, 256, 256, 1024, 1024);
    const refAlpha = buildThemeMaskAlpha(1024);
    const refRgba = new Uint8ClampedArray(1024 * 1024 * 4);
    for (let i = 0; i < refAlpha.length; i++) refRgba[i * 4 + 3] = refAlpha[i]!;

    const psnr = computePsnr(upRgba, refRgba, 4);
    expect(psnr).toBeGreaterThan(50);
  });
});
