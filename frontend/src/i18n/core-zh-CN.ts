/* 中文界面首屏核心命名空间（随当前界面语言单包按需加载，不与英文包同打进主入口）。 */
import catalog from '../../../resources/locales/zh-CN/catalog.json' with { type: 'json' };
import cleanup from '../../../resources/locales/zh-CN/cleanup.json' with { type: 'json' };
import follow from '../../../resources/locales/zh-CN/follow.json' with { type: 'json' };
import manage from '../../../resources/locales/zh-CN/manage.json' with { type: 'json' };
import navigation from '../../../resources/locales/zh-CN/navigation.json' with { type: 'json' };
import serverCoreRaw from '../../../resources/locales/zh-CN/server.json?server-core' with { type: 'json' };
import settings from '../../../resources/locales/zh-CN/settings.json' with { type: 'json' };
import shell from '../../../resources/locales/zh-CN/shell.json' with { type: 'json' };

export const coreBundles = {
  navigation,
  shell,
  catalog,
  settings,
  manage,
  follow,
  cleanup,
} as const;

/** 首屏卡片与筛选必需的极小服务端标签子集（约 200 B），其余 `server` 词典保持惰性加载。 */
export const serverCore = {
  labels: {
    catalogEdition: serverCoreRaw.labels.catalogEdition,
    regions: serverCoreRaw.labels.regions,
  },
} as const;
