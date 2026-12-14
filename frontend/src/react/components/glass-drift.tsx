/* 玻璃面的兄弟合成三层：`[data-glass-backdrop]`（纯 CSS 降采样模糊）、`[data-glass-refract]`（边缘折射与填充）、
 * `[data-glass-drift]`（GPU `transform` 反光漂移）。宿主不设 Backdrop Root，保证采样与亮度一致且无 Blink 重分层。 */
export function GlassDrift() {
  return (
    <>
      <span data-glass-backdrop="" aria-hidden="true" />
      <span data-glass-refract="" aria-hidden="true" />
      <span data-glass-drift="" aria-hidden="true"><span data-drift="b"><span /></span><span data-drift="a"><span /></span></span>
    </>
  );
}
