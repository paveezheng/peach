/* Video.js 10 HLS 媒体引擎懒加载入口：仅在播放 .m3u8 / mpegurl 流时按需加载。 */
import './videojs-core';
import '@peach/vendor-videojs/media/hlsjs-video.js';

export const videojsHlsReady = true;
