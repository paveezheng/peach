(function() {
	try {
		var e = typeof globalThis < "u" ? globalThis : typeof window < "u" ? window : typeof global < "u" ? global : typeof self < "u" ? self : {}, t = new e.Error().stack;
		t && (e._sentryDebugIds = e._sentryDebugIds || {}, e._sentryDebugIds[t] = "46588063-1284-4fc4-9601-c099ade07933", e._sentryDebugIdIdentifier = "sentry-dbid-46588063-1284-4fc4-9601-c099ade07933");
	} catch {}
})();
import { a as e, e as t, e$2 as n, i as r, l as i, l$1 as a, n as o, n$1 as s, r$1 as c } from "./peach-app.videojs-core-CgpWCeRv.js";
// ../web/vendor/videojs/10.8.0/custom-media-element-z0E9Zb1p.js
function l(e, t) {
	let n = {};
	for (let r in e) t.includes(r) || (n[r] = e[r]);
	return n;
}
var u = {
	borderRadius: "--media-video-border-radius",
	objectFit: "--media-object-fit",
	objectPosition: "--media-object-position",
	captionTrackDuration: "--media-caption-track-duration",
	captionTrackDelay: "--media-caption-track-delay",
	captionTrackY: "--media-caption-track-y"
};
function d(t) {
	return `
    <style>
      :host {
        display: contents;
      }

      video {
        display: block;
        width: 100%;
        height: 100%;
        border-radius: var(${u.borderRadius});
        object-fit: var(${u.objectFit}, contain);
        object-position: var(${u.objectPosition}, center);
      }

      video::-webkit-media-text-track-container {
        transition: translate var(${u.captionTrackDuration}, 0) ease-out;
        transition-delay: var(${u.captionTrackDelay}, 0);
        translate: 0 var(${u.captionTrackY}, 0);
        scale: 0.98;
        z-index: 1;
        font-family: inherit;
      }
    </style>
    <slot name="media">
      <video${e(t)}></video>
    </slot>
    <slot></slot>
  `;
}
function f(t) {
	return (n) => `
      <style>
        :host {
          display: inline-flex;
          line-height: 0;
          flex-direction: column;
          justify-content: end;
        }

        ${t} {
          width: 100%;
        }
      </style>
      <slot name="media">
        <${t}${e(n)}></${t}>
      </slot>
      <slot></slot>
    `;
}
var p = [
	"attach",
	"detach",
	"destroy"
];
function m(e, t) {
	let n = t[e];
	return n ? n.attribute ?? e.toLowerCase() : s(e);
}
function h(e, t, n) {
	let { attribute: r } = t[e] ?? {};
	return !!r && r in n;
}
function g(e, t, n) {
	return typeof t == "boolean" ? e !== null : typeof t == "number" ? Number(e) : e ?? (n && "empty" in n ? n.empty : "");
}
function ee(e, n) {
	let i = e !== "iframe", a = /* @__PURE__ */ new Map(), o = !1;
	class s extends (globalThis.HTMLElement ?? class {}) {
		static getTemplateHTML = e.endsWith("video") ? d : f(e);
		static shadowRootOptions = { mode: "open" };
		static properties = {
			autoPictureInPicture: { type: Boolean },
			autoplay: { type: Boolean },
			controls: { type: Boolean },
			controlsList: { type: String },
			crossOrigin: {
				type: String,
				empty: null
			},
			defaultMuted: {
				type: Boolean,
				attribute: "muted"
			},
			disablePictureInPicture: { type: Boolean },
			disableRemotePlayback: { type: Boolean },
			loading: { type: String },
			loop: { type: Boolean },
			playsInline: { type: Boolean },
			poster: {
				type: String,
				empty: ""
			},
			preload: {
				type: String,
				empty: null
			},
			src: {
				type: String,
				empty: ""
			},
			streamType: {
				type: String,
				attribute: "stream-type",
				empty: "unknown"
			}
		};
		static get observedAttributes() {
			return s.#e(this), [..._(this.properties)];
		}
		static #e(e) {
			if (o) return;
			o = !0;
			let t = e.properties;
			for (let r = n.prototype; r && r !== Object.prototype; r = Object.getPrototypeOf(r)) for (let i of Object.getOwnPropertyNames(r)) {
				if (i in s.prototype || p.includes(i) || h(i, t, n.prototype)) continue;
				let o = Object.getOwnPropertyDescriptor(r, i);
				if (!o) continue;
				let c = {
					enumerable: !0,
					configurable: !0
				};
				if (typeof o.value == "function") c.value = function(...e) {
					return this.#t[i](...e);
				};
				else if (o.get && (c.get = function() {
					return this.#t[i];
				}, o.set)) {
					let n = m(i, t);
					e.observedAttributes.includes(n) ? (a.set(n, i), c.set = function(e) {
						e === !0 || e === !1 || e == null ? this.toggleAttribute(n, !!e) : this.setAttribute(n, String(e));
					}) : c.set = function(e) {
						this.#t[i] = e;
					};
				}
				Object.defineProperty(s.prototype, i, c);
			}
			for (let [e, { type: n, attribute: r }] of Object.entries(t)) {
				if (e in s.prototype) continue;
				let t = r ?? e.toLowerCase();
				Object.defineProperty(s.prototype, e, {
					get: function() {
						return n === Boolean ? this.hasAttribute(t) : this.getAttribute(t);
					},
					set: function(e) {
						n === Boolean ? this.toggleAttribute(t, !!e) : this.setAttribute(t, e);
					},
					enumerable: !0,
					configurable: !0
				});
			}
		}
		#t;
		#n = /* @__PURE__ */ new Set();
		#r = /* @__PURE__ */ new Map();
		#i;
		constructor() {
			if (super(), !this.shadowRoot) {
				let n = this.constructor;
				this.attachShadow(n.shadowRootOptions);
				let o = _(n.properties), s = [...a.keys()], c = t(r(this.attributes), o), u = i ? l(c, s) : c;
				e && !u.part && (u.part = e), this.shadowRoot.innerHTML = n.getTemplateHTML(u);
			}
			this.#t = new n(), this.#a(), this.#i = new MutationObserver(this.#c.bind(this)), this.shadowRoot.addEventListener("slotchange", () => {
				this.#a(), this.#s();
			}), this.#s();
		}
		#a() {
			let e = this.target;
			e !== this.#t.target && (this.#t.target && this.#t.detach(), this.#t.attach(e));
		}
		get adapter() {
			return this.#t;
		}
		get target() {
			return this.querySelector(":scope > [slot=media]") ?? this.querySelector(e) ?? this.shadowRoot?.querySelector(e) ?? null;
		}
		removeTextTrack(e) {
			for (let [t, n] of this.#r) if (n.track === e) {
				this.#r.delete(t), n.remove(), t.remove();
				return;
			}
			this.#t.removeTextTrack?.(e);
		}
		connectedCallback() {
			e === "iframe" && (this.hasAttribute("data-cross-origin-frame") || this.setAttribute("data-cross-origin-frame", ""));
		}
		disconnectedCallback() {
			this.hasAttribute("keep-alive") || queueMicrotask(() => {
				this.isConnected || this.#t.destroy();
			});
		}
		addEventListener(e, t, n) {
			super.addEventListener(e, t, n), this.#n.has(e) || (this.#n.add(e), this.#t.addEventListener(e, this.#o));
		}
		removeEventListener(e, t, n) {
			super.removeEventListener(e, t, n);
		}
		#o = (e) => {
			e.composed || this.dispatchEvent(new e.constructor(e.type, e));
		};
		attributeChangedCallback(e, t, n) {
			let r = a.get(e);
			if (r) {
				if (t !== n) {
					let e = this.constructor.properties[r];
					this.#t[r] = g(n, this.#t[r], e);
				}
			} else (s.observedAttributes.includes(e) || !this.constructor.observedAttributes.includes(e)) && i && (n === null ? this.target?.removeAttribute(e) : this.target?.getAttribute(e) !== n && this.target?.setAttribute(e, n));
		}
		#s() {
			if (e === "iframe") return;
			let t = this.shadowRoot?.querySelector("slot:not([name])"), n = new Set(t?.assignedElements({ flatten: !0 }).filter((e) => e.localName === "track" || e.localName === "source"));
			for (let [e, t] of this.#r) n.has(e) || (t.remove(), this.#r.delete(e));
			for (let e of n) {
				let t = this.#r.get(e);
				t || (t = e.cloneNode(), this.#r.set(e, t), this.#i?.observe(e, { attributes: !0 })), this.target?.append(t), this.#l(t);
			}
		}
		#c(e) {
			for (let t of e) if (t.type === "attributes") {
				let { target: e, attributeName: n } = t, r = this.#r.get(e);
				r && n && (r.setAttribute(n, e.getAttribute(n) ?? ""), this.#l(r));
			}
		}
		#l(e) {
			e && e.localName === "track" && e.default && (e.kind === "chapters" || e.kind === "metadata") && e.track.mode === "disabled" && (e.track.mode = "hidden");
		}
	}
	return s;
}
function _(e) {
	return Object.keys(e).map((t) => m(t, e));
}
// ../web/vendor/videojs/10.8.0/html-video-adapter-CMWKvRXT.js
var v = class extends i {
	get poster() {
		return this.target?.poster ?? "";
	}
	set poster(e) {
		this.target && (this.target.poster = e);
	}
	get playsInline() {
		return this.target?.playsInline ?? !1;
	}
	set playsInline(e) {
		this.target && (this.target.playsInline = e);
	}
	get videoWidth() {
		return this.target?.videoWidth ?? 0;
	}
	get videoHeight() {
		return this.target?.videoHeight ?? 0;
	}
	get disablePictureInPicture() {
		return this.target?.disablePictureInPicture ?? !1;
	}
	set disablePictureInPicture(e) {
		this.target && (this.target.disablePictureInPicture = e);
	}
	get webkitCurrentPlaybackTargetIsWireless() {
		return this.target?.webkitCurrentPlaybackTargetIsWireless;
	}
	get webkitPresentationMode() {
		return this.target?.webkitPresentationMode;
	}
	get webkitSetPresentationMode() {
		let e = this.target, t = e?.webkitSetPresentationMode;
		return c(t) ? t.bind(e) : void 0;
	}
	get isPictureInPicture() {
		let e = this.target;
		return !!e && globalThis.document?.pictureInPictureElement === e || this.webkitPresentationMode === "picture-in-picture";
	}
	get isFullscreen() {
		let e = this.target;
		if (!e) return !1;
		if (this.webkitPresentationMode === "fullscreen") return !0;
		let t = globalThis.document;
		return t?.fullscreenElement === e || t?.webkitFullscreenElement === e;
	}
	async requestPictureInPicture() {
		return this.target ? this.target.requestPictureInPicture() : Promise.reject();
	}
	async exitPictureInPicture() {
		return this.target ? globalThis.document?.exitPictureInPicture() : Promise.reject();
	}
	requestFullscreen() {
		return this.target ? this.target.requestFullscreen() : Promise.reject();
	}
	exitFullscreen() {
		return this.target ? globalThis.document?.exitFullscreen() : Promise.reject();
	}
};
// ../web/vendor/videojs/10.8.0/media-attach-mixin-BA1JRbCc.js
function y(e) {
	return (t) => {
		class r extends t {
			#e = null;
			#t = null;
			getMediaTarget() {
				return this;
			}
			connectedCallback() {
				super.connectedCallback?.(), this.dispatchEvent(new n(e, this, (e, t) => {
					t && (this.#t = t), this.#e?.(), this.#e = null;
					let n = this.getMediaTarget();
					this.isConnected && e && n && (this.#e = e.registerMedia(n));
				}, !1));
			}
			disconnectedCallback() {
				this.#e?.(), this.#e = null, this.#t?.(), this.#t = null, super.disconnectedCallback?.();
			}
		}
		return r;
	};
}
var b = y(o), x = class extends Event {
	rendition;
	constructor(e, t) {
		super(e), this.rendition = t.rendition;
	}
}, S = /* @__PURE__ */ new WeakMap();
function C(e) {
	return S.get(e) ?? w(e, {});
}
function w(e, t) {
	let n = S.get(e);
	return n || S.set(e, n = {}), Object.assign(n, t);
}
function te(e, t) {
	let n = C(e).media?.deref()?.audioRenditions;
	C(t).media = C(e).media, C(t).track = e;
	let r = C(e).renditionSet;
	r.add(t);
	let i = r.size - 1;
	i in O.prototype || Object.defineProperty(O.prototype, i, { get() {
		return D(this)[i];
	} }), queueMicrotask(() => {
		n && e.enabled && n.dispatchEvent(new x("addrendition", { rendition: t }));
	});
}
function T(e) {
	let t = C(e).media?.deref()?.audioRenditions, n = C(e).track;
	C(n).renditionSet.delete(e), queueMicrotask(() => {
		t && n.enabled && t.dispatchEvent(new x("removerendition", { rendition: e }));
	});
}
function E(e) {
	let t = C(e).media?.deref()?.audioRenditions;
	t && !C(t).changeRequested && (C(t).changeRequested = !0, queueMicrotask(() => {
		delete C(t).changeRequested, C(e).track.enabled && t.dispatchEvent(new Event("change"));
	}));
}
function D(e) {
	let t = C(e).media?.deref();
	return t ? [...t.audioTracks].filter((e) => e.enabled).flatMap((e) => [...C(e).renditionSet]) : [];
}
var O = class extends EventTarget {
	#e;
	#t;
	#n;
	[Symbol.iterator]() {
		return D(this).values();
	}
	get length() {
		return D(this).length;
	}
	getRenditionById(e) {
		return D(this).find((t) => `${t.id}` == `${e}`) ?? null;
	}
	get selectedIndex() {
		return D(this).findIndex((e) => e.selected);
	}
	set selectedIndex(e) {
		for (let [t, n] of D(this).entries()) n.selected = t === e;
	}
	get onaddrendition() {
		return this.#e;
	}
	set onaddrendition(e) {
		this.#e &&= (this.removeEventListener("addrendition", this.#e), void 0), c(e) && (this.#e = e, this.addEventListener("addrendition", e));
	}
	get onremoverendition() {
		return this.#t;
	}
	set onremoverendition(e) {
		this.#t &&= (this.removeEventListener("removerendition", this.#t), void 0), c(e) && (this.#t = e, this.addEventListener("removerendition", e));
	}
	get onchange() {
		return this.#n;
	}
	set onchange(e) {
		this.#n &&= (this.removeEventListener("change", this.#n), void 0), c(e) && (this.#n = e, this.addEventListener("change", e));
	}
}, k = class {
	src;
	id;
	bitrate;
	codec;
	#e = !1;
	get selected() {
		return this.#e;
	}
	set selected(e) {
		this.#e !== e && (this.#e = e, E(this));
	}
}, A = class extends Event {
	track;
	constructor(e, t) {
		super(e), this.track = t.track;
	}
};
function j(e, t) {
	let n = e.audioTracks;
	C(t).media = new WeakRef(e), C(t).renditionSet || (C(t).renditionSet = /* @__PURE__ */ new Set());
	let r = C(n).trackSet;
	r.add(t);
	let i = r.size - 1;
	i in N.prototype || Object.defineProperty(N.prototype, i, { get() {
		return [...C(this).trackSet][i];
	} }), queueMicrotask(() => {
		n.dispatchEvent(new A("addtrack", { track: t }));
	});
}
function M(e) {
	let t = C(e).media?.deref()?.audioTracks;
	t && C(t).trackSet.delete(e) && queueMicrotask(() => {
		t.dispatchEvent(new A("removetrack", { track: e }));
	});
}
function ne(e) {
	let t = C(e).media?.deref()?.audioTracks;
	t && !C(t).changeRequested && (C(t).changeRequested = !0, queueMicrotask(() => {
		delete C(t).changeRequested, t.dispatchEvent(new Event("change"));
	}));
}
var N = class extends EventTarget {
	#e;
	#t;
	#n;
	constructor() {
		super(), C(this).trackSet = /* @__PURE__ */ new Set();
	}
	get #r() {
		return C(this).trackSet;
	}
	[Symbol.iterator]() {
		return this.#r.values();
	}
	get length() {
		return this.#r.size;
	}
	getTrackById(e) {
		return [...this.#r].find((t) => t.id === e) ?? null;
	}
	get onaddtrack() {
		return this.#e;
	}
	set onaddtrack(e) {
		this.#e &&= (this.removeEventListener("addtrack", this.#e), void 0), c(e) && (this.#e = e, this.addEventListener("addtrack", e));
	}
	get onremovetrack() {
		return this.#t;
	}
	set onremovetrack(e) {
		this.#t &&= (this.removeEventListener("removetrack", this.#t), void 0), c(e) && (this.#t = e, this.addEventListener("removetrack", e));
	}
	get onchange() {
		return this.#n;
	}
	set onchange(e) {
		this.#n &&= (this.removeEventListener("change", this.#n), void 0), c(e) && (this.#n = e, this.addEventListener("change", e));
	}
}, P = class {
	id;
	kind;
	label = "";
	language = "";
	sourceBuffer;
	#e = !1;
	addRendition(e, t, n) {
		let r = new k();
		return r.src = e, r.codec = t, r.bitrate = n, te(this, r), r;
	}
	removeRendition(e) {
		T(e);
	}
	get enabled() {
		return this.#e;
	}
	set enabled(e) {
		this.#e !== e && (this.#e = e, ne(this));
	}
};
function F(e, t) {
	let n = C(e).media?.deref()?.videoRenditions;
	C(t).media = C(e).media, C(t).track = e;
	let r = C(e).renditionSet;
	r.add(t);
	let i = r.size - 1;
	i in B.prototype || Object.defineProperty(B.prototype, i, { get() {
		return z(this)[i];
	} }), queueMicrotask(() => {
		n && e.selected && n.dispatchEvent(new x("addrendition", { rendition: t }));
	});
}
function I(e) {
	let t = C(e).media?.deref()?.videoRenditions, n = C(e).track;
	C(n).renditionSet.delete(e), queueMicrotask(() => {
		t && n.selected && t.dispatchEvent(new x("removerendition", { rendition: e }));
	});
}
function L(e) {
	let t = C(e).media?.deref()?.videoRenditions;
	t && !C(t).changeRequested && (C(t).changeRequested = !0, queueMicrotask(() => {
		delete C(t).changeRequested, C(e).track.selected && t.dispatchEvent(new Event("change"));
	}));
}
function R(e) {
	let t = C(e).media?.deref()?.videoRenditions;
	t && !C(t).activeChangeRequested && (C(t).activeChangeRequested = !0, queueMicrotask(() => {
		delete C(t).activeChangeRequested, C(e).track.selected && t.dispatchEvent(new Event("activechange"));
	}));
}
function z(e) {
	let t = C(e).media?.deref();
	return t ? [...t.videoTracks].filter((e) => e.selected).flatMap((e) => [...C(e).renditionSet]) : [];
}
var B = class extends EventTarget {
	#e;
	#t;
	#n;
	[Symbol.iterator]() {
		return z(this).values();
	}
	get length() {
		return z(this).length;
	}
	getRenditionById(e) {
		return z(this).find((t) => `${t.id}` == `${e}`) ?? null;
	}
	get selectedIndex() {
		return z(this).findIndex((e) => e.selected);
	}
	set selectedIndex(e) {
		for (let [t, n] of z(this).entries()) n.selected = t === e;
	}
	get onaddrendition() {
		return this.#e;
	}
	set onaddrendition(e) {
		this.#e &&= (this.removeEventListener("addrendition", this.#e), void 0), c(e) && (this.#e = e, this.addEventListener("addrendition", e));
	}
	get onremoverendition() {
		return this.#t;
	}
	set onremoverendition(e) {
		this.#t &&= (this.removeEventListener("removerendition", this.#t), void 0), c(e) && (this.#t = e, this.addEventListener("removerendition", e));
	}
	get onchange() {
		return this.#n;
	}
	set onchange(e) {
		this.#n &&= (this.removeEventListener("change", this.#n), void 0), c(e) && (this.#n = e, this.addEventListener("change", e));
	}
}, V = class {
	src;
	id;
	width;
	height;
	bitrate;
	frameRate;
	codec;
	#e = !1;
	#t = !1;
	get selected() {
		return this.#e;
	}
	set selected(e) {
		this.#e !== e && (this.#e = e, L(this));
	}
	get active() {
		return this.#t;
	}
	set active(e) {
		this.#t !== e && (this.#t = e, R(this));
	}
};
function H(e, t) {
	let n = e.videoTracks;
	C(t).media = new WeakRef(e), C(t).renditionSet || (C(t).renditionSet = /* @__PURE__ */ new Set());
	let r = C(n).trackSet;
	r.add(t);
	let i = r.size - 1;
	i in G.prototype || Object.defineProperty(G.prototype, i, { get() {
		return [...C(this).trackSet][i];
	} }), queueMicrotask(() => {
		n.dispatchEvent(new A("addtrack", { track: t }));
	});
}
function U(e) {
	let t = C(e).media?.deref()?.videoTracks;
	t && C(t).trackSet.delete(e) && queueMicrotask(() => {
		t.dispatchEvent(new A("removetrack", { track: e }));
	});
}
function W(e) {
	let t = C(e).media?.deref()?.videoTracks ?? [], n = !1;
	for (let r of t) r !== e && (r.selected = !1, n = !0);
	n && (C(t).changeRequested || (C(t).changeRequested = !0, queueMicrotask(() => {
		delete C(t).changeRequested, t.dispatchEvent(new Event("change"));
	})));
}
var G = class extends EventTarget {
	#e;
	#t;
	#n;
	constructor() {
		super(), C(this).trackSet = /* @__PURE__ */ new Set();
	}
	get #r() {
		return C(this).trackSet;
	}
	[Symbol.iterator]() {
		return this.#r.values();
	}
	get length() {
		return this.#r.size;
	}
	getTrackById(e) {
		return [...this.#r].find((t) => t.id === e) ?? null;
	}
	get selectedIndex() {
		return [...this.#r].findIndex((e) => e.selected);
	}
	get onaddtrack() {
		return this.#e;
	}
	set onaddtrack(e) {
		this.#e &&= (this.removeEventListener("addtrack", this.#e), void 0), c(e) && (this.#e = e, this.addEventListener("addtrack", e));
	}
	get onremovetrack() {
		return this.#t;
	}
	set onremovetrack(e) {
		this.#t &&= (this.removeEventListener("removetrack", this.#t), void 0), c(e) && (this.#t = e, this.addEventListener("removetrack", e));
	}
	get onchange() {
		return this.#n;
	}
	set onchange(e) {
		this.#n &&= (this.removeEventListener("change", this.#n), void 0), c(e) && (this.#n = e, this.addEventListener("change", e));
	}
}, K = class {
	id;
	kind;
	label = "";
	language = "";
	sourceBuffer;
	#e = !1;
	addRendition(e, t, n, r, i, a) {
		let o = new V();
		return o.src = e, o.width = t, o.height = n, o.frameRate = a, o.bitrate = i, o.codec = r, F(this, o), o;
	}
	removeRendition(e) {
		I(e);
	}
	get selected() {
		return this.#e;
	}
	set selected(e) {
		this.#e !== e && (this.#e = e, e === !0 && W(this));
	}
}, q = globalThis.HTMLMediaElement, J = Q(q, "video"), Y = Q(q, "audio");
function X(e) {
	if (!e?.prototype) return e;
	let t = e.prototype, n = Q(e, "video");
	(!n || `${n}`.includes("[native code]")) && Object.defineProperty(t, "videoTracks", { get() {
		return ae(this);
	} });
	let r = Q(e, "audio");
	if ((!r || `${r}`.includes("[native code]")) && Object.defineProperty(t, "audioTracks", { get() {
		return oe(this);
	} }), Z(t, "addVideoTrack") || (t.addVideoTrack = function(e, t = "", n = "") {
		let r = new K();
		return r.kind = e, r.label = t, r.language = n, H(this, r), r;
	}), Z(t, "removeVideoTrack") || (t.removeVideoTrack = U), Z(t, "addAudioTrack") || (t.addAudioTrack = function(e, t = "", n = "") {
		let r = new P();
		return r.kind = e, r.label = t, r.language = n, j(this, r), r;
	}), Z(t, "removeAudioTrack") || (t.removeAudioTrack = M), !Z(t, "detach")) {
		let e = t.detach;
		t.detach = function() {
			let t = C(this);
			t.videoTracksCleanup?.abort(), t.audioTracksCleanup?.abort(), delete t.videoTracks, delete t.audioTracks, delete t.videoTracksCleanup, delete t.audioTracksCleanup, e?.call(this);
		};
	}
	return Z(t, "videoRenditions") || Object.defineProperty(t, "videoRenditions", { get() {
		return re(this);
	} }), Z(t, "audioRenditions") || Object.defineProperty(t, "audioRenditions", { get() {
		return ie(this);
	} }), e;
}
function Z(e, t) {
	return Object.hasOwn(e, t);
}
function re(e) {
	let t = C(e).videoRenditions;
	return t || (t = new B(), C(t).media = new WeakRef(e), C(e).videoRenditions = t), t;
}
function ie(e) {
	let t = C(e).audioRenditions;
	return t || (t = new O(), C(t).media = new WeakRef(e), C(e).audioRenditions = t), t;
}
function Q(e, t) {
	if (e?.prototype) return Object.getOwnPropertyDescriptor(e.prototype, `${t}Tracks`)?.get;
}
function $(e) {
	return a(e, ["addEventListener", "removeEventListener"]);
}
function ae(e) {
	let t = C(e).videoTracks;
	if (!t) {
		t = new G(), C(e).videoTracks = t;
		let n = e.target, r = J && n ? J.call(n) : void 0;
		if ($(r)) {
			let n = t;
			for (let t of r) H(e, t);
			let i = () => {
				n.dispatchEvent(new Event("change"));
			}, a = (t) => {
				[...n].some((e) => e instanceof K) || H(e, t.track);
			}, o = (e) => {
				U(e.track);
			}, s = (e) => {
				if (e.track instanceof K) for (let e of r) U(e);
			}, c = new AbortController(), { signal: l } = c;
			C(e).videoTracksCleanup = c, r.addEventListener("change", i, { signal: l }), r.addEventListener("addtrack", a, { signal: l }), r.addEventListener("removetrack", o, { signal: l }), n.addEventListener("addtrack", s, { signal: l });
		}
	}
	return t;
}
function oe(e) {
	let t = C(e).audioTracks;
	if (!t) {
		t = new N(), C(e).audioTracks = t;
		let n = e.target, r = Y && n ? Y.call(n) : void 0;
		if ($(r)) {
			let n = t;
			for (let t of r) j(e, t);
			let i = () => {
				n.dispatchEvent(new Event("change"));
			}, a = (t) => {
				[...n].some((e) => e instanceof P) || j(e, t.track);
			}, o = (e) => {
				M(e.track);
			}, s = (e) => {
				if (e.track instanceof P) for (let e of r) M(e);
			}, c = new AbortController(), { signal: l } = c;
			C(e).audioTracksCleanup = c, r.addEventListener("change", i, { signal: l }), r.addEventListener("addtrack", a, { signal: l }), r.addEventListener("removetrack", o, { signal: l }), n.addEventListener("addtrack", s, { signal: l });
		}
	}
	return t;
}
export { X as N, ee as f, v as n, b as r };

//# debugId=46588063-1284-4fc4-9601-c099ade07933