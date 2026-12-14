/* 图片落地之后的取景：头像按人脸放大，封面按人脸与正封框取景，过小的图原尺寸摆，加载中的
 * 框铺微光。
 *
 * 这些图都是模板字符串拼出来的（`./markup.ts`），没法逐张挂监听，所以由 `installCardArt`
 * 在 document 上挂一组捕获监听和一个 MutationObserver 统一接管。监听只能有一份：这个模块
 * 由 Application 与 React 页面共享源码，启动时只安装一次。 */
import { gateSweep, releaseSweep, SKELETON_REVEAL_DELAY } from '@peach/legacy/ui';

import { PANEL_ASPECT, WIDE_PANEL_ASPECT, WIDE_SLEEVE_RATIO_MIN, WIDE_SLEEVE_RATIO_MAX, panelFrame, relayoutJavImages, type JavLayout } from '../jav-artwork';
import { faceFrame } from './face-frame';
import { faceSourceScale, markClamp, nativeImageFit } from './native-image';

const devicePixels = () => window.devicePixelRatio || 1;
const AVATAR_STYLE_PROPS = ['position', 'right', 'bottom', 'left', 'top', 'width', 'height', 'max-width', 'max-height'] as const;
const ARTWORK_PIC_IMAGES = '.pic>img.poster,[data-media-art]>img,[data-media-pic]>img:not(.ui-hvframes),[data-mix-item-pic]>img';
const CARD_ART_SKIP_ANCESTORS = '#toasts,[data-overlay-track],[data-glass-backdrop],[data-glass-refract],[data-glass-drift],.glowlayer,svg,[role="tooltip"],[data-card-selection-rectangle],#boardLibraryMenu,#boardGlowMenu';

/** 触发封面派生档升级的缩放门槛：高于此倍率（设备像素 / 源像素）才往上换一档，避免轻微放大反复重下。 */
export const COVER_UPGRADE_SCALE = 1.35;

const BLUR_LRU_MAX = 256;
const bakedBlurCache = new Map<string, string>();
const bakedBlurInFlight = new Map<string, Promise<string | null>>();

interface BlurSurface {
  canvas: HTMLCanvasElement | OffscreenCanvas;
  ctx: CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;
}

const blurSurfacePool = new Map<string, BlurSurface | null>();

/** 计算 3 遍盒式模糊近似高斯 σ 的整数盒宽（Peter Kovesi 最优分解，PSNR > 50 dB）。 */
export function boxesForGauss(sigma: number, passes = 3): number[] {
  if (!(sigma > 0) || passes <= 0) return Array.from({ length: Math.max(0, passes) }, () => 1);
  const wIdeal = Math.sqrt((12 * sigma * sigma) / passes + 1);
  let wl = Math.floor(wIdeal);
  if (wl % 2 === 0) wl--;
  const wu = wl + 2;
  const mIdeal = (12 * sigma * sigma - passes * wl * wl - 4 * passes * wl - 3 * passes) / (-4 * wl - 4);
  const m = Math.round(mIdeal);
  const sizes: number[] = [];
  for (let i = 0; i < passes; i++) sizes.push(Math.max(1, i < m ? wl : wu));
  return sizes;
}

function boxBlurHorizontal(src: Float32Array, dst: Float32Array, w: number, h: number, radius: number): void {
  const iarr = 1 / (radius + radius + 1);
  for (let y = 0; y < h; y++) {
    const row = y * w;
    let ti = row * 3;
    let li = row * 3;
    let ri = (row + Math.min(w - 1, radius)) * 3;
    const fv0 = src[ti]!, fv1 = src[ti + 1]!, fv2 = src[ti + 2]!;
    const lvIdx = (row + w - 1) * 3;
    const lv0 = src[lvIdx]!, lv1 = src[lvIdx + 1]!, lv2 = src[lvIdx + 2]!;
    let val0 = (radius + 1) * fv0, val1 = (radius + 1) * fv1, val2 = (radius + 1) * fv2;
    for (let j = 0; j < radius; j++) {
      const idx = (row + Math.min(w - 1, j)) * 3;
      val0 += src[idx]!; val1 += src[idx + 1]!; val2 += src[idx + 2]!;
    }
    for (let x = 0; x <= radius && x < w; x++) {
      val0 += src[ri]! - fv0; val1 += src[ri + 1]! - fv1; val2 += src[ri + 2]! - fv2;
      dst[ti] = val0 * iarr; dst[ti + 1] = val1 * iarr; dst[ti + 2] = val2 * iarr;
      ti += 3;
      if (x + radius + 1 < w) ri += 3;
    }
    for (let x = radius + 1; x < w - radius; x++) {
      val0 += src[ri]! - src[li]!; val1 += src[ri + 1]! - src[li + 1]!; val2 += src[ri + 2]! - src[li + 2]!;
      dst[ti] = val0 * iarr; dst[ti + 1] = val1 * iarr; dst[ti + 2] = val2 * iarr;
      li += 3; ri += 3; ti += 3;
    }
    for (let x = Math.max(radius + 1, w - radius); x < w; x++) {
      const leftIdx = x - radius - 1 >= 0 ? (row + x - radius - 1) * 3 : row * 3;
      val0 += lv0 - src[leftIdx]!; val1 += lv1 - src[leftIdx + 1]!; val2 += lv2 - src[leftIdx + 2]!;
      dst[ti] = val0 * iarr; dst[ti + 1] = val1 * iarr; dst[ti + 2] = val2 * iarr;
      ti += 3;
    }
  }
}

function boxBlurVertical(src: Float32Array, dst: Float32Array, w: number, h: number, radius: number): void {
  const iarr = 1 / (radius + radius + 1);
  const stride = w * 3;
  for (let x = 0; x < w; x++) {
    let ti = x * 3;
    let li = ti;
    let ri = (Math.min(h - 1, radius) * w + x) * 3;
    const fv0 = src[ti]!, fv1 = src[ti + 1]!, fv2 = src[ti + 2]!;
    const lvIdx = ((h - 1) * w + x) * 3;
    const lv0 = src[lvIdx]!, lv1 = src[lvIdx + 1]!, lv2 = src[lvIdx + 2]!;
    let val0 = (radius + 1) * fv0, val1 = (radius + 1) * fv1, val2 = (radius + 1) * fv2;
    for (let j = 0; j < radius; j++) {
      const idx = (Math.min(h - 1, j) * w + x) * 3;
      val0 += src[idx]!; val1 += src[idx + 1]!; val2 += src[idx + 2]!;
    }
    for (let y = 0; y <= radius && y < h; y++) {
      val0 += src[ri]! - fv0; val1 += src[ri + 1]! - fv1; val2 += src[ri + 2]! - fv2;
      dst[ti] = val0 * iarr; dst[ti + 1] = val1 * iarr; dst[ti + 2] = val2 * iarr;
      ti += stride;
      if (y + radius + 1 < h) ri += stride;
    }
    for (let y = radius + 1; y < h - radius; y++) {
      val0 += src[ri]! - src[li]!; val1 += src[ri + 1]! - src[li + 1]!; val2 += src[ri + 2]! - src[li + 2]!;
      dst[ti] = val0 * iarr; dst[ti + 1] = val1 * iarr; dst[ti + 2] = val2 * iarr;
      li += stride; ri += stride; ti += stride;
    }
    for (let y = Math.max(radius + 1, h - radius); y < h; y++) {
      const topIdx = ((Math.max(0, y - radius - 1)) * w + x) * 3;
      val0 += lv0 - src[topIdx]!; val1 += lv1 - src[topIdx + 1]!; val2 += lv2 - src[topIdx + 2]!;
      dst[ti] = val0 * iarr; dst[ti + 1] = val1 * iarr; dst[ti + 2] = val2 * iarr;
      ti += stride;
    }
  }
}

/** 确定性 3 遍可分离高斯近似模糊 + 亮度/饱和度滤镜（兼容全部浏览器与离线单测，零跨引擎差异）。 */
export function bakeBlurRgba(
  rgba: Uint8ClampedArray,
  width: number,
  height: number,
  sigma: number,
  options: { brightness?: number; saturate?: number } = {},
): Uint8ClampedArray {
  const count = width * height;
  if (count <= 0) return rgba;
  const bufA = new Float32Array(count * 3);
  const bufB = new Float32Array(count * 3);
  for (let i = 0, j = 0; i < count; i++, j += 3) {
    const p = i * 4;
    bufA[j] = rgba[p]!;
    bufA[j + 1] = rgba[p + 1]!;
    bufA[j + 2] = rgba[p + 2]!;
  }
  const boxes = boxesForGauss(sigma, 3);
  for (const box of boxes) {
    const radius = (box - 1) >> 1;
    if (radius <= 0) continue;
    boxBlurHorizontal(bufA, bufB, width, height, radius);
    boxBlurVertical(bufB, bufA, width, height, radius);
  }
  const brightness = options.brightness ?? 1;
  const s = options.saturate ?? 1;
  const useSat = Math.abs(s - 1) > 1e-4;
  // W3C Filter Effects Level 1 saturate(s) 矩阵系数。
  const m00 = 0.213 + 0.787 * s, m01 = 0.715 - 0.715 * s, m02 = 0.072 - 0.072 * s;
  const m10 = 0.213 - 0.213 * s, m11 = 0.715 + 0.285 * s, m12 = 0.072 - 0.072 * s;
  const m20 = 0.213 - 0.213 * s, m21 = 0.715 - 0.715 * s, m22 = 0.072 + 0.928 * s;
  for (let i = 0, j = 0; i < count; i++, j += 3) {
    let r = bufA[j]!, g = bufA[j + 1]!, b = bufA[j + 2]!;
    if (useSat) {
      const nr = m00 * r + m01 * g + m02 * b;
      const ng = m10 * r + m11 * g + m12 * b;
      const nb = m20 * r + m21 * g + m22 * b;
      r = nr; g = ng; b = nb;
    }
    const p = i * 4;
    rgba[p] = Math.max(0, Math.min(255, Math.round(r * brightness)));
    rgba[p + 1] = Math.max(0, Math.min(255, Math.round(g * brightness)));
    rgba[p + 2] = Math.max(0, Math.min(255, Math.round(b * brightness)));
    rgba[p + 3] = 255;
  }
  return rgba;
}

function getCachedBlur(key: string): string | null {
  const hit = bakedBlurCache.get(key);
  if (!hit) return null;
  bakedBlurCache.delete(key);
  bakedBlurCache.set(key, hit);
  return hit;
}

function putCachedBlur(key: string, url: string): void {
  const existing = bakedBlurCache.get(key);
  if (existing && existing !== url && existing.startsWith('blob:')) URL.revokeObjectURL(existing);
  bakedBlurCache.delete(key);
  bakedBlurCache.set(key, url);
  while (bakedBlurCache.size > BLUR_LRU_MAX) {
    const oldestKey = bakedBlurCache.keys().next().value;
    if (oldestKey === undefined) break;
    const evicted = bakedBlurCache.get(oldestKey);
    bakedBlurCache.delete(oldestKey);
    if (evicted?.startsWith('blob:')) URL.revokeObjectURL(evicted);
  }
}

/** 释放所有烘焙模糊补底缓存并回收对应 `blob:` URL。 */
export function clearBakedBlurCache(): void {
  for (const url of bakedBlurCache.values()) {
    if (url.startsWith('blob:')) URL.revokeObjectURL(url);
  }
  bakedBlurCache.clear();
  bakedBlurInFlight.clear();
  blurSurfacePool.clear();
}

/** 当前 LRU 缓存中的烘焙模糊贴图数量（用于验证缓存上限与回收）。 */
export function getBakedBlurCacheSize(): number {
  return bakedBlurCache.size;
}

function acquireBlurSurface(width: number, height: number): BlurSurface | null {
  const key = `${width}x${height}`;
  if (blurSurfacePool.has(key)) return blurSurfacePool.get(key) ?? null;
  let surface: BlurSurface | null = null;
  try {
    if (typeof OffscreenCanvas === 'function' && typeof OffscreenCanvas.prototype.convertToBlob === 'function'
      && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const canvas = new OffscreenCanvas(width, height);
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      if (ctx) surface = { canvas, ctx };
    }
  } catch { /* 回退到 DOM canvas */ }
  if (!surface && typeof document !== 'undefined') {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (ctx) surface = { canvas, ctx };
  }
  blurSurfacePool.set(key, surface);
  return surface;
}

function encodeSurfaceToUrl(surface: BlurSurface): Promise<string | null> {
  const { canvas } = surface;
  if (typeof OffscreenCanvas === 'function' && canvas instanceof OffscreenCanvas) {
    return canvas.convertToBlob({ type: 'image/webp', quality: 0.82 })
      .catch(() => canvas.convertToBlob({ type: 'image/png' }))
      .then(blob => (blob && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') ? URL.createObjectURL(blob) : null)
      .catch(() => null);
  }
  const htmlCanvas = canvas as HTMLCanvasElement;
  if (typeof htmlCanvas.toBlob === 'function' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
    return new Promise<string | null>(resolve => {
      try {
        htmlCanvas.toBlob(blob => {
          if (blob) { resolve(URL.createObjectURL(blob)); return; }
          try { resolve(htmlCanvas.toDataURL('image/png')); } catch { resolve(null); }
        }, 'image/webp', 0.82);
      } catch {
        try { resolve(htmlCanvas.toDataURL('image/png')); } catch { resolve(null); }
      }
    });
  }
  try { return Promise.resolve(htmlCanvas.toDataURL('image/png')); } catch { return Promise.resolve(null); }
}

function requestBakedBlur(
  img: HTMLImageElement,
  key: string,
  width: number,
  height: number,
  sigma: number,
  options: { brightness?: number; saturate?: number },
): Promise<string | null> {
  const cached = getCachedBlur(key);
  if (cached) return Promise.resolve(cached);
  const inFlight = bakedBlurInFlight.get(key);
  if (inFlight) return inFlight;
  if (!img.naturalWidth || !img.naturalHeight) return Promise.resolve(null);
  const surface = acquireBlurSurface(width, height);
  if (!surface) return Promise.resolve(null);
  const { ctx } = surface;
  try {
    const natW = img.naturalWidth, natH = img.naturalHeight;
    const srcRatio = natW / natH, dstRatio = width / height;
    let sx = 0, sy = 0, sw = natW, sh = natH;
    if (srcRatio > dstRatio) {
      sw = natH * dstRatio;
      sx = (natW - sw) / 2;
    } else if (srcRatio < dstRatio) {
      sh = natW / dstRatio;
      sy = (natH - sh) / 2;
    }
    ctx.clearRect(0, 0, width, height);
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, width, height);
    const frame = ctx.getImageData(0, 0, width, height);
    bakeBlurRgba(frame.data, width, height, sigma, options);
    ctx.putImageData(frame, 0, 0);
  } catch {
    // 跨源未授权画布污染时静默回退到原 CSS 滤镜。
    return Promise.resolve(null);
  }
  const job = encodeSurfaceToUrl(surface).then(url => {
    bakedBlurInFlight.delete(key);
    if (url) putCachedBlur(key, url);
    return url;
  }, () => {
    bakedBlurInFlight.delete(key);
    return null;
  });
  bakedBlurInFlight.set(key, job);
  return job;
}

const isGridCardImage = (img: HTMLImageElement): boolean =>
  Boolean(img.closest('[data-media-card],[data-mix-card],.card'));

interface SizeReading { width: number; height: number }
interface CoverUpgradeReading { img: HTMLImageElement; tier: '1' | '2'; width: number; height: number; objectFit: string }

function applyAvatarFrame(img: HTMLImageElement, rect: SizeReading): void {
  const ring = img.parentElement;
  if (!ring) return;
  for (const name of AVATAR_STYLE_PROPS) img.style.removeProperty(name);
  // 取景完才露面（`09-skeleton.css`）：本函数同步写完样式，先标上；只有等框布局那条路撤掉。
  img.dataset.faceFramed = '';
  if (ring.dataset.nativeSmall === 'true') return;
  /* 图加载完时框还没布局，是真会发生的一整类情况：面板隐藏、`display:none` 的页签、
     缓存直出。那一刻框是 0×0，算出来的倍数只能是 1，而 `load` 不会再来第二次——
     放大于是静默地永不生效，页面上看不出和「这张图不需要放大」有任何区别。
     实测在资料页复现过：框已经 160×160、图也 complete，style 里却只有平移。
     等到框拿到尺寸再算一次，等不到就维持不放大。 */
  if (!(rect.width > 0 && rect.height > 0)) {
    if (typeof ResizeObserver !== 'function') return;
    // 框是 0×0 时本来也看不见；等它量到尺寸、取完景再露面。
    delete img.dataset.faceFramed;
    const watch = new ResizeObserver(() => {
      const now = ring.getBoundingClientRect();
      if (!(now.width > 0 && now.height > 0)) return;
      watch.disconnect();
      applyAvatarFrame(img, now);
    });
    watch.observe(ring);
    return;
  }
  const [cx = NaN, cy = NaN, faceW = NaN, imgW = NaN, imgH = NaN] = String(img.dataset.facebox).split(' ').map(Number);
  /* 索引页取的是实体图的派生件，边车记的是原件像素：等比缩过的仍是同一张图，按比例
     换算就对得上。脸心是归一化的，不跟着缩；脸框和图的像素一起乘，`faceZoom` 里那条
     无损上限才问得到手上这张真有多少像素。比例为 0 是换成了别的图，那时退回几何居中。 */
  const scale = faceSourceScale(img.naturalWidth, img.naturalHeight, imgW, imgH);
  if (!scale) {
    img.style.objectPosition = '50% 50%';
    return;
  }
  const frame = faceFrame({ cx, cy, faceW: faceW * scale, imgW: imgW * scale, imgH: imgH * scale },
    { w: rect.width, h: rect.height }, devicePixels());
  // 放不大就一个字都不写：留下的是 CSS 里那份几何，`object-position` 照旧生效。
  if (!frame) return;
  const s = img.style;
  // `inset:0` 定了 right/bottom，和这里的 left+width 过约束；显式撤掉，不靠浏览器取舍。
  s.position = 'absolute'; s.right = 'auto'; s.bottom = 'auto';
  s.left = `${frame.left}%`; s.top = `${frame.top}%`;
  s.width = `${frame.width}%`; s.height = `${frame.height}%`;
  /* 宽常常超过框宽。React 岛的 Tailwind 预检给每张 img `max-width:100%`，会把宽夹回框宽、
     高照样放大，脸偏到左边、右侧露出底色；内联撤掉，图落在哪个容器里都不用再各补一条。 */
  s.maxWidth = 'none'; s.maxHeight = 'none';
}

/* 圆框里那张图按人脸取景。放大靠改 img 自己的尺寸和偏移，不用 transform：
   `object-position` 只能在 cover 裁掉的那部分里挪，方图根本没得挪，而 transform
   缩放会连圆框的描边一起放大。元素撑到「图按 cover 缩放再乘倍数」那么大，再用负偏移
   把脸心拉到框心，圆框的 `overflow:hidden` 负责裁——和不放大时是同一套几何。 */
export function avatarFrame(img: HTMLImageElement): void {
  // 量的是直接父框：先读尺寸再写样式，避免同步先写后读触发强制回流。
  const ring = img.parentElement;
  if (!ring) return;
  const rect = ring.dataset.nativeSmall === 'true' ? { width: 0, height: 0 } : ring.getBoundingClientRect();
  applyAvatarFrame(img, rect);
}

/* 官方封面有三种形态，实测过：整张封套约 1.48（左侧是剧照拼贴，右侧才是正封），
   竖版正封约 0.70（本身就是正封，没有左半边可裁），16:9 官方剧照约 1.78（整幅
   都是画面，没有「正封那一块」可推）。所以取景不能写死「取右边」，得等图片加载后
   按它自己的宽高比分流——服务端没存这个比例，也不该为此再存一份。
   剧照必须自成一档：把 1.78 归进 front 就会按写死的 50% 取横向中段，人偏在一侧
   就整个被切掉，而大图容器比所有封面都竖、纵向锚点在那里根本不生效。 */
export function coverAnchor(img: HTMLImageElement, ratio?: number): void {
  const r = img.naturalWidth / img.naturalHeight;
  /* 容器比例在写任何样式之前读：先写再读，`getComputedStyle` 就得把刚弄脏的样式当场重算。
     调用方手里已经有这个数（播放墙每格自己写 `--card-ratio`）就直接传进来，一次也不读。 */
  const car = r ? ratio ?? coverRatio(img) : 0;
  const pic = img.closest<HTMLElement>('.pic,[data-media-pic]');
  if (pic) {
    pic.style.removeProperty('--cover-blur');
    delete pic.dataset.coverBlur;
    delete pic.dataset.coverBlurSrc;
  }
  if (!r) return;
  img.classList.remove('panel');
  if (img.dataset.coverFill === 'panel') img.dataset.coverFill = '';
  ['--panel-aspect', '--panel-clip', '--panel-left', '--panel-top', '--panel-height', '--cover-x', '--cover-y']
    .forEach(name => img.style.removeProperty(name));
  const code = img.dataset.coverCode || new URL(img.currentSrc || img.src, location.href).searchParams.get('code') || '';
  /* 装好的 DMM 竖版正封本身就是正封：人脸、整幅标记和正封框描述的都是横图，这张一概不用。
     FC2 封面是整幅画面，横向取景跟随人脸；宽高比不代表有 DVD 正封。 */
  img.dataset.frame = showsFront(img) ? 'front'
    : img.dataset.coverLayout === 'still' || /^FC2(?:-PPV)?-/i.test(code) ? 'still' : wideSleeve(img) ? 'sleeve' : r >= 1.65 ? 'still' : r > 1.2 ? 'sleeve' : 'front';
  if (img.dataset.frame === 'front' && showsFront(img)) {
    if (Math.abs(r / car - 1) > .02) coverBackdrop(img);
    return;
  }
  /* `object-position` 的百分比说的是「图片上这个点对齐可见窗口的同一个百分比位置」，
     不是「这个点落到窗口正中」。所以人脸中心原样当锚点只能保证脸还在画面里：0.81
     那种偏右的脸会贴着窗口右缘，图片右边还剩一截永远露不出来。可见窗口占图片 w 时，
     让人脸落到正中的锚点是 (face - w/2) / (1 - w)。夹回 0–1 是因为脸离图片边缘不足
     半个窗口时窗口已经顶到边，再往外推只会把图片外面推进来。 */
  const center = (name: string, face: number | null, visible: number) => {
    // 只给被裁的那个轴算。`object-fit:cover` 一次只裁一个轴，另一个轴整幅可见
    // （visible>=1），那里的 object-position 是死值，算了也不生效。
    if (face == null || !(visible > 0 && visible < 1)) return;
    const pct = Math.min(1, Math.max(0, (face - visible / 2) / (1 - visible)));
    img.style.setProperty(name, `${Math.round(pct * 100)}%`);
  };
  center('--cover-x', coverFace(img, 'cx'), car / r);
  center('--cover-y', coverFace(img, 'cy'), r / car);
  posterPanel(img, car);
  // 传统封面的整图与竖版正封保持完整，比例不同处用同图补底；整幅大封保持纯色底。
  if (!img.hasAttribute('data-cover-fill') && img.dataset.frame !== 'still' && (img.classList.contains('whole') || img.dataset.frame === 'front')
    && Math.abs(r / car - 1) > .02) coverBackdrop(img);
}

/* 只把折痕右边那块正封摆进卡片，封底一个像素都不露。折痕位置在 `data-posterbox` 里，
   换算要的容器比例只有页面知道，两边在这里才凑齐。 */
export function posterPanel(img: HTMLImageElement, ratio: number): void {
  if (!img.hasAttribute('data-poster-manual') && (img.dataset.frame === 'front' || img.dataset.coverLayout === 'still')) return;
  let [x0 = NaN, imgW = NaN, imgH = NaN, y0 = NaN, x1 = NaN, y1 = NaN] = String(img.dataset.posterbox || '').split(' ').map(Number);
  /* 没有框的双页封套按先验从右缘量回去，与服务端折痕找不到时的比例框一致。 */
  if (!img.dataset.posterbox && img.dataset.frame === 'sleeve') {
    imgW = img.naturalWidth; imgH = img.naturalHeight;
    x0 = Math.round(imgW - (wideSleeve(img) ? WIDE_PANEL_ASPECT : PANEL_ASPECT) * imgH); y0 = 0; x1 = imgW; y1 = imgH;
  }
  /* 框是按那一版源图的像素算的，而封面会被更大的那张原子替换。尺寸对不上就说明
     框描述的是另一张图，落在这张上是一块错位的区域——而错位在页面上和「本来就该
     这么取景」看不出区别，所以宁可退回回退值。 */
  // 卡片先取的是等比缩小的派生档，框的百分比在等比缩放下不变，所以认缩小，不认别的图。
  if (!faceSourceScale(img.naturalWidth, img.naturalHeight, imgW, imgH)) return;
  const panelAspect = (x1 - x0) / (y1 - y0);
  const sourceAspect = imgW / imgH;
  const widePanel = sourceAspect >= WIDE_SLEEVE_RATIO_MIN && sourceAspect < WIDE_SLEEVE_RATIO_MAX
    && Math.abs(panelAspect - WIDE_PANEL_ASPECT) <= .02;
  const fill = img.hasAttribute('data-cover-fill');
  const frame = panelFrame({ x0, y0, x1, y1, px: [imgW, imgH] }, ratio, wideSleeve(img) || widePanel,
    fill ? { x: coverFace(img, 'cx'), y: coverFace(img, 'cy') } : undefined);
  if (!frame) return;
  img.style.setProperty('--panel-aspect', `${img.naturalWidth} / ${img.naturalHeight}`);
  img.classList.add('panel');
  if (fill) img.dataset.coverFill = 'panel';
  img.style.setProperty('--panel-clip',
    `${frame.clip.top}% ${frame.clip.right}% ${frame.clip.bottom}% ${frame.clip.left}%`);
  img.style.setProperty('--panel-left', `${frame.left}%`);
  img.style.setProperty('--panel-top', `${frame.top}%`);
  img.style.setProperty('--panel-height', `${frame.height}%`);
  if (!fill && img.dataset.frame !== 'still' && img.classList.contains('front')
    && Math.abs(panelAspect / ratio - 1) > .02) coverBackdrop(img);
}

/** 传统正封的留白使用预烘焙 48×27 模糊补底（跨源或无画布时无缝回退到原 CSS 模糊滤镜）。 */
function coverBackdrop(img: HTMLImageElement): void {
  const rawSrc = img.dataset.thumbSrc || img.currentSrc || img.src;
  const src = rawSrc.replace(/"/g, '%22');
  const pic = img.closest<HTMLElement>('.pic,[data-media-pic]');
  if (!pic) return;
  const key = `cover:${rawSrc}`;
  pic.dataset.coverBlurSrc = rawSrc;
  const cached = getCachedBlur(key);
  if (cached) {
    pic.style.setProperty('--cover-blur', `url("${cached}")`);
    pic.dataset.coverBlur = 'baked';
    return;
  }
  pic.style.setProperty('--cover-blur', `url("${src}")`);
  pic.dataset.coverBlur = '';
  void requestBakedBlur(img, key, 48, 27, 2.9, { brightness: 0.5, saturate: 1 }).then(url => {
    if (!url || !pic.isConnected || pic.dataset.coverBlurSrc !== rawSrc) return;
    pic.style.setProperty('--cover-blur', `url("${url}")`);
    pic.dataset.coverBlur = 'baked';
  });
}

/** 播放墙详情顶部背景洗色：预烘焙 32×32 低分辨率模糊，消除大尺寸 CSS `filter: blur(23px)`。 */
function bakeWallDetailWash(img: HTMLImageElement): void {
  const washPic = img.closest<HTMLElement>('[data-wall-detail-wash] [data-media-pic]');
  if (!washPic || !img.naturalWidth || !img.naturalHeight) return;
  const rawSrc = img.dataset.thumbSrc || img.currentSrc || img.src;
  const key = `wash:${rawSrc}`;
  washPic.dataset.washBlurSrc = rawSrc;
  const cached = getCachedBlur(key);
  if (cached) {
    washPic.style.setProperty('--wall-wash-blur', `url("${cached}")`);
    washPic.dataset.washBlur = 'baked';
    return;
  }
  delete washPic.dataset.washBlur;
  void requestBakedBlur(img, key, 32, 32, 2.5, { brightness: 1, saturate: 0.72 }).then(url => {
    if (!url || !washPic.isConnected || washPic.dataset.washBlurSrc !== rawSrc) return;
    washPic.style.setProperty('--wall-wash-blur', `url("${url}")`);
    washPic.dataset.washBlur = 'baked';
  });
}

/** 这一格现在显示的是装好的竖版正封吗：地址带 `front=1`。 */
function showsFront(img: HTMLImageElement): boolean {
  return Boolean(img.dataset.coverFront) && /[?&]front=1(?=&|$)/.test(img.getAttribute('src') || '');
}

function wideSleeve(img: HTMLImageElement): boolean {
  const code = img.dataset.coverCode || new URL(img.currentSrc || img.src, location.href).searchParams.get('code') || '';
  const ratio = img.naturalWidth / img.naturalHeight;
  return !/^FC2(?:-PPV)?-/i.test(code)
    && (img.dataset.wideSleeve === '1' || /^(CWPBD|SMBD)-/i.test(code))
    && ratio >= WIDE_SLEEVE_RATIO_MIN && ratio < WIDE_SLEEVE_RATIO_MAX;
}

function readUpgradeCandidate(img: HTMLImageElement): CoverUpgradeReading | null {
  const tier = /[?&]thumb=([12])(?=&|$)/.exec(img.src)?.[1] as '1' | '2' | undefined;
  if (!tier || !img.naturalWidth) return null;
  // 普通卡片网格最高只升级到 1600px（thumb=1），避免列表里成批拉取多 MB 原件 `/cover`。
  if (tier === '1' && isGridCardImage(img)) return null;
  const { width, height } = img.getBoundingClientRect();
  const objectFit = getComputedStyle(img).objectFit;
  return { img, tier, width, height, objectFit };
}

function applyUpgradeCover(reading: CoverUpgradeReading): void {
  const { img, tier, width, height, objectFit } = reading;
  if (!img.naturalWidth) return;
  const pick = objectFit === 'contain' ? Math.min : Math.max;
  const scale = pick(width / img.naturalWidth, height / img.naturalHeight) * devicePixels();
  if (!(scale > COVER_UPGRADE_SCALE)) return;
  img.dataset.thumbSrc ||= img.src;
  img.src = tier === '2'
    ? img.src.replace(/([?&])thumb=2(?=&|$)/, '$1thumb=1')
    : img.src.replace(/[?&]thumb=1(?=&|$)/, '');
}

/* 卡片先取封面的派生档（`/cover?thumb=2` 或 `thumb=1`，见 `cardCoverUrl`）：高清原件一张
   解码 38 MB，一页几十张挤爆解码缓存，来回滚动时滚走的被清掉、滚回来现解，那一段是空白。
   取景落定之后量这张图在屏幕上铺开多大：只有明显超出阈值（`COVER_UPGRADE_SCALE`）才往上换一档——
   800 那档换 1600 那档；普通卡片网格止步于 1600 那档，独立大位才按需换回原件。
   `thumbSrc` 只记第一张派生档：模糊补底复用已经到手的那张小图。 */
export function upgradeCover(img: HTMLImageElement): void {
  const reading = readUpgradeCandidate(img);
  if (reading) applyUpgradeCover(reading);
}

/* 容器比例只有 `.pic` 的 `--card-ratio` 知道：竖屏开关、JAV 大图和普通卡片各写一个
   值，在这里按 layout 重算迟早会和它分叉。自定义属性会继承，直接从图片上读；
   `aspect-ratio` 允许 `16/9` 这种写法，所以两种形式都得认。
   卡片框自己的行内样式写着这个值时直接读行内：框与图之间那一层不另设比例，读到的就是计算值，
   而 `getComputedStyle` 赶上刚插进来的一批卡片会先把整棵样式树重算一遍。框上没写的（比例
   写在更外层的网格上）才读计算样式。 */
export function coverRatio(img: HTMLImageElement): number {
  if (img.hasAttribute('data-cover-fill')) return 1;
  const inline = img.closest<HTMLElement>('.pic,[data-media-pic]')?.style.getPropertyValue('--card-ratio').trim();
  const parts = (inline || getComputedStyle(img).getPropertyValue('--card-ratio').trim()).split('/').map(Number);
  const r = parts.length === 2 ? Number(parts[0]) / Number(parts[1]) : Number(parts[0]);
  return Number.isFinite(r) && r > 0 ? r : 16 / 9;
}

export function coverFace(img: HTMLImageElement, axis: 'cx' | 'cy'): number | null {
  const face = parseFloat(img.dataset[axis] ?? '');
  return Number.isFinite(face) ? face : null;
}

/* 封面与头像的加载态，和换头像那一格同一形态：图还在路上时框上铺一层微光，到手后
   微光淡出并糊掉（`09-skeleton.css` 的 `.imgwait`）。图是模板字符串拼进来的，逐张挂
   监听做不到，所以在插进页面时看一眼：已经 `complete` 的（缓存里直接解码的那种）
   什么都不标，页面每次重绘都不会闪一下微光。标上之后 `load` 一定会来——图已经挂在
   文档上，捕获阶段的监听收得到；取不到图的 `error` 同样收尾，不让微光盖住首字母。
   收尾后类名一并摘掉：没到门槛就到手的直接摘，淡出过的等淡出完再摘，封面上平时不留
   那层 `::after`。React 索引页的头像框（`[data-person-ring]`）与资料卡的大位、同台艺人
   （`[data-entity-portrait]`、`[data-hero-ring]`）里那张图同样由这一层拼，插进页面时照样
   被这里看见。 */
const PENDING_IMAGES = '.pic>img.poster,[data-media-art]>img,.ring>img,[data-tier-ring]>img,[data-person-ring]>img,[data-entity-portrait]>img,[data-hero-ring]>img';
const pendingSince = new WeakMap<Element, number>();

/** 插进页面时还没到手的图，在框上标 `imgwait`。 */
export function watchPendingImages(node: Element): void {
  const found = node.matches(PENDING_IMAGES) ? [node] : node.querySelectorAll(PENDING_IMAGES);
  for (const img of found) {
    if (!(img as HTMLImageElement).complete && img.parentElement) {
      img.parentElement.classList.add('imgwait'); pendingSince.set(img.parentElement, performance.now());
      gateSweep(img.parentElement);
      const pic = img.closest<HTMLElement>('.pic,[data-media-pic],[data-mix-item-pic]');
      if (pic) { delete pic.dataset.artReady; delete pic.dataset.letterbox; }
    }
  }
}

/** 图到手或取不到：收掉框上那层微光。等得不够久的直接摘，否则淡出完再摘。 */
export function settleImage(img: HTMLImageElement): void {
  const box = img.parentElement;
  if (!box?.classList.contains('imgwait')) return;
  releaseSweep(box);
  if (performance.now() - (pendingSince.get(box) ?? NaN) < SKELETON_REVEAL_DELAY) { box.classList.remove('imgwait'); return; }
  box.classList.replace('imgwait', 'ui-imgdone');
  const pic = img.closest<HTMLElement>('.pic,[data-media-pic],[data-mix-item-pic]');
  if (pic) pic.dataset.artFading = '';
  let timer: ReturnType<typeof setTimeout> | undefined;
  const drop = (event?: Event) => {
    if (event && (event.target !== box || (event as TransitionEvent).pseudoElement !== '::after')) return;
    box.removeEventListener('transitionend', drop); clearTimeout(timer); box.classList.remove('ui-imgdone');
    if (pic) delete pic.dataset.artFading;
  };
  box.addEventListener('transitionend', drop);
  // 兜底：面板藏在后台或动效归零时 `transitionend` 不会来。
  timer = setTimeout(drop, 1000);
}

interface FitReading { box: HTMLElement; width: number; height: number }

function readFitNative(img: HTMLImageElement): FitReading | null {
  const box = img.closest<HTMLElement>('[data-fit-native]');
  if (!box || !img.naturalWidth) return null;
  return { box, width: box.clientWidth, height: box.clientHeight };
}

function applyFitNative(img: HTMLImageElement, { box, width: boxW, height: boxH }: FitReading): void {
  /* 超扁、超高的标识另走一条：短边撑到下限、长边两头裁掉（`[data-native-clamp]` 换成 cover），
     不补底——那一圈模糊放大的是一道线，只会糊成一大块。 */
  const clamp = box.dataset.fitNative === 'mark'
    ? markClamp(img.naturalWidth, img.naturalHeight, boxW, boxH) : null;
  box.dataset.nativeClamp = String(!!clamp);
  if (clamp) {
    box.dataset.nativeSmall = 'false';
    delete box.dataset.markBlur;
    delete box.dataset.markBlurSrc;
    box.style.setProperty('--markw', clamp.width + 'px');
    box.style.setProperty('--markh', clamp.height + 'px');
    box.style.setProperty('--markbg', 'none');
    return;
  }
  // 版式切换会改变框的大小，每次按屏幕像素密度重新判断。
  const { small, width, height } = nativeImageFit(img.naturalWidth, img.naturalHeight, boxW, boxH, devicePixels());
  box.dataset.nativeSmall = String(small);
  box.style.setProperty('--markw', small ? width + 'px' : '100%');
  box.style.setProperty('--markh', small ? height + 'px' : '100%');
  if (!small) {
    delete box.dataset.markBlur;
    delete box.dataset.markBlurSrc;
    box.style.setProperty('--markbg', 'none');
    return;
  }
  const rawSrc = img.currentSrc || img.src;
  const src = rawSrc.replace(/"/g, '%22');
  const key = `mark:${rawSrc}`;
  box.dataset.markBlurSrc = rawSrc;
  const cached = getCachedBlur(key);
  if (cached) {
    box.style.setProperty('--markbg', `url("${cached}")`);
    box.dataset.markBlur = 'baked';
    return;
  }
  delete box.dataset.markBlur;
  box.style.setProperty('--markbg', `url("${src}")`);
  void requestBakedBlur(img, key, 32, 32, 2.25, { brightness: 1, saturate: 1.4 }).then(url => {
    if (!url || !box.isConnected || box.dataset.nativeSmall !== 'true' || box.dataset.markBlurSrc !== rawSrc) return;
    box.style.setProperty('--markbg', `url("${url}")`);
    box.dataset.markBlur = 'baked';
  });
}

function applyPicReadyState(img: HTMLImageElement, pic: HTMLElement | null, picRatio: number): void {
  if (!pic || !img.naturalWidth || !img.naturalHeight) return;
  pic.dataset.artReady = '';
  const fillsFrame = pic.hasAttribute('data-pic-portrait')
    || img.classList.contains('cover')
    || Boolean(img.closest('[data-follow-image],[data-wall-detail-wash]'))
    || (pic.hasAttribute('data-mix-item-pic') && Boolean(img.closest('[data-media-kind="image"]')));
  if (fillsFrame) {
    delete pic.dataset.letterbox;
    return;
  }
  const imgRatio = img.naturalWidth / img.naturalHeight;
  const letterbox = picRatio > 0 && Math.abs(imgRatio / picRatio - 1) > 0.02;
  if (letterbox) pic.dataset.letterbox = '';
  else delete pic.dataset.letterbox;
}

/* 缓存图插进页面的第一帧就画出来了，`load` 却排在下一个任务里：不在这里先取景，那一帧
   要么藏着（`09-skeleton.css`），要么是几何居中。观察回调是微任务，赶在绘制之前。
   不限于 `PENDING_IMAGES` 那几种框：带脸框的头像散在各页，哪里的都一样要先取景。 */
export function frameCachedImages(node: Element): void {
  const framed = `img.cover,img[data-facebox],${ARTWORK_PIC_IMAGES}`;
  const found = node.matches(framed) ? [node] : node.querySelectorAll(framed);
  const seen = new Set<HTMLImageElement>();
  const ready: HTMLImageElement[] = [];
  for (const el of found) {
    const img = el as HTMLImageElement;
    if (img.complete && img.naturalWidth && !seen.has(img)) {
      seen.add(img);
      ready.push(img);
    }
  }
  if (!ready.length) return;
  processFramedBatch(ready, { settle: false, upgrade: false });
}

/** 显式为新挂载的卡片容器执行微光标记与缓存图取景（供虚拟网格与调用方直接调用）。 */
export function frameCardArt(root: Element): void {
  watchPendingImages(root);
  frameCachedImages(root);
}

/* 图比框还小时不再拉伸：原尺寸居中摆，空出来的一圈拿同一张图放大模糊补底。

   厂牌标识实测从 42 px 到 1378 px 都有。`/logo?variant=large` 已经先挑过这个厂牌
   最清晰的一份，剩下的是本来就没有大图的厂牌——把 112 px 的那张拉满 180 px 的格子
   只是把糊放大给人看，而摆在原尺寸上，它至少是清楚的。

   度量只能在 `load` 之后做：图没加载完时 `naturalWidth` 读到的是 0。换过回落图后
   `load` 会再来一次，这里读的 `currentSrc` 也就跟着是当前真正显示的那张。
   允许适度放大；明显过小的图片才按源尺寸补底。 */
export function fitNativeImage(img: HTMLImageElement): void {
  const reading = readFitNative(img);
  if (reading) applyFitNative(img, reading);
}

/** 已经加载完的图不会再发 `load`，容器换了尺寸就得自己重量一遍。 */
export function refitNativeImages(root?: ParentNode | null): void {
  const images = [...(root || document).querySelectorAll<HTMLImageElement>('[data-fit-native] img')];
  if (!images.length) return;
  // 先统一读尺寸，再统一写样式，消除整批刷新时的交替读写回流。
  const plan = images.map(img => ({
    img,
    fit: readFitNative(img),
    faceRect: img.dataset.facebox && img.parentElement ? img.parentElement.getBoundingClientRect() : null,
  }));
  for (const entry of plan) {
    if (entry.fit) applyFitNative(entry.img, entry.fit);
    if (entry.faceRect) applyAvatarFrame(entry.img, entry.faceRect);
  }
}

/** 封面格换版式：格里的番号封面原地换取景类名，已经到手的按新卡片比例重新取景，派生档
 *  不够清楚的换回原件。 */
export function relayoutCovers(root: ParentNode, layout: JavLayout): void {
  const images = relayoutJavImages(root, layout);
  if (!images.length) return;
  // 先批量读比例 -> 批量写取景 -> 再批量读升级尺寸 -> 批量写 src，最多触发一次排版。
  const ratios = images.map(img => ({ img, ratio: img.naturalWidth && img.naturalHeight ? coverRatio(img) : 0 }));
  for (const { img, ratio } of ratios) coverAnchor(img, ratio);
  const upgrades = images.map(readUpgradeCandidate).filter((item): item is CoverUpgradeReading => item !== null);
  for (const reading of upgrades) applyUpgradeCover(reading);
}

/** 两阶段批处理：先完成整批 DOM 几何读取，再统一执行所有样式/属性写入，避免每张图触发一次同步回流。 */
function processFramedBatch(images: HTMLImageElement[], options: { settle: boolean; upgrade: boolean }): void {
  interface BatchEntry {
    img: HTMLImageElement;
    isCover: boolean;
    isFace: boolean;
    fit: FitReading | null;
    coverRatioValue: number;
    faceRect: SizeReading | null;
    pic: HTMLElement | null;
    picRatio: number;
  }
  // 阶段 1（纯读）：不写任何样式/类名，集中采集全部容器尺寸与比例。
  const entries: BatchEntry[] = [];
  for (const img of images) {
    if (!img.isConnected) continue;
    const isCover = img.classList.contains('cover');
    const isFace = !isCover && Boolean(img.dataset.facebox);
    const fit = readFitNative(img);
    const coverRatioValue = isCover && img.naturalWidth && img.naturalHeight ? coverRatio(img) : 0;
    const faceRect = isFace && img.parentElement ? img.parentElement.getBoundingClientRect() : null;
    const pic = img.matches(ARTWORK_PIC_IMAGES) ? img.closest<HTMLElement>('.pic,[data-media-pic],[data-mix-item-pic]') : null;
    const needPicRatio = Boolean(pic && !isCover && img.naturalWidth && img.naturalHeight
      && !pic.hasAttribute('data-pic-portrait')
      && !img.closest('[data-follow-image],[data-wall-detail-wash]')
      && !(pic.hasAttribute('data-mix-item-pic') && img.closest('[data-media-kind="image"]')));
    const picRatio = needPicRatio ? (pic!.hasAttribute('data-mix-item-pic') ? 16 / 9 : coverRatio(img)) : 0;
    entries.push({ img, isCover, isFace, fit, coverRatioValue, faceRect, pic, picRatio });
  }
  // 阶段 2（纯写）：集中落盘微光收尾、原尺寸判定、封面取景、就绪底色与人脸放大。
  const coverTargets: HTMLImageElement[] = [];
  for (const entry of entries) {
    if (options.settle) settleImage(entry.img);
    if (entry.fit) applyFitNative(entry.img, entry.fit);
    if (entry.isCover) {
      coverAnchor(entry.img, entry.coverRatioValue);
      if (options.upgrade) coverTargets.push(entry.img);
    } else if (entry.isFace && entry.faceRect) {
      applyAvatarFrame(entry.img, entry.faceRect);
    }
    bakeWallDetailWash(entry.img);
    applyPicReadyState(entry.img, entry.pic, entry.picRatio);
  }
  if (!coverTargets.length) return;
  // 阶段 3（纯读 -> 纯写）：所有封面取景完成后集中量一次显示尺寸，再统一决定是否升级派生档。
  const upgrades = coverTargets.map(readUpgradeCandidate).filter((item): item is CoverUpgradeReading => item !== null);
  for (const reading of upgrades) applyUpgradeCover(reading);
}

const pendingLoads = new Set<HTMLImageElement>();
let loadFrame = 0;

/** 立即冲刷当前帧排队的图片 `load` 批处理队列（主要用于测试或切页前收口）。 */
export function flushCardArtFrame(): void {
  if (loadFrame) {
    cancelAnimationFrame(loadFrame);
    loadFrame = 0;
  }
  if (!pendingLoads.size) return;
  const batch = [...pendingLoads];
  pendingLoads.clear();
  processFramedBatch(batch, { settle: true, upgrade: true });
}

function scheduleLoadFrame(img: HTMLImageElement): void {
  pendingLoads.add(img);
  if (loadFrame) return;
  loadFrame = requestAnimationFrame(() => {
    loadFrame = 0;
    flushCardArtFrame();
  });
}

let installed = false;

/** 取景与微光的那组全站监听。壳启动时调一次；重复调用不会再挂第二份。 */
export function installCardArt(): void {
  if (installed) return;
  installed = true;
  /* 封面是模板字符串拼出来的，没法逐张挂监听；内联 `onload` 属性只能调全局函数，而
     模块里的取景函数在那里取不到——页面会每张图报一次 ReferenceError，封面全部按回落
     取景。`load` 不冒泡，但捕获阶段照样收得到。同帧到达的多张图并进单次 rAF 两阶段批处理。 */
  document.addEventListener('load', event => {
    const img = event.target;
    if (!(img instanceof HTMLImageElement)) return;
    scheduleLoadFrame(img);
  }, true);
  new MutationObserver(records => {
    for (const record of records) {
      if (record.target instanceof Element && record.target.closest(CARD_ART_SKIP_ANCESTORS)) continue;
      for (const node of record.addedNodes) {
        if (node.nodeType !== Node.ELEMENT_NODE) continue;
        const el = node as Element;
        const tag = el.tagName;
        if (tag === 'SVG' || tag === 'STYLE' || tag === 'SCRIPT' || tag === 'LINK') continue;
        if (tag !== 'IMG' && (el.childElementCount === 0 || el.getElementsByTagName('img').length === 0)) continue;
        frameCardArt(el);
      }
    }
  }).observe(document.body, { childList: true, subtree: true });
  // 挂在 document 上，比 body 上那条兜底链先收到：图被摘掉之前框还找得到。兜底链里还有
  // 下一张时微光留着，换上的那张到手才收。
  document.addEventListener('error', event => {
    const img = event.target;
    if (img instanceof HTMLImageElement && !img.dataset.fallbacks) {
      settleImage(img);
      const pic = img.closest<HTMLElement>('.pic,[data-media-pic],[data-mix-item-pic]');
      if (pic) { delete pic.dataset.artReady; delete pic.dataset.letterbox; }
    }
  }, true);
}
