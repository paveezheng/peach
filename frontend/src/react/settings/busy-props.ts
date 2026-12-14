/* 等待期与占用态按钮的属性。单独成一个模块：首启页的独立页面包要用它，却不该连带 `use-action` 背后的请求封装。 */

/** 本次点击发起的请求还在路上：写 `aria-busy` 与 `aria-disabled`、保持可聚焦，不用原生 `disabled`。
 *  `aria-busy` 只用于请求在途，不要传后台任务的运行状态；后台任务占用入口时用 `occupiedProps` 或 `actionStateProps`。 */
export function busyProps(busy: boolean) {
  return busy ? { 'aria-busy': true, 'aria-disabled': true } as const : {};
}

/** 已有后台任务占用入口或前提未满足（需要悬停／聚焦提示原因）：只标 `aria-disabled`，不标 `aria-busy`。 */
export function occupiedProps(occupied: boolean) {
  return occupied ? { 'aria-disabled': true } as const : {};
}

/** 动作键的忙态与占用态：`busy` 只传本键的在途请求，`unavailable` 传后台任务占用或带原因的不可用条件。 */
export function actionStateProps(busy: boolean, unavailable = false) {
  return busy ? busyProps(true) : unavailable ? occupiedProps(true) : {};
}
