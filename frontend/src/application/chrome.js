/* chrome 域控制器：本域状态与动作，启动由 Application 的生命周期统一安装。 */
import { applicationEffects } from './effects';
import { closeAnchoredMenu, wireAnchoredMenu } from '../ui-kit';
import { narrowShell, openDrawer, openSettings } from './layout.js';
import { openConfigurationSection } from './playlists.js';
import { preferencesState } from './preferences.js';
import { applyTheme } from './../appearance/theme';
import { paintGlowButton } from './../appearance/glow';
import { sidebarFootSkeletonHtml } from './../sidebar-skeleton';
import { loadGlowPicker } from '../react/application-residents';
import { t } from '../i18n';
export const chromeState = {  };



export function installChrome25() {
(()=>{
const effects=applicationEffects;
const nativeNodes=['#brandHome','#filterBtn','#settingsBtn'].map(selector=>{
  const node=document.querySelector(selector);
  return {node,parent:node.parentNode,next:node.nextSibling};
});
const drawer=document.querySelector('#drawer'),drawerInert=drawer.inert;
const previousPlace=preferencesState.placeSidebarHead,previousOptics=preferencesState.syncGlassOptics;
const nativeBrand=nativeNodes[0].node;
const brandAttributes=['aria-label','aria-haspopup','aria-controls','aria-expanded'].map(name=>[name,nativeBrand.getAttribute(name)]);
effects.own(()=>{
  for(const {node,parent,next} of [...nativeNodes].reverse()){
    const target=parent.isConnected?parent:document.querySelector('.top');
    target.insertBefore(node,next?.parentNode===target?next:null);
  }
  for(const [name,value] of brandAttributes){if(value===null)nativeBrand.removeAttribute(name);else nativeBrand.setAttribute(name,value)}
  drawer.inert=drawerInert;
  if(preferencesState.placeSidebarHead===placeBrand)preferencesState.placeSidebarHead=previousPlace;
});
/* Board 外壳：媒体库选择、侧栏底部、玻璃折射。 */
document.documentElement.classList.toggle('board-high-contrast',localStorage.getItem('peach.high-contrast')==='true');
const boardBrand=document.querySelector('#brandHome');
boardBrand.setAttribute('aria-label',t('shell:libraryPicker.choose'));
const libraryPicker=document.createElement('div');libraryPicker.className='board-library-menu';libraryPicker.id='boardLibraryMenu';libraryPicker.hidden=true;libraryPicker.setAttribute('popover','manual');libraryPicker.setAttribute('role','dialog');libraryPicker.setAttribute('aria-label',t('shell:shared.library'));
document.body.append(libraryPicker);
effects.own(()=>libraryPicker.remove());
boardBrand.setAttribute('aria-haspopup','dialog');boardBrand.setAttribute('aria-controls',libraryPicker.id);
if(!boardBrand.querySelector('.board-library-chevron')){
  boardBrand.insertAdjacentHTML('beforeend','<svg class="board-library-chevron" viewBox="0 0 16 16" aria-hidden="true"><path d="m5 6 3-3 3 3M5 10l3 3 3-3"/></svg>');
  const brandChevron=boardBrand.lastElementChild;effects.own(()=>brandChevron.remove());
}
effects.handler(boardBrand, 'onclick', event=>{event.preventDefault()});
const libraryFloating=wireAnchoredMenu(document.querySelector('#drawer'),boardBrand,libraryPicker,{side:true});
effects.own(libraryFloating.dispose);
/* 弹层里的内容（媒体库那一列、玻璃滑块、「管理媒体库」）与品牌键上的名字、记号归侧栏组件
   （`react/sidebar/sidebar-chrome.tsx`）；这里只留外壳、锚定与 Esc。 */
effects.listen(libraryPicker, 'keydown', event=>{if(event.key==='Escape'){event.stopPropagation();libraryFloating.setOpen(false);boardBrand.focus()}});
const boardToggle=document.querySelector('#filterBtn'),toggleHome=document.createComment('sidebar toggle');
(document.querySelector('.top')||boardToggle.closest('header')).prepend(toggleHome);
effects.own(()=>toggleHome.remove());
/* 底栏：明暗两档、配色钮与设置钮。组件（`react/sidebar/sidebar-chrome.tsx`）接管前先同步写一份同结构的
   骨架，抽屉第一次露出就是完整的底栏；组件画上后撤掉骨架、把设置钮挪进它自己的那一组，尺寸不变。 */
const boardFoot=document.createElement('div');boardFoot.className='board-sidebar-foot';boardFoot.dataset.sidebarFoot='';
effects.own(()=>boardFoot.remove());
boardFoot.innerHTML=sidebarFootSkeletonHtml(document.documentElement.classList.contains('dark'));
const skeletonGlow=boardFoot.querySelector('[data-glow-toggle]');
if(skeletonGlow)paintGlowButton(skeletonGlow,preferencesState.appSettings.homeGlow);
boardFoot.querySelector('[data-sidebar-foot-actions]').append(document.querySelector('#settingsBtn'));
document.querySelector('#drawer').append(boardFoot);
applyTheme();
/* 侧栏的光晕配色卡照 boardui.com 右下角那枚「Accent color」。卡的外壳在这里建，锚在底栏的配色钮上
   （侧栏组件接管后由它接上 `wireAnchoredMenu`），材质与媒体库选择弹层同一条规则；卡里的内容归常驻组件
   `glow-picker`（`frontend/src/react/glow-picker/`），由路由树画进来。 */
const glowPicker=document.createElement('div');
glowPicker.className='popmenu board-glow-menu';glowPicker.id='boardGlowMenu';glowPicker.hidden=true;
glowPicker.setAttribute('popover','manual');glowPicker.setAttribute('role','dialog');
glowPicker.setAttribute('aria-label',t('shell:glowPicker.title'));
document.body.append(glowPicker);
effects.own(()=>glowPicker.remove());
void loadGlowPicker({root:glowPicker,store:preferencesState.settingsStore,openDetails:()=>{
  if(!effects.isActive)return;
  closeAnchoredMenu();openDrawer(false);
  // 设置面板按标题选页签，传它自己那份标题；地址那一步按标题或 id 都认。
  void openSettings('appearance').then(panel=>{if(effects.isActive)panel.reveal('#homeGlowControls')});
}}).catch(error=>{if(effects.isActive&&error?.name!=='AbortError')console.error(error)});
/* 侧栏组件要用的那几样壳节点与动作：组件挂上时外壳已经装好。 */
const previousChrome=preferencesState.sidebarChrome;
preferencesState.sidebarChrome={foot:boardFoot,settings:document.querySelector('#settingsBtn'),glowMenu:glowPicker,libraryMenu:libraryPicker,brand:boardBrand,
  closeLibraryMenu:()=>libraryFloating.setOpen(false),
  manageLibraries:()=>{libraryFloating.setOpen(false);openDrawer(false);openConfigurationSection('library')},
  setTheme:mode=>{preferencesState.appSettings.theme=mode;preferencesState.saveSettings();applyTheme()}};
effects.own(()=>{preferencesState.sidebarChrome=previousChrome});
/* 品牌（媒体库选择）与开合键是壳里浮层的锚点，挪进侧栏标题行那个空槽：骨架画好时一次，路由树画上
   侧栏、换掉骨架时（`attached`）再一次。手机上抽屉收着时开合键回到顶栏原位，抽屉整块不可聚焦。 */
function placeBrand(){
  if(!effects.isActive)return;
  const head=document.querySelector('#drawerScroll > [data-sidebar-head]'),drawer=document.querySelector('#drawer');
  if(!head)return;
  boardBrand.setAttribute('aria-label',t('shell:libraryPicker.choose'));
  if(boardBrand.parentElement!==head)head.prepend(boardBrand);
  const expanded=drawer.classList.contains('open'),desktop=!narrowShell();
  if(desktop||expanded){if(boardToggle.parentElement!==head)head.append(boardToggle)}else if(boardToggle.parentElement!==toggleHome.parentElement)toggleHome.after(boardToggle);
  drawer.inert=!desktop&&!expanded;
}
preferencesState.placeSidebarHead=placeBrand;
placeBrand();
effects.listen(document, 'board:sidebar', placeBrand);
effects.listen.bind(applicationEffects, window)('resize',placeBrand);

let floatingScheduled=false,scrolled=scrollY>8;
document.body.classList.toggle('board-scrolled',scrolled);
function updateFloating(){
  floatingScheduled=false;
  const next=scrollY>8;
  if(next===scrolled)return;
  scrolled=next;
  document.body.classList.toggle('board-scrolled',scrolled);
}
effects.listen.bind(applicationEffects, window)('scroll',()=>{if(!floatingScheduled){floatingScheduled=true;effects.frame(updateFloating)}},{passive:true});effects.listen.bind(applicationEffects, window)('resize',updateFloating);

/* 替代 `html:has(.top :focus)`：仅在焦点真正进出顶栏时切换 `<html>` 上的 `data-top-focus`，
   避免弹层、侧栏或卡片聚焦触发整树 `:has()` 样式重算。 */
const topBar=document.querySelector('.top');
if(topBar){
  const setTopFocus=focused=>{
    if(document.documentElement.hasAttribute('data-top-focus')!==focused){
      document.documentElement.toggleAttribute('data-top-focus',focused);
    }
  };
  effects.listen(topBar,'focusin',()=>setTopFocus(true));
  effects.listen(topBar,'focusout',event=>{
    const next=event.relatedTarget;
    if(!(next instanceof Node&&topBar.contains(next)))setTopFocus(false);
  });
  effects.own(()=>document.documentElement.removeAttribute('data-top-focus'));
}

/* 同步 `html[data-selection-dock-open]`：覆盖全部 React 页面挂载的 `[data-selection-dock]`，
   替代 `styles.css` 中昂贵的 `.peach-react:has([data-selection-dock])` 与 `html[style*="--selection-dock-space"]`。 */
const syncSelectionDockOpen=()=>{
  const open=Boolean(document.querySelector('[data-selection-dock]')||document.documentElement.style.getPropertyValue('--selection-dock-space'));
  if(document.documentElement.hasAttribute('data-selection-dock-open')!==open){
    document.documentElement.toggleAttribute('data-selection-dock-open',open);
  }
};
let dockOpenQueued=false;
const scheduleSelectionDockOpen=()=>{
  if(dockOpenQueued)return;
  dockOpenQueued=true;
  queueMicrotask(()=>{dockOpenQueued=false;if(effects.isActive)syncSelectionDockOpen()});
};
effects.mutation(records=>{
  for(const record of records){
    for(const node of [...record.addedNodes,...record.removedNodes]){
      if(node instanceof Element&&(node.hasAttribute('data-selection-dock')||node.querySelector('[data-selection-dock]'))){
        scheduleSelectionDockOpen();
        return;
      }
    }
  }
}).observe(document.body,{childList:true,subtree:true});
effects.mutation(scheduleSelectionDockOpen).observe(document.documentElement,{attributes:true,attributeFilter:['style']});
syncSelectionDockOpen();
effects.own(()=>document.documentElement.removeAttribute('data-selection-dock-open'));

/* Generate an edge-normal displacement field using sibling glass composition:
   - Large surfaces (`sibling`): host has `backdrop-filter: none; background: none; isolation: auto`
     (NOT a Backdrop Root!), childless `[data-glass-backdrop]` runs downsampled pure CSS blur, and
     sibling childless `[data-glass-refract]` applies pure `feDisplacementMap` + sheen/fill/rim once
     (zero double-darkening, zero diamond corner artifacts, zero Blink Layerize on animated drift/glow).
   - Desktop `#drawer` adaptive bypass (Gate C verified): monitors ONLY the 3 desktop bleed strips
     (`[data-catalog-tier]`, `[data-shorts-strip]`/`[data-shorts-row]`, `.feednewrow`) via
     IntersectionObserver. When none intersect and `contentLeft - drawerRight >= 42px`, switches to
     algebraically exact solid `var(--glass-page-base)` (0 backdrop RenderPasses). When gap < 42px,
     confines live blur + right-edge refraction strictly to a 42px right-edge strip (83.8% reduction).
   - Small circular `.top>.ib` buttons (`single`, <=48px): single childless `[data-glass-refract]` leaf
     runs `blur(14px) url(#...) saturate(160%) var(--glass-lume)` + sheen/fill/rim in 1 RenderPass.
   - Mobile horizontal category scroll strip (`inline`): `[data-shortcuts-categories]`. */
if(/Chrome|Chromium|Edg\//.test(navigator.userAgent)){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg');svg.setAttribute('width','0');svg.setAttribute('height','0');svg.setAttribute('aria-hidden','true');svg.style.position='fixed';svg.style.pointerEvents='none';
  const defs=document.createElementNS(ns,'defs');svg.append(defs);document.body.append(svg);
  const panes='.board-filter-frame,.top>.ib,[data-sidebar-drawer],.reviewcontrols,.reviewgroupbar,[data-glass-pane]';
  const inlineOptics='[data-shortcuts-categories]';
  const singleOptics='.top>.ib';
  const driftAutoPanes='[data-settings-nav],[data-shortcuts-sidebar],.reviewcontrols,.reviewgroupbar';
  const BLEED_STRIPS='[data-catalog-tier],[data-shorts-strip],[data-shorts-row],.feednewrow';
  const BLUR_OUTSET_PX=42;
  const reducedMedia=typeof matchMedia==='function'
    ?matchMedia('(prefers-reduced-transparency: reduce), (prefers-contrast: more)'):null;
  const reducedOptics=()=>document.documentElement.classList.contains('board-high-contrast')||!!reducedMedia?.matches;
  const attached=new Map();const filterPool=new Map();let sequence=0;
  function acquireFilter(width,height,radius,clamped,stripWidth=0){
    const poolKey=`${width}:${height}:${radius}:${clamped?'c':'u'}:${stripWidth}`;
    let entry=filterPool.get(poolKey);
    if(entry){entry.refs++;return entry}
    const id=`peach-optic-${++sequence}`;
    const targetW=stripWidth>0?Math.min(stripWidth,width):width;
    const filter=document.createElementNS(ns,'filter');
    filter.id=id;filter.setAttribute('filterUnits','userSpaceOnUse');filter.setAttribute('color-interpolation-filters','sRGB');
    filter.setAttribute('x','0');filter.setAttribute('y','0');
    filter.setAttribute('width',String(targetW));filter.setAttribute('height',String(height));
    const map=document.createElementNS(ns,'feImage');
    map.setAttribute('result','edge-map');map.setAttribute('preserveAspectRatio','none');
    map.setAttribute('x','0');map.setAttribute('y','0');
    map.setAttribute('width',String(targetW));map.setAttribute('height',String(height));
    map.setAttribute('href',edgeMap(width,height,radius,clamped,stripWidth));
    const displacement=document.createElementNS(ns,'feDisplacementMap');
    displacement.setAttribute('in','SourceGraphic');displacement.setAttribute('in2','edge-map');
    displacement.setAttribute('xChannelSelector','R');displacement.setAttribute('yChannelSelector','G');
    displacement.setAttribute('scale','22');
    filter.append(map,displacement);defs.append(filter);
    entry={key:poolKey,id,filter,refs:1};filterPool.set(poolKey,entry);
    return entry;
  }
  function releaseFilter(entry){
    if(!entry)return;
    entry.refs--;
    if(entry.refs<=0){entry.filter.remove();filterPool.delete(entry.key)}
  }
  const observedBleed=new Set();const intersectingBleed=new Set();
  let drawerBackdropMode='live';let drawerBackdropFrame=0;
  const bleedObserver=typeof IntersectionObserver==='function'?new IntersectionObserver(entries=>{
    let changed=false;
    for(const entry of entries){
      if(entry.isIntersecting){if(!intersectingBleed.has(entry.target)){intersectingBleed.add(entry.target);changed=true}}
      else if(intersectingBleed.delete(entry.target))changed=true;
    }
    if(changed)scheduleDrawerBackdrop();
  },{threshold:0}):null;
  function computeDrawerBackdropMode(){
    if(!drawer||!drawer.isConnected||narrowShell())return 'live';
    const drawerRect=drawer.getBoundingClientRect();
    const main=document.getElementById('main');
    if(!main||!(drawerRect.width>0))return 'live';
    const mainRect=main.getBoundingClientRect();
    if(!(mainRect.width>0))return 'live';
    if(!document.documentElement.hasAttribute('data-contain-home-scroll')){
      const candidates=bleedObserver?intersectingBleed:document.querySelectorAll(BLEED_STRIPS);
      for(const el of candidates){
        if(!el.isConnected)continue;
        const rect=el.getBoundingClientRect();
        if(rect.width>0&&rect.height>0&&rect.bottom>0&&rect.top<innerHeight&&rect.left<drawerRect.right+BLUR_OUTSET_PX){
          return 'live';
        }
      }
    }
    let contentLeft=Infinity;
    const minY=drawerRect.top-BLUR_OUTSET_PX,maxY=drawerRect.bottom+BLUR_OUTSET_PX;
    for(const child of main.children){
      if(!(child instanceof HTMLElement)||child.hidden||child.matches(BLEED_STRIPS))continue;
      const rect=child.getBoundingClientRect();
      if(rect.width>0&&rect.height>0&&rect.bottom>minY&&rect.top<maxY&&rect.left<contentLeft)contentLeft=rect.left;
    }
    if(!Number.isFinite(contentLeft)){
      const padLeft=parseFloat(getComputedStyle(main).paddingLeft)||0;
      contentLeft=mainRect.left+padLeft;
    }
    return contentLeft-drawerRect.right>=BLUR_OUTSET_PX?'solid':'edge';
  }
  function applyDrawerBackdropMode(){
    drawerBackdropFrame=0;
    if(!effects.isActive||!drawer||!drawer.isConnected)return;
    const next=computeDrawerBackdropMode();
    if(next===drawerBackdropMode&&drawer.dataset.drawerBackdrop===next)return;
    drawerBackdropMode=next;
    drawer.dataset.drawerBackdrop=next;
    if(attached.has(drawer)&&!reducedOptics()&&!isSizing()){
      pendingOptics.add(drawer);
      flushOptics(null);
    }
  }
  function scheduleDrawerBackdrop(){
    if(drawerBackdropFrame)return;
    drawerBackdropFrame=effects.frame(applyDrawerBackdropMode);
  }
  function syncBleedStrips(){
    if(!bleedObserver){scheduleDrawerBackdrop();return}
    for(const el of [...observedBleed]){
      if(!el.isConnected||!el.matches(BLEED_STRIPS)){
        bleedObserver.unobserve(el);observedBleed.delete(el);intersectingBleed.delete(el);
      }
    }
    document.querySelectorAll(BLEED_STRIPS).forEach(el=>{
      if(!observedBleed.has(el)){observedBleed.add(el);bleedObserver.observe(el)}
    });
    scheduleDrawerBackdrop();
  }
  effects.own(()=>{
    bleedObserver?.disconnect();observedBleed.clear();intersectingBleed.clear();
    if(drawer)delete drawer.dataset.drawerBackdrop;
    for(const entry of attached.values()){
      entry.restore();
    }
    attached.clear();filterPool.clear();svg.remove();
    if(preferencesState.syncGlassOptics===sync)preferencesState.syncGlassOptics=previousOptics;
  });
  /* 侧栏开合过渡期间宽度逐帧变化，不重画贴图：先撤掉折射滤镜（保持背景模糊与填充，亮度零跳变），
     过渡停下再按终态尺寸补上。 */
  let sizing=0;const stale=new Set();const pendingFallback=new Set();let fallbackQueued=false;
  const isSizing=()=>sizing||document.documentElement.hasAttribute('data-sidebar-resizing');
  const sizingEvent=event=>(event.target===document.body&&event.propertyName==='padding-left')
    ||(attached.has(event.target)&&(event.propertyName==='width'||event.propertyName==='height'));
  const flushFallback=()=>{
    fallbackQueued=false;
    if(!effects.isActive||!isSizing()){pendingFallback.clear();return}
    const nodes=[...pendingFallback];pendingFallback.clear();
    for(const node of nodes)attached.get(node)?.fallback();
  };
  const queueFallback=node=>{
    if(stale.has(node))return;
    pendingFallback.add(node);
    if(!fallbackQueued){fallbackQueued=true;effects.frame(flushFallback)}
  };
  effects.listen(document, 'transitionrun', event=>{
    if(!sizingEvent(event))return;
    sizing++;
    if(event.target===document.body){
      for(const [node,entry] of attached){
        if(node.matches('.board-filter-frame,[data-filter-glass],[data-sidebar-drawer]'))entry.fallback();
      }
    }else attached.get(event.target)?.fallback();
  }, true);
  const settleSizing=event=>{
    if(!sizingEvent(event)||!sizing||--sizing)return;
    pendingFallback.clear();
    // 过渡刚停，补画不等空闲：终态那一帧就该是终态尺寸的贴图。
    stale.forEach(node=>pendingOptics.add(node));stale.clear();flushOptics(null);
    scheduleDrawerBackdrop();
  };
  effects.listen(document, 'transitionend', settleSizing, true);effects.listen(document, 'transitioncancel', settleSizing, true);
  effects.listen(document, 'board:sidebar', scheduleDrawerBackdrop);
  effects.listen(window, 'resize', scheduleDrawerBackdrop);
  function attach(node){
    if(attached.has(node))return;
    const mode=node.matches(inlineOptics)?'inline':node.matches(singleOptics)?'single':'sibling';
    const isDrawer=node===drawer;
    const optic=node.style.getPropertyValue('--glass-optic');
    const priority=node.style.getPropertyPriority('--glass-optic');
    const flag=node.dataset.opticGlass;
    const surfaceFlag=node.dataset.opticSurface;
    let backdrop=mode==='sibling'?node.querySelector(':scope > [data-glass-backdrop]'):null;
    let ownedBackdrop=false;
    let refract=mode==='inline'?null:node.querySelector(':scope > [data-glass-refract]');
    let ownedRefract=false;
    let drift=mode==='sibling'?node.querySelector(':scope > [data-glass-drift]'):null;
    let ownedDrift=false;
    const ensureLayers=()=>{
      if(mode==='inline')return {backdrop:null,refract:null,drift:null};
      if(mode==='sibling'&&(!backdrop||!backdrop.isConnected||backdrop.parentElement!==node)){
        backdrop=node.querySelector(':scope > [data-glass-backdrop]');
        if(!backdrop){
          backdrop=document.createElement('span');
          backdrop.dataset.glassBackdrop='';
          backdrop.setAttribute('aria-hidden','true');
          node.prepend(backdrop);
          ownedBackdrop=true;
        }
      }
      if(!refract||!refract.isConnected||refract.parentElement!==node){
        refract=node.querySelector(':scope > [data-glass-refract]');
        if(!refract){
          refract=document.createElement('span');
          refract.dataset.glassRefract='';
          refract.setAttribute('aria-hidden','true');
          if(backdrop&&backdrop.parentElement===node)backdrop.after(refract);
          else node.append(refract);
          ownedRefract=true;
        }
      }
      if(mode==='sibling'&&node.matches(driftAutoPanes)&&(!drift||!drift.isConnected||drift.parentElement!==node)){
        drift=node.querySelector(':scope > [data-glass-drift]');
        if(!drift){
          drift=document.createElement('span');
          drift.dataset.glassDrift='';
          drift.setAttribute('aria-hidden','true');
          drift.innerHTML='<span data-drift="b"><span></span></span><span data-drift="a"><span></span></span>';
          if(refract&&refract.parentElement===node)refract.after(drift);
          else node.append(drift);
          ownedDrift=true;
        }
      }
      return {backdrop,refract,drift};
    };
    let previous='';let activeFilter=null;
    const clearRefractFilter=()=>{
      if(backdrop)backdrop.style.removeProperty('--glass-edge-optic');
      if(refract){
        delete refract.dataset.active;
        if(mode==='single')refract.style.setProperty('--glass-refract','blur(14px) saturate(160%) var(--glass-lume)');
        else refract.style.removeProperty('--glass-refract');
      }
      releaseFilter(activeFilter);activeFilter=null;
    };
    const fallback=()=>{
      if(mode==='inline'){
        if(node.dataset.opticGlass&&node.style.getPropertyValue('--glass-optic')!=='blur(14px)')node.style.setProperty('--glass-optic','blur(14px)');
      }else{
        if(node.dataset.opticGlass&&node.style.getPropertyValue('--glass-optic')!=='blur(14px)')node.style.setProperty('--glass-optic','blur(14px)');
        clearRefractFilter();
      }
      previous='';stale.add(node);
    };
    const suspend=()=>{
      if(mode==='inline'){
        if(node.dataset.opticGlass&&node.style.getPropertyValue('--glass-optic')!=='blur(14px)')node.style.setProperty('--glass-optic','blur(14px)');
      }else{
        if(refract){
          delete refract.dataset.active;
          refract.style.removeProperty('--glass-refract');
        }
        if(backdrop){
          delete backdrop.dataset.active;
          backdrop.style.removeProperty('--glass-edge-optic');
        }
        if(surfaceFlag===undefined)delete node.dataset.opticSurface;else node.dataset.opticSurface=surfaceFlag;
      }
      releaseFilter(activeFilter);activeFilter=null;
      previous='';
      if(flag===undefined)delete node.dataset.opticGlass;else node.dataset.opticGlass=flag;
    };
    const draw=()=>{
      if(reducedOptics()){suspend();return}
      if(isSizing()){queueFallback(node);return}
      pendingOptics.add(node);scheduleOptics();
    };
    const paint=(width,height,radius)=>{
      if(reducedOptics()){suspend();return}
      const backdropMode=isDrawer?drawerBackdropMode:'live';
      const key=`${width}:${height}:${radius}:${backdropMode}`;
      const layers=ensureLayers();
      if(isDrawer&&backdropMode==='solid'){
        if(previous===key&&!activeFilter&&layers.backdrop?.dataset.active==='true')return;
        releaseFilter(activeFilter);activeFilter=null;previous=key;
        if(node.style.getPropertyValue('--glass-optic')!=='blur(14px)')node.style.setProperty('--glass-optic','blur(14px)');
        if(node.dataset.opticSurface!==mode)node.dataset.opticSurface=mode;
        if(layers.backdrop){
          layers.backdrop.style.removeProperty('--glass-edge-optic');
          layers.backdrop.dataset.active='true';
        }
        if(layers.refract){
          delete layers.refract.dataset.active;
          layers.refract.style.removeProperty('--glass-refract');
        }
        node.dataset.opticGlass='true';
        return;
      }
      if(isDrawer&&backdropMode==='edge'){
        if(previous===key&&activeFilter&&layers.backdrop?.dataset.active==='true')return;
        const nextFilter=acquireFilter(width,height,radius,true,BLUR_OUTSET_PX);
        releaseFilter(activeFilter);activeFilter=nextFilter;previous=key;
        if(node.style.getPropertyValue('--glass-optic')!=='blur(14px)')node.style.setProperty('--glass-optic','blur(14px)');
        if(node.dataset.opticSurface!==mode)node.dataset.opticSurface=mode;
        if(layers.backdrop){
          layers.backdrop.style.setProperty('--glass-edge-optic',`blur(14px) url("#${nextFilter.id}") saturate(160%) var(--glass-lume)`);
          layers.backdrop.dataset.active='true';
        }
        if(layers.refract){
          delete layers.refract.dataset.active;
          layers.refract.style.removeProperty('--glass-refract');
        }
        node.dataset.opticGlass='true';
        return;
      }
      if(previous===key&&activeFilter&&(mode==='inline'||layers.refract?.dataset.active==='true'))return;
      const nextFilter=acquireFilter(width,height,radius,mode==='sibling',0);
      releaseFilter(activeFilter);
      activeFilter=nextFilter;previous=key;
      if(mode==='inline'){
        node.style.setProperty('--glass-optic',`blur(14px) url("#${nextFilter.id}")`);
      }else{
        if(node.style.getPropertyValue('--glass-optic')!=='blur(14px)')node.style.setProperty('--glass-optic','blur(14px)');
        if(node.dataset.opticSurface!==mode)node.dataset.opticSurface=mode;
        if(layers.backdrop){
          layers.backdrop.style.removeProperty('--glass-edge-optic');
          layers.backdrop.dataset.active='true';
        }
        if(layers.refract){
          layers.refract.style.setProperty(
            '--glass-refract',
            mode==='single'
              ?`blur(14px) url("#${nextFilter.id}") saturate(160%) var(--glass-lume)`
              :`url("#${nextFilter.id}")`,
          );
          layers.refract.dataset.active='true';
        }
      }
      node.dataset.opticGlass='true';
    };
    const observer=effects.resize(draw);observer.observe(node);
    const cleanup=()=>{
      observer.disconnect();
      if(refract){delete refract.dataset.active;refract.style.removeProperty('--glass-refract')}
      if(backdrop){delete backdrop.dataset.active;backdrop.style.removeProperty('--glass-edge-optic')}
      releaseFilter(activeFilter);activeFilter=null;
      pendingOptics.delete(node);stale.delete(node);pendingFallback.delete(node);
    };
    const restore=()=>{
      cleanup();
      if(ownedBackdrop&&backdrop)backdrop.remove();
      if(ownedRefract&&refract)refract.remove();
      if(ownedDrift&&drift)drift.remove();
      if(optic)node.style.setProperty('--glass-optic',optic,priority);else node.style.removeProperty('--glass-optic');
      if(flag===undefined)delete node.dataset.opticGlass;else node.dataset.opticGlass=flag;
      if(surfaceFlag===undefined)delete node.dataset.opticSurface;else node.dataset.opticSurface=surfaceFlag;
    };
    attached.set(node,{observer,draw,paint,fallback,suspend,cleanup,restore});
    draw();
  }
  /* 位移贴图只由宽、高、圆角、夹紧与右缘裁切条决定：顶栏圆钮共用一枚非夹紧滤镜，大玻璃面按终态尺寸复用
     夹紧贴图，桌面 `#drawer` 边缘模式只采样完整圆角矩形最右侧 `stripWidth`（42px）条带，内边界向量自然归零。 */
  const edgeMaps=new Map();
  function edgeMap(width,height,radius,clamped,stripWidth=0){
    const key=`${width}:${height}:${radius}:${clamped?'c':'u'}:${stripWidth}`;const cached=edgeMaps.get(key);
    if(cached){edgeMaps.delete(key);edgeMaps.set(key,cached);return cached}
    const targetW=stripWidth>0?Math.min(stripWidth,width):width;
    const xOffset=stripWidth>0?Math.max(0,width-targetW):0;
    const ratio=Math.min(1,384/targetW,384/height);const w=Math.max(2,Math.round(targetW*ratio)),h=Math.max(2,Math.round(height*ratio));
    const canvas=document.createElement('canvas');canvas.width=w;canvas.height=h;const ctx=canvas.getContext('2d',{willReadFrequently:true});const pixels=ctx.createImageData(w,h);
    const distance=(x,y)=>{const qx=Math.abs(x-width/2)-(width/2-radius),qy=Math.abs(y-height/2)-(height/2-radius);return Math.hypot(Math.max(qx,0),Math.max(qy,0))+Math.min(Math.max(qx,qy),0)-radius};
    const depth=Math.min(24,Math.min(width,height)/3),maxDisp=11,margin=Math.max(2,1/ratio+0.5);
    for(let y=0;y<h;y++)for(let x=0;x<w;x++){
      const px=xOffset+(x+.5)/ratio,py=(y+.5)/ratio,inside=-distance(px,py);let dx=0,dy=0;
      if(inside>0&&inside<depth){
        const gx=distance(px+.5,py)-distance(px-.5,py),gy=distance(px,py+.5)-distance(px,py-.5),length=Math.hypot(gx,gy)||1;
        const raw=Math.sin(Math.PI*inside/depth);
        const bend=clamped?Math.min(raw,Math.max(0,inside-margin)/maxDisp):raw;
        dx=gx/length*bend;dy=gy/length*bend;
      }
      const i=(y*w+x)*4;pixels.data[i]=Math.round(128+dx*127);pixels.data[i+1]=Math.round(128+dy*127);pixels.data[i+2]=128;pixels.data[i+3]=255;
    }
    ctx.putImageData(pixels,0,0);const href=canvas.toDataURL();
    edgeMaps.set(key,href);if(edgeMaps.size>24)edgeMaps.delete(edgeMaps.keys().next().value);
    return href;
  }
  const pendingOptics=new Set();let opticsHandle=0;
  const idle=typeof requestIdleCallback==='function';
  function scheduleOptics(){
    if(opticsHandle)return;
    let ran=false;
    const run=deadline=>{ran=true;opticsHandle=0;flushOptics(deadline)};
    const handle=idle?requestIdleCallback(run,{timeout:300}):setTimeout(()=>run(null),50);
    opticsHandle=ran?0:handle;
  }
  effects.own(()=>{if(opticsHandle){if(idle)cancelIdleCallback(opticsHandle);else clearTimeout(opticsHandle)}opticsHandle=0;pendingOptics.clear();pendingFallback.clear();stale.clear()});
  function flushOptics(deadline){
    if(deadline!==null)opticsHandle=0;
    if(!effects.isActive)return;
    const nodes=[...pendingOptics].filter(node=>node.isConnected&&attached.has(node));pendingOptics.clear();
    if(reducedOptics()){nodes.forEach(node=>attached.get(node)?.suspend());return}
    if(isSizing()){nodes.forEach(node=>attached.get(node)?.fallback());return}
    const sizes=nodes.map(node=>{
      const width=Math.round(node.clientWidth),height=Math.round(node.clientHeight);
      return {node,width,height,radius:width&&height?Math.min(parseFloat(getComputedStyle(node).borderRadius)||22,width/2,height/2):0};
    });
    for(const [index,{node,width,height,radius}] of sizes.entries()){
      if(index&&deadline&&!deadline.didTimeout&&deadline.timeRemaining()<=0){
        sizes.slice(index).forEach(rest=>pendingOptics.add(rest.node));scheduleOptics();return;
      }
      if(width&&height)attached.get(node)?.paint(width,height,radius);
    }
  }
  const onOpticsPreference=()=>{
    if(!effects.isActive)return;
    if(reducedOptics()){
      attached.forEach(entry=>entry.suspend());
      return;
    }
    attached.forEach((_,node)=>pendingOptics.add(node));
    scheduleOptics();
  };
  reducedMedia?.addEventListener?.('change',onOpticsPreference);
  effects.own(()=>reducedMedia?.removeEventListener?.('change',onOpticsPreference));
  const sync=()=>{
    if(!effects.isActive)return;
    for(const [node,entry] of attached){
      if(!node.isConnected||!node.matches(panes)){entry.restore();attached.delete(node)}
    }
    document.querySelectorAll(panes).forEach(attach);
    syncBleedStrips();
    applyDrawerBackdropMode();
  };
  preferencesState.syncGlassOptics=sync;
  let wasHighContrast=document.documentElement.classList.contains('board-high-contrast');
  let wasResizing=document.documentElement.hasAttribute('data-sidebar-resizing');
  let wasContainHome=document.documentElement.hasAttribute('data-contain-home-scroll');
  effects.mutation(()=>{
    const nowHighContrast=document.documentElement.classList.contains('board-high-contrast');
    if(nowHighContrast!==wasHighContrast){
      wasHighContrast=nowHighContrast;
      onOpticsPreference();
    }
    const nowContainHome=document.documentElement.hasAttribute('data-contain-home-scroll');
    if(nowContainHome!==wasContainHome){
      wasContainHome=nowContainHome;
      scheduleDrawerBackdrop();
    }
    const nowResizing=document.documentElement.hasAttribute('data-sidebar-resizing');
    if(nowResizing!==wasResizing){
      wasResizing=nowResizing;
      if(nowResizing){
        attached.forEach(({fallback})=>fallback());return;
      }
      pendingFallback.clear();
      stale.forEach(node=>pendingOptics.add(node));stale.clear();scheduleOptics();
      scheduleDrawerBackdrop();
    }
  }).observe(document.documentElement,{attributes:true,attributeFilter:['data-sidebar-resizing','class','data-contain-home-scroll']});
  let syncQueued=false;
  const scheduleSync=()=>{
    if(syncQueued)return;
    syncQueued=true;
    queueMicrotask(()=>{syncQueued=false;sync()});
  };
  const skipMutationTarget=target=>target instanceof Element&&!!target.closest('#toasts,[data-media-grid]');
  effects.mutation(records=>{
    let needSync=false,needBleed=false;
    for(const record of records){
      if(skipMutationTarget(record.target))continue;
      if(record.target===document.getElementById('main'))needBleed=true;
      for(const node of [...record.addedNodes,...record.removedNodes]){
        if(!(node instanceof Element))continue;
        if(!needSync&&(node.matches(panes)||node.querySelector(panes)))needSync=true;
        if(!needBleed&&(node.matches(BLEED_STRIPS)||node.querySelector(BLEED_STRIPS)))needBleed=true;
        if(needSync&&needBleed)break;
      }
      if(needSync&&needBleed)break;
    }
    if(needSync)scheduleSync();
    else if(needBleed)syncBleedStrips();
  }).observe(document.body,{childList:true,subtree:true});sync();
}

})();
openDrawer(!narrowShell()&&sessionStorage.getItem('board.sidebar')!=='closed');
}
