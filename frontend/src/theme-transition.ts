/* 明暗主题切换的过渡：侧栏底栏那对明暗键按下时走这一份。 */
let themeChanging=false;
let revealTimer:ReturnType<typeof setTimeout>|undefined;
const FALLBACK_MASK='radial-gradient(circle closest-side,#000 78%,#0006 88%,transparent)';
let cachedMaskUrl:string|null=null;

/** 按 `radial-gradient(circle closest-side, #000 78%, #0006 88%, transparent)` 解析生成 `size×size` 羽化圆遮罩通道。 */
export function buildThemeMaskAlpha(size=256):Uint8ClampedArray{
  const out=new Uint8ClampedArray(size*size);
  const center=size/2,radius=size/2,midAlpha=0x66/0xff;
  for(let y=0;y<size;y++){
    const dy=y+0.5-center;
    for(let x=0;x<size;x++){
      const dx=x+0.5-center;
      const t=Math.hypot(dx,dy)/radius;
      let a=0;
      if(t<=0.78)a=1;
      else if(t<=0.88)a=1-((t-0.78)/0.10)*(1-midAlpha);
      else if(t<1)a=midAlpha*(1-(t-0.88)/0.12);
      out[y*size+x]=Math.round(a*255);
    }
  }
  return out;
}

/** 一次性预烘焙 256×256 PNG 遮罩 data-URI，避免过渡期间每帧以 4000×4000 尺寸重栅格化径向渐变。 */
export function getThemeRevealMask():string{
  if(cachedMaskUrl)return cachedMaskUrl;
  if(typeof document==='undefined')return FALLBACK_MASK;
  try{
    const size=256;
    const canvas=document.createElement('canvas');
    canvas.width=size;canvas.height=size;
    const ctx=canvas.getContext('2d');
    if(!ctx||typeof ctx.createImageData!=='function'||typeof ctx.putImageData!=='function'){
      return FALLBACK_MASK;
    }
    const alpha=buildThemeMaskAlpha(size);
    const pixels=ctx.createImageData(size,size);
    for(let i=0;i<alpha.length;i++)pixels.data[i*4+3]=alpha[i]!;
    ctx.putImageData(pixels,0,0);
    const dataUrl=canvas.toDataURL('image/png');
    if(!dataUrl.startsWith('data:image/'))return FALLBACK_MASK;
    cachedMaskUrl=`url("${dataUrl}")`;
    return cachedMaskUrl;
  }catch{
    return FALLBACK_MASK;
  }
}

/** 清理缓存的遮罩贴图（仅用于单元测试）。 */
export function resetThemeRevealMaskCache():void{
  cachedMaskUrl=null;
}

/** Board 的主题切换从触发器中心扩散，减少动态效果时直接应用。 */
export async function transitionTheme(button:HTMLElement,apply:()=>void):Promise<void>{
  if(themeChanging)return;
  if(!document.startViewTransition||matchMedia('(prefers-reduced-motion: reduce)').matches){apply();return}
  const rect=button.getBoundingClientRect(),x=rect.left+rect.width/2,y=rect.top+rect.height/2;
  const size=Math.hypot(Math.max(x,innerWidth-x),Math.max(y,innerHeight-y))*2.5;
  const mask=getThemeRevealMask();
  const style=document.createElement('style');style.textContent=`::view-transition-old(root){animation:none}::view-transition-new(root){mix-blend-mode:normal;mask-image:${mask};mask-repeat:no-repeat;will-change:mask-position,mask-size;animation:peach-theme-reveal 560ms cubic-bezier(.16,1,.3,1) both}@keyframes peach-theme-reveal{from{mask-position:${x}px ${y}px;mask-size:0px 0px}to{mask-position:${x-size/2}px ${y-size/2}px;mask-size:${size}px ${size}px}}`;
  themeChanging=true;document.head.append(style);
  const root=document.documentElement;
  clearTimeout(revealTimer);revealTimer=undefined;delete root.dataset.themeRevealing;
  root.dataset.themeSnapshot='true';
  let applied=false;
  const applyOnce=()=>{if(!applied){applied=true;apply()}};
  try{await document.startViewTransition(applyOnce).finished}catch{applyOnce()}
  finally{
    delete root.dataset.themeSnapshot;
    root.dataset.themeRevealing='true';
    revealTimer=setTimeout(()=>{delete root.dataset.themeRevealing;revealTimer=undefined},300);
    style.remove();themeChanging=false;
  }
}
