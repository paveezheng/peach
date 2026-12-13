/* Video.js 10 核心播放器与 UI 控件懒加载入口：打包成单一 chunk，不含 HLS/DASH 引擎。 */
import '@peach/vendor-videojs/video-player.js';
import '@peach/vendor-videojs/ui/container.js';
import '@peach/vendor-videojs/ui/play-button.js';
import '@peach/vendor-videojs/ui/mute-button.js';
import '@peach/vendor-videojs/ui/fullscreen-button.js';
import '@peach/vendor-videojs/ui/pip-button.js';
import '@peach/vendor-videojs/ui/time-slider.js';
import '@peach/vendor-videojs/ui/volume-slider.js';
import '@peach/vendor-videojs/ui/slider-track.js';
import '@peach/vendor-videojs/ui/slider-fill.js';
import '@peach/vendor-videojs/ui/slider-buffer.js';
import '@peach/vendor-videojs/ui/slider-thumb.js';
import '@peach/vendor-videojs/ui/slider-value.js';
import '@peach/vendor-videojs/locales/zh-CN.js';

export const videojsCoreReady = true;
