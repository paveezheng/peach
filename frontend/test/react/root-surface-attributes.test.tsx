/* 根元素与 body 上的显式表面状态属性测试：验证原先依赖 `html:has(…)` / `:root:has(…)` / `body:has(…)`
 * 的工作区、弹层与反馈入口都在组件生命周期内准确同步属性并在卸载后清理。 */
import { act, useState } from 'react';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { appSettingsStore } from '../../src/appearance/settings';
import { boardPageSkeleton } from '../../src/board-skeleton';
import { paintManagementPlaceholder } from '../../src/management-placeholder';
import { ModalFrame } from '../../src/react/components/modal-frame';
import { mountFeedback } from '../../src/react/feedback/feedback';
import { readAssistantProfile } from '../../src/react/search/assistant-profile';
import { AssistantSettings } from '../../src/react/search/assistant-settings';
import { AssistantWorkspace } from '../../src/react/search/assistant-workspace';
import { click, mountRoot, settle } from './render';

const resetRootAttributes = () => {
  for (const attr of ['data-ai-search-workspace-open', 'data-feedback-launcher-bottom', 'data-feedback-stage-bottom', 'data-copy-bar-open']) {
    document.documentElement.removeAttribute(attr);
  }
  for (const attr of ['data-dialog-modal-open', 'data-ai-agent-settings-open', 'data-feedback-capturing-tab-open']) {
    document.body.removeAttribute(attr);
  }
};

afterEach(() => {
  resetRootAttributes();
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('根元素与 body 表面状态属性', () => {
  it('AI 搜索工作区与骨架随 #stats 显示和卸载同步 html[data-ai-search-workspace-open]', async () => {
    const stats = document.createElement('section');
    stats.id = 'stats';
    document.body.append(stats);

    paintManagementPlaceholder(stats, boardPageSkeleton('/ai'));
    expect(document.documentElement.hasAttribute('data-ai-search-workspace-open')).toBe(true);

    paintManagementPlaceholder(stats, boardPageSkeleton('/stats'));
    expect(document.documentElement.hasAttribute('data-ai-search-workspace-open')).toBe(false);

    const mount = document.createElement('div');
    stats.replaceChildren(mount);
    const root = createRoot(mount);
    await act(async () => {
      root.render(
        <AssistantWorkspace focusKey="0" resultKey="" active={false} edgeAligned={false} compose={null} history={() => null}>
          <p>正文</p>
        </AssistantWorkspace>,
      );
    });
    expect(document.documentElement.hasAttribute('data-ai-search-workspace-open')).toBe(true);

    stats.hidden = true;
    await settle();
    expect(document.documentElement.hasAttribute('data-ai-search-workspace-open')).toBe(false);

    stats.hidden = false;
    await settle();
    expect(document.documentElement.hasAttribute('data-ai-search-workspace-open')).toBe(true);

    await act(async () => { root.unmount(); });
    expect(document.documentElement.hasAttribute('data-ai-search-workspace-open')).toBe(false);
  });

  it('馆藏助手设置抽屉开关同步 body[data-ai-agent-settings-open]', async () => {
    const view = await mountRoot(
      <AssistantSettings profile={readAssistantProfile(null)} update={() => {}} disabled={false} canConfigure={false} />,
    );
    expect(document.body.hasAttribute('data-ai-agent-settings-open')).toBe(false);

    await click(view.host.querySelector('button[aria-haspopup="dialog"]'));
    expect(document.querySelector('[data-ai-agent-settings]')).not.toBeNull();
    expect(document.body.hasAttribute('data-ai-agent-settings-open')).toBe(true);

    await click(document.querySelector('[data-ai-agent-settings] header button'));
    await settle();
    expect(document.body.hasAttribute('data-ai-agent-settings-open')).toBe(false);
    await view.unmount();
  });

  it('标签页截屏状态经 flushSync 立即同步到 body[data-feedback-capturing-tab-open]', async () => {
    let setCapturing!: (next: boolean) => void;
    function Harness() {
      const [capturing, setState] = useState(false);
      setCapturing = setState;
      return (
        <ModalFrame isOpen onOpenChange={() => {}} width="form" label="反馈"
          surfaceData={{ 'data-feedback-capturing-tab': capturing ? '' : undefined }}>
          <p>内容</p>
        </ModalFrame>
      );
    }

    const view = await mountRoot(<Harness />);
    expect(document.body.hasAttribute('data-feedback-capturing-tab-open')).toBe(false);

    act(() => { flushSync(() => setCapturing(true)); });
    expect(document.body.hasAttribute('data-feedback-capturing-tab-open')).toBe(true);

    act(() => { flushSync(() => setCapturing(false)); });
    expect(document.body.hasAttribute('data-feedback-capturing-tab-open')).toBe(false);

    await view.unmount();
    expect(document.body.hasAttribute('data-feedback-capturing-tab-open')).toBe(false);
  });

  it('反馈入口随显示开关和舞台顶层同步 html 根属性', async () => {
    const store = appSettingsStore();
    const previous = store.value.showFeedbackButton;
    store.value.showFeedbackButton = true;
    store.save();
    let unmount: (() => void) | undefined;
    try {
      await act(async () => { unmount = mountFeedback(); });
      await settle();
      expect(document.documentElement.hasAttribute('data-feedback-launcher-bottom')).toBe(true);
      expect(document.documentElement.hasAttribute('data-feedback-stage-bottom')).toBe(false);

      const stage = document.createElement('dialog');
      stage.dataset.stage = '';
      stage.setAttribute('role', 'dialog');
      stage.setAttribute('aria-modal', 'true');
      stage.getClientRects = () => ({ length: 1 }) as unknown as DOMRectList;
      await act(async () => {
        document.body.append(stage);
        await new Promise(resolve => window.requestAnimationFrame(resolve));
      });
      await settle();
      expect(document.documentElement.hasAttribute('data-feedback-launcher-bottom')).toBe(true);
      expect(document.documentElement.hasAttribute('data-feedback-stage-bottom')).toBe(true);

      await act(async () => {
        stage.remove();
        await new Promise(resolve => window.requestAnimationFrame(resolve));
      });
      await settle();
      expect(document.documentElement.hasAttribute('data-feedback-launcher-bottom')).toBe(true);
      expect(document.documentElement.hasAttribute('data-feedback-stage-bottom')).toBe(false);

      await act(async () => {
        store.value.showFeedbackButton = false;
        store.save();
      });
      await settle();
      expect(document.documentElement.hasAttribute('data-feedback-launcher-bottom')).toBe(false);
      expect(document.documentElement.hasAttribute('data-feedback-stage-bottom')).toBe(false);
    } finally {
      await act(async () => { unmount?.(); });
      store.value.showFeedbackButton = previous;
      store.save();
    }
  });
});
