/* 中文界面首屏核心命名空间（随当前界面语言单包按需加载，不与英文包同打进主入口）。 */
import catalog from '../../../resources/locales/zh-CN/catalog.json' with { type: 'json' };
import cleanup from '../../../resources/locales/zh-CN/cleanup.json' with { type: 'json' };
import follow from '../../../resources/locales/zh-CN/follow.json' with { type: 'json' };
import manage from '../../../resources/locales/zh-CN/manage.json' with { type: 'json' };
import navigation from '../../../resources/locales/zh-CN/navigation.json' with { type: 'json' };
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
