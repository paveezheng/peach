/* Video.js 按需懒加载：直播 MP4 不加载 HLS/DASH，仅播 .m3u8/.mpd 时才按需加载对应引擎。 */
import { afterEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  ensureHlsVideo: vi.fn<() => Promise<void>>(),
  ensureDashVideo: vi.fn<() => Promise<void>>(),
}));

vi.mock('../src/player/videojs-engines', () => ({
  ensureHlsVideo: mocks.ensureHlsVideo,
  ensureDashVideo: mocks.ensureDashVideo,
}));

import { VIDEOJS } from '../src/player/videojs';
import { createV10Player } from '../src/player/v10-player';

class MockEngineMedia extends HTMLElement {
  source: unknown = null;
  engine = null;
  adapter = { destroy: vi.fn() };
}

afterEach(() => {
  document.body.replaceChildren();
  mocks.ensureHlsVideo.mockReset();
  mocks.ensureDashVideo.mockReset();
  vi.restoreAllMocks();
});

describe('Video.js 按需加载与直播路径', () => {
  it('保留与 vendor 目录一致的基准路径常量', () => {
    expect(VIDEOJS).toMatch(/^\/vendor\/videojs\/\d+\.\d+\.\d+\/$/);
  });

  it('未注册自定义媒体引擎时，播放 MP4 直接使用原生 video，不触发 HLS 或 DASH 懒加载', async () => {
    const video = document.createElement('video');
    document.body.append(video);
    const player = createV10Player(video, { controls: false });
    try {
      expect(player.el().querySelector('hlsjs-video')).toBeNull();
      expect(player.el().querySelector('media-container > video.vjs-tech')).toBe(video);
      player.src({ src: '/stream?id=7', type: 'video/mp4' });
      expect(mocks.ensureHlsVideo).not.toHaveBeenCalled();
      expect(mocks.ensureDashVideo).not.toHaveBeenCalled();
      expect(video.src).toContain('/stream?id=7');
    } finally {
      player.dispose();
    }
  });

  it('播放 HLS（.m3u8）时才按需加载 HLS 引擎并在加载完成后挂载片源，play 会等待挂载完成', async () => {
    let finishHls!: () => void;
    mocks.ensureHlsVideo.mockImplementation(() => new Promise<void>((resolve) => {
      finishHls = () => {
        if (!customElements.get('hlsjs-video')) customElements.define('hlsjs-video', class extends MockEngineMedia {});
        resolve();
      };
    }));
    const video = document.createElement('video');
    document.body.append(video);
    const play = vi.spyOn(video, 'play').mockResolvedValue(undefined);
    const player = createV10Player(video, { controls: false });
    try {
      player.src({ src: '/stream/hls/7/index.m3u8', type: 'application/vnd.apple.mpegurl' });
      expect(mocks.ensureHlsVideo).toHaveBeenCalledTimes(1);
      expect(mocks.ensureDashVideo).not.toHaveBeenCalled();
      const playing = player.play();
      expect(play).not.toHaveBeenCalled();
      finishHls();
      await playing;
      expect(play).toHaveBeenCalledTimes(1);
      const hls = player.el().querySelector('hlsjs-video') as MockEngineMedia | null;
      expect(hls).not.toBeNull();
      expect(hls?.source).toEqual({
        src: new URL('/stream/hls/7/index.m3u8', location.href).href,
        type: 'application/vnd.apple.mpegurl',
      });
    } finally {
      player.dispose();
    }
  });

  it('播放 DASH（.mpd）时仅加载 DASH 引擎；加载中途切回 MP4 不会再挂载旧 DASH', async () => {
    let finishDash!: () => void;
    mocks.ensureDashVideo.mockImplementation(() => new Promise<void>((resolve) => {
      finishDash = () => {
        if (!customElements.get('dash-video')) customElements.define('dash-video', class extends MockEngineMedia {});
        resolve();
      };
    }));
    const video = document.createElement('video');
    document.body.append(video);
    const player = createV10Player(video, { controls: false });
    try {
      player.src({ src: '/follow-stream?id=9', type: 'application/dash+xml' });
      expect(mocks.ensureDashVideo).toHaveBeenCalledTimes(1);
      player.src({ src: '/stream?id=10', type: 'video/mp4' });
      finishDash();
      await Promise.resolve();
      expect(player.el().querySelector('dash-video')).toBeNull();
    } finally {
      player.dispose();
    }
  });
});
