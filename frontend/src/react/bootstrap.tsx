import './styles.css';
import './components/confirm-modal';
import { installErrorReporting } from '../error-reporting';
import { mountApplication } from './application';
import { ensureNamespaces, t } from '../i18n';
installErrorReporting();
const host = document.getElementById('appRoot');
if (!host) throw new Error(t('shell:errorReport.hostMissing'));
mountApplication(host);
// 反馈浮层含截图与图片编辑依赖（snapdom / PhotoLightbox），延后动态装载，不阻塞首屏入口。
const scheduleFeedback = () => {
  void Promise.all([import('./feedback/feedback'), ensureNamespaces(['server'])])
    .then(([{ mountFeedback }]) => mountFeedback())
    .catch(() => {});
};
if (typeof globalThis.requestIdleCallback === 'function') {
  globalThis.requestIdleCallback(scheduleFeedback, { timeout: 2_500 });
} else {
  setTimeout(scheduleFeedback, 0);
}
export { peachHistory } from '../history';
export { popCount } from '../ui-kit';
export { showToast } from './application-residents';
export { applyTheme } from '../appearance';
