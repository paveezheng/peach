import { copyFileSync, mkdirSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { sentryVitePlugin } from '@sentry/vite-plugin';
import type { PluginOption } from 'vite';

export const browserArtifacts = fileURLToPath(new URL('../../build/sentry/browser', import.meta.url));
const publicDist = fileURLToPath(new URL('../../web/dist', import.meta.url));
const debugIdPattern = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const VLQ_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const DYNAMIC_BACKTICK_IMPORT = /\bimport\(`((?:\.\/peach-app\.[A-Za-z0-9_-]+\.js|\/dev\/agentation\.js))`\)/g;
const LEADING_STATIC_IMPORT = /^(?:import\b[^;\n]*?from\s*["'][^"']+["']|import\s*["'][^"']+["']|export\s*\*\s*from\s*["'][^"']+["']);?/;

function decodeVlq(segment: string): number[] {
  const values: number[] = [];
  let index = 0;
  while (index < segment.length) {
    let result = 0;
    let shift = 0;
    let digit = 0;
    do {
      digit = VLQ_CHARS.indexOf(segment[index++]!);
      result |= (digit & 31) << shift;
      shift += 5;
    } while (digit & 32);
    values.push(result & 1 ? -(result >> 1) : result >> 1);
  }
  return values;
}

function encodeVlq(values: number[]): string {
  let out = '';
  for (const raw of values) {
    let vlq = raw < 0 ? ((-raw) << 1) + 1 : raw << 1;
    do {
      let digit = vlq & 31;
      vlq >>>= 5;
      if (vlq > 0) digit |= 32;
      out += VLQ_CHARS[digit]!;
    } while (vlq > 0);
  }
  return out;
}

/** 将首行压缩在一起的静态 import 拆回独立行，同步平移 source map 首行列号以保持精确定位。 */
function shiftFirstLineMappings(mappings: string, cutCol: number, addedLines: number): string {
  if (!mappings || !addedLines) return mappings;
  const semi = mappings.indexOf(';');
  const firstLine = semi === -1 ? mappings : mappings.slice(0, semi);
  const rest = semi === -1 ? '' : mappings.slice(semi);
  if (!firstLine) return ';'.repeat(addedLines) + mappings;
  const kept: string[] = [];
  const shifted: string[] = [];
  let col = 0;
  let passed = false;
  for (const segment of firstLine.split(',')) {
    if (!segment) continue;
    const values = decodeVlq(segment);
    col += values[0]!;
    if (!passed && col < cutCol) {
      kept.push(segment);
    } else if (!passed) {
      passed = true;
      values[0] = col - cutCol;
      shifted.push(encodeVlq(values));
    } else {
      shifted.push(segment);
    }
  }
  return `${kept.join(',')}${';'.repeat(addedLines)}${shifted.join(',')}${rest}`;
}

/** 保持全量空白压缩的同时，让动态 chunk import 保留双引号、静态 import 独占行，满足构建契约与源码映射。 */
function normalizeMinifiedImports(code: string, map: { mappings?: string } | null): { code: string; shifted: boolean } {
  let next = code.replace(DYNAMIC_BACKTICK_IMPORT, 'import("$1")');
  const lineEnd = next.indexOf('\n');
  const firstLine = lineEnd === -1 ? next : next.slice(0, lineEnd);
  const firstImport = firstLine.indexOf('import');
  if (firstImport === -1) return { code: next, shifted: false };
  // 跳过 Sentry 在块首注入的 IIFE，仅匹配其后紧跟的顶层静态 import/export* 语句。
  let cursor = firstImport;
  if (firstImport > 0 && !/^(?:\(function\(\)\{.*?\}\)\(\);)?$/.test(firstLine.slice(0, firstImport))) {
    return { code: next, shifted: false };
  }
  const statements: string[] = [];
  while (cursor < firstLine.length) {
    const match = LEADING_STATIC_IMPORT.exec(firstLine.slice(cursor));
    if (!match) break;
    statements.push(match[0]);
    cursor += match[0].length;
  }
  if (!statements.length) return { code: next, shifted: false };
  const prefix = firstLine.slice(0, firstImport);
  const tail = firstLine.slice(cursor);
  const lines = [...(prefix ? [prefix] : []), ...statements, tail];
  const addedLines = lines.length - 1;
  next = lines.join('\n') + (lineEnd === -1 ? '' : next.slice(lineEnd));
  if (map && typeof map.mappings === 'string') {
    map.mappings = shiftFirstLineMappings(map.mappings, cursor, addedLines);
  }
  return { code: next, shifted: true };
}

/** 入口固定名之外的 chunk：`<产物名>.<名字>-<哈希>.js`，与服务端放行的形态一致（ADR-0118）。 */
const chunkPattern = (bundleName: string) => new RegExp(`^${bundleName}\\.[A-Za-z0-9_-]+\\.js$`);

/** 一份 JavaScript 与它的 map 共用官方注入的 Debug ID。 */
function assertDebugId(directory: string, name: string): void {
  const javascript = readFileSync(resolve(directory, name), 'utf8');
  const map = JSON.parse(readFileSync(resolve(directory, `${name}.map`), 'utf8'));
  const debugId = javascript.match(/\/\/# debugId=([a-f0-9-]+)\s*$/i)?.[1];
  if (!debugId || !debugIdPattern.test(debugId) || map.debug_id !== debugId || !map.sourcesContent?.length) {
    throw new Error(`${name} 的 JavaScript、source map 和 Debug ID 必须匹配`);
  }
}

/** 正式 JavaScript 与 map 共用官方注入的 Debug ID；公开目录只接收 JS 和 CSS。
 *  上一次构建留下的 chunk 先删掉：名字带哈希，不删就会一直留在 `web/dist/` 里被 Git 跟踪。 */
export function browserSymbols(bundleName: 'peach-app' | 'peach-pages', destination = process.env.PEACH_FRONTEND_OUT_DIR || publicDist): PluginOption[] {
  return [
    sentryVitePlugin({
      authToken: '', org: '', project: '', silent: true,
      telemetry: false,
      release: { name: '', inject: false, create: false, finalize: false, setCommits: false, deploy: false },
      sourcemaps: { disable: 'disable-upload' },
    }),
    {
      name: 'peach-normalize-minified-imports',
      enforce: 'post',
      generateBundle(_options, bundle) {
        for (const output of Object.values(bundle)) {
          if (output.type !== 'chunk') continue;
          const mapAsset = bundle[`${output.fileName}.map`];
          const parsedMap = mapAsset && mapAsset.type === 'asset' && typeof mapAsset.source === 'string'
            ? JSON.parse(mapAsset.source) as { mappings?: string } : null;
          const result = normalizeMinifiedImports(output.code, parsedMap);
          if (result.code !== output.code) output.code = result.code;
          if (result.shifted && parsedMap && mapAsset && mapAsset.type === 'asset') {
            mapAsset.source = JSON.stringify(parsedMap);
          }
        }
      },
    },
    {
      name: 'peach-publish-browser-assets',
      enforce: 'post',
      writeBundle: {
        sequential: true,
        handler(options, bundle) {
          const directory = resolve(options.dir || browserArtifacts);
          const entry = `${bundleName}.js`;
          const chunks = Object.values(bundle)
            .filter(output => output.type === 'chunk' && output.fileName !== entry)
            .map(output => output.fileName);
          const pattern = chunkPattern(bundleName);
          const strays = chunks.filter(name => !pattern.test(name));
          if (strays.length) throw new Error(`chunk 名字不合服务端放行的形态：${strays.join('、')}`);
          assertDebugId(directory, entry);
          for (const name of chunks) {
            const output = bundle[name];
            // Rolldown 对不含源码映射的纯运行时辅块（`rolldown-runtime`）或纯重导出门面块不产出 `.map`；其余真实代码块一律强制校验 Debug ID。
            const hasMap = Boolean(bundle[`${name}.map`]);
            const isSyntheticChunk = !hasMap && output?.type === 'chunk'
              && (/^[^.]+\.rolldown-runtime-[A-Za-z0-9_-]+\.js$/.test(name)
                || /^[\s\S]*?(?:import|export)\s*(?:\{[^}]*\}\s*from\s*)?["']\.\/[^"']+["'];?\s*$/.test(output.code));
            if (!isSyntheticChunk) assertDebugId(directory, name);
          }
          const target = resolve(destination);
          if (target === directory) throw new Error('公开产物目录必须与私有 source map 目录分开');
          mkdirSync(target, { recursive: true });
          for (const name of readdirSync(target)) if (pattern.test(name)) rmSync(resolve(target, name));
          for (const name of [...chunks, entry, `${bundleName}.css`]) {
            copyFileSync(resolve(directory, name), resolve(target, name));
          }
        },
      },
    },
  ];
}
