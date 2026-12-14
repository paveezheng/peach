/* 主界面构建：Application、路由、常驻组件、首屏页面与共享状态打进入口 peach-app.js。
 * 入口用固定文件名，由 index.html 引用；服务端以 ETag 校验内容并要求每次重新验证缓存。
 * 低频页面由路由的 `routeChunk` 动态导入，拆成带内容哈希的 `peach-app.<名字>-<哈希>.js`，服务端按长期不变缓存
 * （ADR-0118）。首屏用得到的模块留在入口，chunk 从入口导入它们，同一模块只有一份实例。
 * 模块别名直接指向唯一源码，浏览器仅在启用开发取证时请求独立的 agentation 模块。 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import babel from '@rolldown/plugin-babel';
import tailwindcss from '@tailwindcss/vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { browserArtifacts, browserSymbols } from './scripts/sentry-build.ts';

const source = (name: string) => fileURLToPath(new URL(`./src/${name}`, import.meta.url));
const rootManifest = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')) as {
  devDependencies: Record<string, string>;
};
const videojsVendor = fileURLToPath(new URL(`../web/vendor/videojs/${rootManifest.devDependencies['@videojs/cdn']}`, import.meta.url));

const compilerPreset = reactCompilerPreset();
// 路由桥接层（`src/react/router/pages/`）仅同步模块级可变历史状态并 return null，无 UI 渲染，跳过编译期记忆化。
compilerPreset.rolldown = {
  filter: {
    id: {
      exclude: [/\/node_modules\//, /\/src\/react\/router\/pages\//],
    },
  },
};

function serverCoreLocalePlugin() {
  return {
    name: 'peach-server-core-locale',
    load(id: string) {
      if (!id.endsWith('/server.json?server-core') && !id.endsWith('\\server.json?server-core')) return null;
      const filePath = id.slice(0, id.indexOf('?'));
      const raw = JSON.parse(readFileSync(filePath, 'utf8')) as {
        labels?: { catalogEdition?: Record<string, string>; regions?: Record<string, string> };
      };
      const subset = {
        labels: {
          catalogEdition: raw.labels?.catalogEdition ?? {},
          regions: raw.labels?.regions ?? {},
        },
      };
      return `export default ${JSON.stringify(subset)};`;
    },
  };
}

export default defineConfig({
  plugins: [serverCoreLocalePlugin(), react(), babel({ presets: [compilerPreset] }), tailwindcss(), ...browserSymbols('peach-app')],
  resolve: { alias: {
    'next/link': source('react/components/board-navigation-link.tsx'),
    '@peach/legacy/core': source('core/index.ts'), '@peach/legacy/ui': source('ui-kit/index.ts'),
    '@peach/legacy/jav-title': source('core/jav-title.ts'), '@peach/legacy/tags': source('core/tags.ts'),
    '@peach/legacy/ui-sounds': source('ui-kit/sounds.ts'), '@peach/legacy/middle-truncate': source('ui-kit/middle-truncate.ts'),
    '@peach/card-art': source('card-art/index.ts'), '@peach/appearance': source('appearance/index.ts'),
    '@peach/query': source('query/index.ts'), '@peach/history': source('history/index.ts'), '@peach/shell': source('shell/index.ts'),
    '@peach/vendor-videojs': videojsVendor,
    '@/registry': source('react/evilcharts/registry'), '@/lib/utils': source('react/charts/cn.ts'), '@': source('react/boardui'),
  } },
  // 库模式不替换 `process.env.NODE_ENV`。`QueryClient`（`@tanstack/query-core`）随这份产物发出，它的开发期
  // 告警按这个值判断，不替换的话浏览器里读到一个不存在的 `process`，整个模块加载失败。
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    outDir: browserArtifacts,
    // 私有目录保留 JavaScript 与 source maps；发布插件只把 JS 与 CSS 复制到 `web/dist/`。
    emptyOutDir: true,
    target: 'es2022',
    cssTarget: ['chrome111','edge111','firefox128','safari16.4','ios16.4'],
    // Vite 8 的内核是 rolldown，压缩走 oxc；写 'esbuild' 会落到已废弃的转译插件上。
    minify: 'oxc',
    sourcemap: 'hidden',
    // 样式仍是一份 peach-app.css：层叠顺序与旧样式表的先后由 index.html 决定，不随页面装载变化。
    cssCodeSplit: false,
    lib: {
      entry: 'src/react/bootstrap.tsx',
      formats: ['es'],
      fileName: () => 'peach-app.js',
    },
    rollupOptions: {
      external: ['/dev/agentation.js'],
      // 库模式默认 `strict`：入口不许多出导出，入口与 chunk 共用的模块只能另拆成几十份公共 chunk，
      // 首屏变成一串瀑布请求。放开扩展后共用模块留在入口，chunk 从入口导入。
      preserveEntrySignatures: 'allow-extension',
      output: {
        // chunk 与入口同前缀、平铺在 `web/dist/`：服务端只认这一种形态，名字里没有路径分隔符。
        chunkFileNames: 'peach-app.[name]-[hash].js',
        // 排除入口文件本身，保留 `peach-app.js.map` 与 Debug ID，同时把全部首屏共享模块合并为单一不可变 `main` chunk（零启动瀑布）。
        codeSplitting: {
          groups: [{
            name: 'main',
            tags: ['$initial'],
            test: (id: string) => !id.endsWith('/react/bootstrap.tsx') && !id.endsWith('\\react\\bootstrap.tsx'),
          }],
        },
        // Vite 8 的 ES 库模式默认关掉空白压缩并保留注解注释，导致产物含数万行空行；显式开启全量压缩。
        minify: true,
        comments: false,
        // 入口给 chunk 的导出用源码里的名字：压缩成单字母的话，入口里任何改动都会让导出名整体错位，
        // 每个 chunk 的内容与哈希跟着变，一次小改动换掉 `web/dist/` 里全部 chunk。
        minifyInternalExports: false,
        assetFileNames: 'peach-app.[ext]',
      },
    },
  },
});
