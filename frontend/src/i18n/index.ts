/* 界面文案的翻译入口（ADR-0156）。
 *
 * 源文是仓库根下的 `resources/locales/zh-CN/<命名空间>.json`，英文在 `resources/locales/en/`，两份由同一个 PR 维护；其他语言经 Weblate 回流。
 * 界面语言在模块求值时从本地偏好同步算出（默认「自动」：浏览器语言优先，其次系统语言），整页只有这一份实例：
 * 导航词表这类模块在顶层就取译文，换语言靠整页重载，不做运行中切换。
 *
 * 首屏只通过 ES2022 top-level await 加载当前界面语言的一份核心语言包（`core-<lang>.ts`），不把未启用语言、
 * 引导教程（`onboarding`）与服务端错误词典（`server`，单语言约 300 KB）打进主入口 `peach-app.js`；低频路由与
 * 浮层在挂载前经 `ensureNamespaces()` 按需补齐，保证首次渲染零缺键闪烁。 */
import i18next from 'i18next';

import { SETTINGS_KEY } from '../settings-key';

export const INTERFACE_LANGUAGES = ['zh-CN', 'en'] as const;
export type InterfaceLanguage = typeof INTERFACE_LANGUAGES[number];
export const SOURCE_LANGUAGE: InterfaceLanguage = 'zh-CN';

export const CORE_NAMESPACES = ['navigation', 'shell', 'catalog', 'settings', 'manage', 'follow', 'cleanup'] as const;
export const LAZY_NAMESPACES = ['onboarding', 'server'] as const;
export const LOCALE_NAMESPACES = [...CORE_NAMESPACES, ...LAZY_NAMESPACES] as const;
export type CoreNamespace = typeof CORE_NAMESPACES[number];
export type LazyNamespace = typeof LAZY_NAMESPACES[number];
export type LocaleNamespace = typeof LOCALE_NAMESPACES[number];

type LocaleBundle = Record<string, unknown>;
type LocaleLoader = () => Promise<{ default: LocaleBundle }>;

const CORE_LOADERS: Record<InterfaceLanguage, () => Promise<{
  coreBundles: Record<CoreNamespace, LocaleBundle>;
  serverCore: LocaleBundle;
}>> = {
  'zh-CN': () => import('./core-zh-CN'),
  en: () => import('./core-en'),
};

/** 惰性命名空间的按语言加载表：经薄 TS 包装拆成具名 chunk，兼顾源码映射 Debug ID 与按需加载。 */
const LAZY_LOADERS: Record<InterfaceLanguage, Record<LazyNamespace, LocaleLoader>> = {
  'zh-CN': {
    onboarding: () => import('./lazy-zh-CN-onboarding'),
    server: () => import('./lazy-zh-CN-server'),
  },
  en: {
    onboarding: () => import('./lazy-en-onboarding'),
    server: () => import('./lazy-en-server'),
  },
};

/** 设置里能选的值：`auto` 按浏览器与系统语言自动选，其余是固定的界面语言。 */
export const INTERFACE_LANGUAGE_CHOICES = ['auto', ...INTERFACE_LANGUAGES] as const;
export type InterfaceLanguageChoice = typeof INTERFACE_LANGUAGE_CHOICES[number];
/** 语言名写成各自语言的自称，不随界面语言翻译：看不懂当前界面的人也要认得出自己那一项。 */
export const LANGUAGE_SELF_NAMES: Record<InterfaceLanguage, string> = { 'zh-CN': '简体中文', en: 'English' }; // i18n-exempt: 语言名用各自语言的自称
/** 都对不上时用英文：既读不懂中文、也没有自己语言译文的人，英文比中文更可能读得懂。 */
const UNMATCHED_LANGUAGE: InterfaceLanguage = 'en';

export const isInterfaceLanguage = (value: unknown): value is InterfaceLanguage =>
  INTERFACE_LANGUAGES.includes(value as InterfaceLanguage);
export const isInterfaceLanguageChoice = (value: unknown): value is InterfaceLanguageChoice =>
  INTERFACE_LANGUAGE_CHOICES.includes(value as InterfaceLanguageChoice);

/** 一个语言标签对应哪种界面语言：中文的各种写法（zh、zh-TW、zh-Hant…）都给简体中文。 */
export function matchInterfaceLanguage(tag: unknown): InterfaceLanguage | null {
  const primary = typeof tag === 'string' ? tag.trim().toLowerCase().split(/[-_]/)[0] : '';
  return primary === 'zh' ? 'zh-CN' : primary === 'en' ? 'en' : null;
}

/** 浏览器给出的语言，按用户的偏好顺序；最后是 Intl 的默认区域，它跟着浏览器界面或系统区域走。 */
export function browserLanguages(): string[] {
  const nav = globalThis.navigator;
  let intl = '';
  try { intl = Intl.DateTimeFormat().resolvedOptions().locale } catch { /* 没有 Intl 就不看它 */ }
  return [...(nav?.languages ?? []), nav?.language ?? '', intl].filter(Boolean);
}

/** 选「自动」时实际用哪种：先按浏览器语言的顺序找第一个有译文的，再看运行 Peach 的电脑的系统语言，都没有就用英文。 */
export function resolveInterfaceLanguage(choice: unknown, systemLanguage: unknown, browser: readonly string[] = browserLanguages()): InterfaceLanguage {
  if (isInterfaceLanguage(choice)) return choice;
  for (const tag of browser) {
    const match = matchInterfaceLanguage(tag);
    if (match) return match;
  }
  return matchInterfaceLanguage(systemLanguage) ?? UNMATCHED_LANGUAGE;
}

/** 本地偏好里存的选择与系统语言算出来的界面语言；没存或存坏时按「自动」算。 */
export function storedInterfaceLanguage(
  storage: Pick<Storage, 'getItem'> | undefined = globalThis.localStorage, browser: readonly string[] = browserLanguages(),
): InterfaceLanguage {
  let saved: { interfaceLanguage?: unknown; systemLanguage?: unknown } = {};
  try { saved = JSON.parse(storage?.getItem(SETTINGS_KEY) || '{}') ?? {} } catch { /* 坏掉的存量按自动算 */ }
  return resolveInterfaceLanguage(saved.interfaceLanguage, saved.systemLanguage, browser);
}

export const interfaceLanguage = storedInterfaceLanguage();

/** 已装入内存的语言资源表；单测环境下全量预装，生产环境下按需填入。 */
export const resources: Record<InterfaceLanguage, Partial<Record<LocaleNamespace, LocaleBundle>>> = {
  'zh-CN': {},
  en: {},
};

/** 已完整装入内存的 `lang:ns` 集合；`server` 的首屏微型子集不计为完整装载，以确保按需补全仍触发。 */
const loadedNamespaces = new Set<string>();

if (typeof import.meta.env !== 'undefined' && import.meta.env.VITEST) {
  // 单测环境全量预装两种语言的全部命名空间，并经动态导入保留 `vi.doMock('.../server.json')` 拦截。
  const testLoaders: Record<InterfaceLanguage, Record<LocaleNamespace, LocaleLoader>> = {
    'zh-CN': {
      navigation: () => import('../../../resources/locales/zh-CN/navigation.json'),
      shell: () => import('../../../resources/locales/zh-CN/shell.json'),
      catalog: () => import('../../../resources/locales/zh-CN/catalog.json'),
      settings: () => import('../../../resources/locales/zh-CN/settings.json'),
      manage: () => import('../../../resources/locales/zh-CN/manage.json'),
      follow: () => import('../../../resources/locales/zh-CN/follow.json'),
      cleanup: () => import('../../../resources/locales/zh-CN/cleanup.json'),
      onboarding: () => import('../../../resources/locales/zh-CN/onboarding.json'),
      server: () => import('../../../resources/locales/zh-CN/server.json'),
    },
    en: {
      navigation: () => import('../../../resources/locales/en/navigation.json'),
      shell: () => import('../../../resources/locales/en/shell.json'),
      catalog: () => import('../../../resources/locales/en/catalog.json'),
      settings: () => import('../../../resources/locales/en/settings.json'),
      manage: () => import('../../../resources/locales/en/manage.json'),
      follow: () => import('../../../resources/locales/en/follow.json'),
      cleanup: () => import('../../../resources/locales/en/cleanup.json'),
      onboarding: () => import('../../../resources/locales/en/onboarding.json'),
      server: () => import('../../../resources/locales/en/server.json'),
    },
  };
  await Promise.all(INTERFACE_LANGUAGES.flatMap((lang) =>
    LOCALE_NAMESPACES.map(async (ns) => {
      const mod = await testLoaders[lang][ns]();
      resources[lang][ns] = mod.default;
      loadedNamespaces.add(`${lang}:${ns}`);
    })));
} else {
  const { coreBundles, serverCore } = await CORE_LOADERS[interfaceLanguage]();
  Object.assign(resources[interfaceLanguage], coreBundles);
  resources[interfaceLanguage].server = serverCore;
  for (const ns of CORE_NAMESPACES) loadedNamespaces.add(`${interfaceLanguage}:${ns}`);
}

/** 按给定语言建一份同步就绪的实例；页面用模块级那一份，测试用它比对各语言。 */
export function createTranslator(language: InterfaceLanguage) {
  const instance = i18next.createInstance();
  void instance.init({
    lng: language, fallbackLng: SOURCE_LANGUAGE, supportedLngs: [...INTERFACE_LANGUAGES],
    resources, ns: [...LOCALE_NAMESPACES], defaultNS: 'navigation',
    // 中文的句间分隔是空串（英文是空格），空串要原样返回，不能当成缺键。
    initAsync: false, returnNull: false, returnEmptyString: true, interpolation: { escapeValue: false },
  });
  return instance;
}

const translator = createTranslator(interfaceLanguage);
if (typeof document !== 'undefined') document.documentElement.lang = interfaceLanguage;

const pendingBundles = new Map<string, Promise<void>>();
const localeListeners = new Set<() => void>();
let currentLocaleVersion = 0;

function notifyLocaleLoaded(): void {
  currentLocaleVersion += 1;
  for (const listener of [...localeListeners]) listener();
}

/** 订阅惰性命名空间装载完成事件，供需要响应补载文案的组件重渲染。 */
export function subscribeLocales(listener: () => void): () => void {
  localeListeners.add(listener);
  return () => { localeListeners.delete(listener) };
}

export function localeVersion(): number {
  return currentLocaleVersion;
}

export function hasLoadedNamespace(ns: LocaleNamespace, language: InterfaceLanguage = interfaceLanguage): boolean {
  return loadedNamespaces.has(`${language}:${ns}`) && translator.hasResourceBundle(language, ns);
}

function loadLazyNamespace(language: InterfaceLanguage, ns: LocaleNamespace): Promise<void> {
  if (hasLoadedNamespace(ns, language)) return Promise.resolve();
  const key = `${language}:${ns}`;
  const inflight = pendingBundles.get(key);
  if (inflight) return inflight;
  const loader = (ns === 'onboarding' || ns === 'server')
    ? LAZY_LOADERS[language][ns]
    : async () => ({ default: (await CORE_LOADERS[language]()).coreBundles[ns] });
  const promise = loader().then((mod) => {
    const bundle = mod.default;
    resources[language][ns] = bundle;
    translator.addResourceBundle(language, ns, bundle, true, true);
    loadedNamespaces.add(key);
    notifyLocaleLoaded();
  }).finally(() => {
    pendingBundles.delete(key);
  });
  pendingBundles.set(key, promise);
  return promise;
}

/** 确保指定命名空间在首次渲染前已装入当前语言实例；重复调用自动去重，零缺键闪烁。 */
export function ensureNamespaces(
  namespaces: readonly LocaleNamespace[],
  language: InterfaceLanguage = interfaceLanguage,
): Promise<void> {
  const missing = namespaces.filter((ns) => !hasLoadedNamespace(ns, language));
  if (!missing.length) return Promise.resolve();
  return Promise.all(missing.map((ns) => loadLazyNamespace(language, ns))).then(() => {});
}

// 英文界面在首屏稳定后空闲预热服务端错误词典，避免首屏阻塞同时确保偶发报错直接显示英文译文。
if (!(typeof import.meta.env !== 'undefined' && import.meta.env.VITEST) && interfaceLanguage !== SOURCE_LANGUAGE && typeof window !== 'undefined') {
  const warmServer = () => { void ensureNamespaces(['server']).catch(() => {}) };
  if (typeof globalThis.requestIdleCallback === 'function') {
    globalThis.requestIdleCallback(warmServer, { timeout: 4_000 });
  } else {
    window.setTimeout(warmServer, 1_500);
  }
}

/** 取当前界面语言的译文，键写成 `命名空间:路径`。 */
export const t = translator.t.bind(translator);
/** 这条键有没有译文（含回落到 zh-CN）。缺键时 `t()` 返回键名，判断有没有译文只能用它。 */
export const hasTranslation = (key: string): boolean => translator.exists(key);

/** 仓库文档在 GitHub 上的地址：`docs/` 原位是英文版，中文在 `docs/zh-CN/` 下同一路径。`path` 相对 `docs/`。 */
export const repositoryDocument = (path: string, language: InterfaceLanguage = interfaceLanguage): string =>
  `https://github.com/peach-mitao/peach/blob/master/docs/${language === 'zh-CN' ? 'zh-CN/' : ''}${path}`;

/** 外壳页面 `web/index.html` 里写死的源文：元素用 `data-i18n`（文字）和 `data-i18n-title`、`data-i18n-aria-label`、
 *  `data-i18n-placeholder`（属性）标出键，这里按界面语言换上。源语言不用换。 */
export function localizeDocument(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('[data-i18n]').forEach((node) => { node.textContent = t(node.dataset.i18n!); });
  for (const [attribute, data] of [['title', 'i18nTitle'], ['aria-label', 'i18nAriaLabel'], ['placeholder', 'i18nPlaceholder']] as const) {
    root.querySelectorAll<HTMLElement>(`[data-i18n-${attribute}]`).forEach((node) => node.setAttribute(attribute, t(node.dataset[data]!)));
  }
}
if (typeof document !== 'undefined' && interfaceLanguage !== SOURCE_LANGUAGE) localizeDocument(document);

/** 把几项连成一句里的列表：中文用顿号，英文用逗号。 */
export const joinList = (items: readonly string[]): string => items.join(t('shell:format.listSeparator'));
/** 句中引用一个名字：中文用直角引号，英文用弯引号。 */
export const quoted = (text: string): string => t('shell:format.quoted', { text });
