// ../web/vendor/videojs/10.8.0/safe-define-DXxmf7BV.js
(function() {
	try {
		var e = typeof globalThis < "u" ? globalThis : typeof window < "u" ? window : typeof global < "u" ? global : typeof self < "u" ? self : {}, t = new e.Error().stack;
		t && (e._sentryDebugIds = e._sentryDebugIds || {}, e._sentryDebugIds[t] = "30050fa4-0d4b-40aa-83c7-a1ae87e2db5d", e._sentryDebugIdIdentifier = "sentry-dbid-30050fa4-0d4b-40aa-83c7-a1ae87e2db5d");
	} catch {}
})();
function e(e, t = e.tagName) {
	let n = globalThis.customElements;
	n && !n.get(t) && n.define(t, e);
}
// ../web/vendor/videojs/10.8.0/predicate-DSCS8XT4.js
function t(e) {
	return typeof e == "string";
}
function n(e) {
	return typeof e == "number";
}
function r(e) {
	return typeof e == "boolean";
}
function i(e) {
	return typeof e == "function";
}
function a(e) {
	return e === null;
}
function o(e) {
	return e === void 0;
}
function s(e) {
	return e == null;
}
function c(e) {
	return e instanceof Promise;
}
function l(e) {
	return typeof e == "object" && !!e;
}
function u(e, t) {
	return l(e) ? t.every((t) => i(e[t])) : !1;
}
function d(e) {
	if (!l(e)) return !1;
	let t = Object.getPrototypeOf(e);
	return t === null || t === Object.prototype;
}
function f(e) {
	return e instanceof Error && e.name === "AbortError";
}
// ../web/vendor/videojs/10.8.0/create-context--NqP-Eqb.js
var p = class extends Event {
	constructor(e, t, n, r) {
		super("context-request", {
			bubbles: !0,
			composed: !0
		}), this.context = e, this.contextTarget = t, this.callback = n, this.subscribe = r ?? !1;
	}
};
function m(e) {
	return e;
}
// ../web/vendor/videojs/10.8.0/context-provider-ivCWVZbp.js
var h = class {
	get value() {
		return this.o;
	}
	set value(e) {
		this.setValue(e);
	}
	setValue(e, t = !1) {
		let n = t || !Object.is(e, this.o);
		this.o = e, n && this.updateObservers();
	}
	constructor(e) {
		this.subscriptions = /* @__PURE__ */ new Map(), this.updateObservers = () => {
			for (let [e, { disposer: t }] of this.subscriptions) e(this.o, t);
		}, e !== void 0 && (this.value = e);
	}
	addCallback(e, t, n) {
		if (!n) return void e(this.value);
		this.subscriptions.has(e) || this.subscriptions.set(e, {
			disposer: () => {
				this.subscriptions.delete(e);
			},
			consumerHost: t
		});
		let { disposer: r } = this.subscriptions.get(e);
		e(this.value, r);
	}
	clearCallbacks() {
		this.subscriptions.clear();
	}
}, g = class extends Event {
	constructor(e, t) {
		super("context-provider", {
			bubbles: !0,
			composed: !0
		}), this.context = e, this.contextTarget = t;
	}
}, _ = class extends h {
	constructor(e, t, n) {
		super(t.context === void 0 ? n : t.initialValue), this.onContextRequest = (e) => {
			if (e.context !== this.context) return;
			let t = e.contextTarget ?? e.composedPath()[0];
			t !== this.host && (e.stopPropagation(), this.addCallback(e.callback, t, e.subscribe));
		}, this.onProviderRequest = (e) => {
			if (e.context !== this.context || (e.contextTarget ?? e.composedPath()[0]) === this.host) return;
			let t = /* @__PURE__ */ new Set();
			for (let [e, { consumerHost: n }] of this.subscriptions) t.has(e) || (t.add(e), n.dispatchEvent(new p(this.context, n, e, !0)));
			e.stopPropagation();
		}, this.host = e, this.context = t.context === void 0 ? t : t.context, this.attachListeners(), this.host.addController?.(this);
	}
	attachListeners() {
		this.host.addEventListener("context-request", this.onContextRequest), this.host.addEventListener("context-provider", this.onProviderRequest);
	}
	hostConnected() {
		this.host.dispatchEvent(new g(this.context, this.host));
	}
};
// ../web/vendor/videojs/10.8.0/predicates-CkGkSv7A.js
function v(e) {
	return e instanceof Node && e.nodeType === 11 && "host" in e;
}
function y(e) {
	return e instanceof HTMLMediaElement;
}
// ../web/vendor/videojs/10.8.0/reactive-element-BsT-jgMW.js
var b = /* @__PURE__ */ new WeakMap(), x = /* @__PURE__ */ new Map(), ee = globalThis.HTMLElement ?? class {}, S = class extends ee {
	static {
		this.properties = {};
	}
	static get observedAttributes() {
		return [...C(this).attrToProp.keys()];
	}
	#e;
	#t;
	#n;
	#r;
	#i;
	constructor() {
		super(), this.#e = /* @__PURE__ */ new Set(), this.#t = /* @__PURE__ */ new Map(), this.#r = !1, this.isUpdatePending = !1, this.hasUpdated = !1, this.#i = new Promise((e) => this.enableUpdating = e);
		let { props: e } = C(this.constructor);
		for (let t of e.keys()) Object.hasOwn(this, t) && ((this.#n ??= /* @__PURE__ */ new Map()).set(t, this[t]), delete this[t]);
		this.requestUpdate();
	}
	enableUpdating(e) {}
	addController(e) {
		this.#e.add(e), this.isConnected && e.hostConnected?.();
	}
	removeController(e) {
		this.#e.delete(e);
	}
	connectedCallback() {
		this.#o(), this.enableUpdating(!0);
		for (let e of this.#e) e.hostConnected?.();
	}
	disconnectedCallback() {
		for (let e of this.#e) e.hostDisconnected?.();
	}
	attributeChangedCallback(e, t, n) {
		if (t === n) return;
		let { props: r, attrToProp: i } = C(this.constructor), a = i.get(e);
		if (!a) return;
		let o = r.get(a);
		if (!o) return;
		let s = n;
		o.type === Boolean ? s = n !== null : o.type === Number && (s = n === null ? null : Number(n)), this[a] = s;
	}
	requestUpdate(e, t) {
		e !== void 0 && !this.#t.has(e) && this.#t.set(e, t), !this.isUpdatePending && (this.#i = this.#a());
	}
	async #a() {
		this.isUpdatePending = !0;
		try {
			await this.#i;
		} catch (e) {
			Promise.reject(e);
		}
		let e = this.scheduleUpdate();
		return e != null && await e, !this.isUpdatePending;
	}
	scheduleUpdate() {
		this.performUpdate();
	}
	performUpdate() {
		if (!this.isUpdatePending) return;
		let e = this.#t;
		this.willUpdate(e);
		for (let e of this.#e) e.hostUpdate?.();
		this.update(e), this.#t = /* @__PURE__ */ new Map(), this.isUpdatePending = !1;
		for (let e of this.#e) e.hostUpdated?.();
		this.hasUpdated || (this.hasUpdated = !0, this.firstUpdated(e)), this.updated(e);
	}
	willUpdate(e) {}
	update(e) {}
	firstUpdated(e) {}
	updated(e) {}
	get updateComplete() {
		return this.#i;
	}
	#o() {
		if (this.#r) return;
		this.#r = !0;
		let { props: e } = C(this.constructor);
		for (let t of e.keys()) {
			let e = this.#n?.has(t) ?? !1, n = Object.hasOwn(this, t);
			if (!e && !n) continue;
			let r = e ? this.#n?.get(t) : Reflect.get(this, t);
			n && Reflect.deleteProperty(this, t), Reflect.set(this, t, r);
		}
		this.#n = void 0;
	}
};
function C(e) {
	let t = b.get(e);
	if (t) return t;
	let n = /* @__PURE__ */ new Map(), r = /* @__PURE__ */ new Map();
	for (let [t, i] of Object.entries(e.properties)) if (n.set(t, i), r.set(i.attribute ?? t, t), !Object.getOwnPropertyDescriptor(e.prototype, t)?.get) {
		let n = x.get(t);
		n || (n = Symbol(t), x.set(t, n)), Object.defineProperty(e.prototype, t, {
			get() {
				return this[n];
			},
			set(e) {
				let r = this[n];
				this[n] = e, Object.is(r, e) || this.requestUpdate(t, r);
			},
			configurable: !0,
			enumerable: !0
		});
	}
	let i = {
		props: n,
		attrToProp: r
	};
	return b.set(e, i), i;
}
// ../web/vendor/videojs/10.8.0/ui-element-DZ51ZojZ.js
function te(e, t, n = {}) {
	if (!e || typeof document > "u") return;
	let r = e;
	for (; r;) {
		let e = t(r);
		if (!o(e)) return e;
		r = n.composed ? w(r) : r.parentElement;
	}
}
function w(e) {
	if (e.assignedSlot) return e.assignedSlot;
	if (e.parentElement) return e.parentElement;
	let t = e.getRootNode();
	return v(t) ? t.host : null;
}
function ne(e) {
	return te(e, (e) => e.hasAttribute("keep-alive") ? !0 : void 0, { composed: !0 }) ?? !1;
}
var re = /* @__PURE__ */ new WeakSet();
function ie(e) {
	e.shadowRoot && ae(e.shadowRoot), ae(e);
}
function ae(e) {
	for (let t of Array.from(e.children)) re.has(t) ? t.destroy() : ie(t);
}
function oe(e) {
	class t extends e {
		#e = !1;
		#t = /* @__PURE__ */ new Set();
		constructor(...e) {
			super(...e), re.add(this);
		}
		get destroyed() {
			return this.#e;
		}
		destroy() {
			this.#e || (this.#e = !0, ie(this), this.destroyCallback());
		}
		destroyCallback() {
			for (let e of this.#t) e.hostDestroyed?.();
		}
		addController(e) {
			super.addController(e), this.#t.add(e);
		}
		removeController(e) {
			super.removeController(e), this.#t.delete(e);
		}
		connectedCallback() {
			this.#e || super.connectedCallback();
		}
		disconnectedCallback() {
			super.disconnectedCallback(), !this.#e && !ne(this) && requestAnimationFrame(() => {
				requestAnimationFrame(() => {
					this.isConnected || this.destroy();
				});
			});
		}
		performUpdate() {
			this.#e || super.performUpdate();
		}
	}
	return t;
}
var T = class extends oe(S) {};
// ../web/vendor/videojs/10.8.0/deep-equal-BgDgiSiY.js
function se(e, t) {
	if (Object.is(e, t)) return !0;
	if (Array.isArray(e) || Array.isArray(t)) return Array.isArray(e) && Array.isArray(t) && e.length === t.length && e.every((e, n) => se(e, t[n]));
	if (!d(e) || !d(t)) return !1;
	let n = Object.keys(e).filter((t) => !o(e[t])), r = Object.keys(t).filter((e) => !o(t[e]));
	return n.length === r.length && n.every((n) => se(e[n], t[n]));
}
// ../web/vendor/videojs/10.8.0/i18n-BdP2ANgX.js
function ce(e, t = {}) {
	let { prefix: n = "" } = t, r = {};
	for (let [t, i] of Object.entries(e)) {
		let e = n ? `${n}.${t}` : t;
		typeof i == "object" && i && !Array.isArray(i) ? Object.assign(r, ce(i, { prefix: e })) : r[e] = i;
	}
	return r;
}
function le(e, t = {}) {
	return ce(e, t);
}
function ue(e) {
	let t = Array.isArray(e) ? e[0] : e;
	return !t || t === "en" || t.startsWith("en-");
}
var de = Symbol.for("@videojs/i18n-registry");
function fe() {
	let e = globalThis, t = e[de];
	if (t) return t;
	let n = {
		layers: /* @__PURE__ */ new Map(),
		subscribers: /* @__PURE__ */ new Set()
	};
	return e[de] = n, n;
}
function pe() {
	for (let e of fe().subscribers) e();
}
function me(e) {
	return e.trim().replaceAll("_", "-").toLowerCase();
}
function he(e) {
	let t = e.indexOf("-x-"), n = (t === -1 ? e : e.slice(0, t)).indexOf("-u-");
	return n === -1 ? e : e.slice(0, n) + (t === -1 ? "" : e.slice(t));
}
function ge(e) {
	if (e[0] !== "zh") return;
	let t = e.find((e) => e === "hant" || e === "hans");
	return t === "hant" ? "zh-tw" : t === "hans" ? "zh-cn" : void 0;
}
function E(e) {
	return he(me(e));
}
function _e(e) {
	let t = E(e);
	if (!t) return ["en"];
	let n = t.split("-").filter(Boolean), r = [];
	for (let e = n.length; e >= 1; e--) r.push(n.slice(0, e).join("-"));
	let i = ge(n), a = r.indexOf("zh");
	i && a !== -1 && r.splice(a, 0, i);
	let o = [], s = /* @__PURE__ */ new Set();
	for (let e of r) s.has(e) || (s.add(e), o.push(e));
	return s.has("en") || o.push("en"), o;
}
function ve(e) {
	let { layers: t } = fe(), n = {};
	for (let r = e.length - 1; r >= 0; r--) {
		let i = e[r], a = t.get(i);
		a && Object.assign(n, a);
	}
	return n;
}
function ye(e, t) {
	let { layers: n } = fe(), r = E(e), i = n.get(r) ?? {};
	n.set(r, {
		...i,
		...le(t)
	}), pe();
}
function be(e) {
	return ve(_e(e));
}
function xe(e) {
	let { subscribers: t } = fe();
	return t.add(e), () => {
		t.delete(e);
	};
}
// ../web/vendor/videojs/10.8.0/listen-4VrUltMW.js
function D(e, t, n, r) {
	return e.addEventListener(t, n, r), () => e.removeEventListener(t, n, r);
}
// ../web/vendor/videojs/10.8.0/noop-Ch0IHcOP.js
function O(...e) {}
// ../web/vendor/videojs/10.8.0/abort-CDkm8-HH.js
function Se(e) {
	let t = e.composedPath();
	return t.length > 0 ? t[0] : e.target;
}
function Ce(e) {
	if ("any" in AbortSignal) return AbortSignal.any(e);
	let t = new AbortController();
	for (let n of e) {
		if (n.aborted) return t.abort(n.reason), t.signal;
		n.addEventListener("abort", () => t.abort(n.reason), { signal: t.signal });
	}
	return t.signal;
}
// ../web/vendor/videojs/10.8.0/casing-CxqC0yQL.js
function we(e) {
	return e.replace(/[-_](.)/g, (e, t) => t.toUpperCase()).replace(/^(.)/, (e, t) => t.toUpperCase());
}
function Te(e) {
	return we(e).replace(/^(.)/, (e, t) => t.toLowerCase());
}
function Ee(e) {
	return e.replace(/[A-Z]/g, (e) => `-${e.toLowerCase()}`);
}
// ../web/vendor/videojs/10.8.0/style-DgHWaUcA.js
function De(e) {
	return e.startsWith("--") ? e : Ee(e);
}
function Oe(e, n) {
	for (let [r, i] of Object.entries(n)) {
		if (!t(i)) continue;
		let n = De(r);
		(e.style.getPropertyValue(n) !== i || e.style.getPropertyPriority(n)) && e.style.setProperty(n, i);
	}
}
// ../web/vendor/videojs/10.8.0/layout-N8QMB81U.js
function ke(e, t) {
	let n = e.getBoundingClientRect();
	return n.width > 0 && n.height > 0 && t.clientX >= n.left && t.clientX < n.right && t.clientY >= n.top && t.clientY < n.bottom;
}
// ../web/vendor/videojs/10.8.0/popover-BTjDaERA.js
function Ae(e) {
	try {
		e?.hidePopover?.();
	} catch {}
}
function je(e) {
	e instanceof Element && e.shadowRoot && je(e.shadowRoot);
	for (let t of e.querySelectorAll("*")) Me(t) && Ae(t), t.shadowRoot && je(t.shadowRoot);
}
function Me(e) {
	try {
		return e.matches(":popover-open");
	} catch {
		return !1;
	}
}
// ../web/vendor/videojs/10.8.0/constants-CyY9DagU.js
var Ne = Object.freeze({
	length: 0,
	start: () => 0,
	end: () => 0
});
// ../web/vendor/videojs/10.8.0/types-HOYOipK7.js
function Pe(e) {
	return s(e) ? null : e.toLowerCase() === "use-credentials" ? "use-credentials" : "anonymous";
}
var Fe = {
	HAVE_NOTHING: 0,
	HAVE_METADATA: 1,
	HAVE_CURRENT_DATA: 2,
	HAVE_FUTURE_DATA: 3,
	HAVE_ENOUGH_DATA: 4
}, k = {
	ON_DEMAND: "on-demand",
	LIVE: "live",
	UNKNOWN: "unknown"
};
// ../web/vendor/videojs/10.8.0/html-media-adapter-NDmYukmQ.js
function Ie(e) {
	return e.kind === "captions" || e.kind === "subtitles";
}
function Le(e) {
	return Array.from(e).filter(Ie).sort(Be);
}
function Re(e, t) {
	if (!u(e, ["querySelectorAll"])) return null;
	for (let n of e.querySelectorAll("track")) if (n.track === t) return n;
	return null;
}
function ze(e, t, n, r) {
	let i = e.ownerDocument.createElement("track");
	i.kind = t, n && (i.label = n), r && (i.srclang = r), e.append(i);
	let { track: a } = i;
	return a ? (a.mode = "hidden", a) : (i.remove(), e.addTextTrack(t, n, r));
}
function Be(e, t) {
	return e.kind > t.kind ? 1 : e.kind < t.kind ? -1 : 0;
}
var Ve = class extends EventTarget {
	#e = null;
	#t = /* @__PURE__ */ new Set();
	#n = k.UNKNOWN;
	get target() {
		return this.#e;
	}
	attach(e) {
		if (e && this.#e !== e) {
			this.#e = e;
			for (let t of this.#t) e.addEventListener(t, this.#r);
		}
	}
	detach() {
		if (this.#e) {
			for (let e of this.#t) this.#e.removeEventListener(e, this.#r);
			this.#e = null;
		}
	}
	destroy() {
		this.detach(), this.#t.clear();
	}
	querySelectorAll(e) {
		return this.target?.querySelectorAll(e) ?? [];
	}
	querySelector(e) {
		return this.target?.querySelector(e) ?? null;
	}
	addEventListener(e, t, n) {
		this.#t.has(e) || (this.#t.add(e), this.target?.addEventListener(e, this.#r)), super.addEventListener(e, t, n);
	}
	removeEventListener(e, t, n) {
		super.removeEventListener(e, t, n);
	}
	#r = (e) => {
		this.dispatchEvent(new e.constructor(e.type, e));
	};
	get streamType() {
		return this.target?.streamType ?? this.#n;
	}
	set streamType(e) {
		this.streamType !== e && (this.#n = e, this.target && (this.target.streamType = e), this.dispatchEvent(new Event("streamtypechange")));
	}
	get liveEdgeStart() {
		return this.target?.liveEdgeStart ?? NaN;
	}
	get targetLiveWindow() {
		return this.target?.targetLiveWindow ?? NaN;
	}
	get contentData() {
		return this.target?.contentData;
	}
	get title() {
		return this.target?.title ?? "";
	}
	set title(e) {
		this.target && (this.target.title = e);
	}
	get controls() {
		return this.target?.controls ?? !1;
	}
	set controls(e) {
		this.target && (this.target.controls = e);
	}
	get paused() {
		return this.target?.paused ?? !0;
	}
	get ended() {
		return this.target?.ended ?? !1;
	}
	get loop() {
		return this.target?.loop ?? !1;
	}
	set loop(e) {
		this.target && (this.target.loop = e);
	}
	play() {
		return this.target?.play?.() ?? Promise.reject(new DOMException("No media is attached.", "NotSupportedError"));
	}
	pause() {
		this.target?.pause?.();
	}
	get autoplay() {
		return this.target?.autoplay ?? !1;
	}
	set autoplay(e) {
		this.target && (this.target.autoplay = e);
	}
	get currentTime() {
		return this.target?.currentTime ?? 0;
	}
	set currentTime(e) {
		this.target && (this.target.currentTime = e);
	}
	get duration() {
		return this.target?.duration ?? NaN;
	}
	get seeking() {
		return this.target?.seeking ?? !1;
	}
	get src() {
		return this.target?.src ?? "";
	}
	set src(e) {
		this.target && (this.target.src = e);
	}
	get currentSrc() {
		return this.target?.currentSrc ?? "";
	}
	get readyState() {
		return this.target?.readyState ?? 0;
	}
	get preload() {
		return this.target?.preload ?? "metadata";
	}
	set preload(e) {
		this.target && (this.target.preload = e);
	}
	get crossOrigin() {
		return this.target?.crossOrigin ?? null;
	}
	set crossOrigin(e) {
		this.target && (this.target.crossOrigin = e);
	}
	load() {
		return this.target?.load?.();
	}
	canPlayType(e) {
		return this.target?.canPlayType?.(e) ?? "";
	}
	get volume() {
		return this.target?.volume ?? 1;
	}
	set volume(e) {
		this.target && (this.target.volume = e);
	}
	get muted() {
		return this.target?.muted ?? !1;
	}
	set muted(e) {
		this.target && (this.target.muted = e);
	}
	get defaultMuted() {
		return this.target?.defaultMuted ?? !1;
	}
	set defaultMuted(e) {
		this.target && (this.target.defaultMuted = e);
	}
	get playbackRate() {
		return this.target?.playbackRate ?? 1;
	}
	set playbackRate(e) {
		this.target && (this.target.playbackRate = e);
	}
	get playbackRateRange() {
		return this.target?.playbackRateRange;
	}
	get defaultPlaybackRate() {
		return this.target?.defaultPlaybackRate ?? 1;
	}
	set defaultPlaybackRate(e) {
		this.target && (this.target.defaultPlaybackRate = e);
	}
	get buffered() {
		return this.target?.buffered;
	}
	get seekable() {
		return this.target?.seekable;
	}
	get played() {
		return this.target?.played ?? Ne;
	}
	get error() {
		return this.target?.error ?? null;
	}
	get textTracks() {
		return this.target?.textTracks;
	}
	addTextTrack(e, t, n) {
		return this.target?.addTextTrack?.(e, t, n);
	}
	removeTextTrack(e) {
		let t = this.target;
		t && (!y(t) && t.removeTextTrack ? t.removeTextTrack(e) : Re(t, e)?.remove());
	}
	get remote() {
		return this.target?.remote;
	}
	get disableRemotePlayback() {
		return this.target?.disableRemotePlayback ?? !1;
	}
	set disableRemotePlayback(e) {
		this.target && (this.target.disableRemotePlayback = e);
	}
};
// ../web/vendor/videojs/10.8.0/webkit-DljEkldb.js
function He() {
	return "WebKitPlaybackTargetAvailabilityEvent" in globalThis;
}
function Ue(e) {
	return He() && "webkitCurrentPlaybackTargetIsWireless" in e;
}
// ../web/vendor/videojs/10.8.0/media-target-DGUHt-28.js
var We = Symbol.for("@videojs/media/registered");
function A(e) {
	return e?.[We] ?? e;
}
function Ge(e) {
	if (e = A(e), e instanceof HTMLMediaElement) return "browser";
	if (!l(e)) return;
	let n = "adapter" in e && l(e.adapter) ? e.adapter : e, r = n.engineName;
	if (t(r)) return r;
	let i = n.constructor?.engineName;
	return t(i) ? i : void 0;
}
function Ke(e) {
	if (e = A(e), e instanceof HTMLMediaElement) return e;
	let t = l(e) ? e.target : null;
	return t instanceof HTMLMediaElement ? t : null;
}
// ../web/vendor/videojs/10.8.0/predicate-DVMcD1BP.js
function qe(e) {
	return e.readyState >= Fe.HAVE_METADATA;
}
function Je(e) {
	if (Number.isFinite(e.duration) && e.duration > 0) return e.duration;
	let t = e.seekable.at(-1)?.[1];
	return t === void 0 || !Number.isFinite(t) || t <= 0 ? 0 : t;
}
function Ye(e) {
	return Je(e) > 0;
}
function Xe(e) {
	return !!e && !e.paused && !e.ended && !e.waiting;
}
function Ze(e) {
	return l(e) && r(e.autoplay);
}
function j(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.paused) && !o(t.ended) && i(t.pause);
}
function M(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.currentTime) && !o(t.duration) && !o(t.seeking);
}
function N(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.src) && !o(t.currentSrc) && !o(t.readyState) && i(t.load);
}
function Qe(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.volume) && !o(t.muted);
}
function $e(e) {
	return l(e) ? !o(e.muted) : !1;
}
function et(e) {
	return l(e) ? !o(e.playbackRate) : !1;
}
function tt(e) {
	return l(e) ? i(e.requestPictureInPicture) : !1;
}
function nt(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.buffered) && !o(t.seekable);
}
function rt(e) {
	return l(e) ? !o(e.error) : !1;
}
function it(e) {
	return l(e) ? !o(e.textTracks) : !1;
}
function at(e) {
	return l(e) ? !o(e.videoRenditions) : !1;
}
function ot(e) {
	return l(e) ? !o(e.audioTracks) : !1;
}
function st(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.videoWidth) && !o(t.videoHeight);
}
function ct(e) {
	return l(e) ? l(e.remote) : !1;
}
function lt(e) {
	return l(e) ? !o(e.streamType) : !1;
}
function ut(e) {
	return l(e) ? !o(e.contentData) : !1;
}
function dt(e) {
	if (!l(e)) return !1;
	let t = e;
	return !o(t.liveEdgeStart) && !o(t.targetLiveWindow);
}
function ft(e) {
	return l(e) && "querySelectorAll" in e && i(e.querySelectorAll);
}
// ../web/vendor/videojs/10.8.0/interaction-lock-DKc9gO7E.js
var pt = /* @__PURE__ */ new WeakMap();
function mt(e) {
	return (pt.get(e) ?? 0) > 0;
}
// ../web/vendor/videojs/10.8.0/number-CWlYxwN1.js
function P(e, t, n) {
	return Math.max(t, Math.min(n, e));
}
function ht(e, t, n) {
	let r = n - t;
	return !Number.isFinite(r) || r <= 0 ? 0 : P((e - t) / r * 100, 0, 100);
}
function gt(e, t, n) {
	let r = Math.round((e - n) / t) * t + n, i = `${t}`.indexOf(".");
	return i === -1 ? r : Number(r.toFixed(`${t}`.length - i - 1));
}
var _t = [
	"textarea",
	"select",
	"input:not([type])",
	...[
		"text",
		"search",
		"url",
		"tel",
		"email",
		"password",
		"number"
	].map((e) => `input[type="${e}"]`),
	"[contenteditable]:not([contenteditable=\"false\"])"
].join(",");
function vt(e) {
	return e.matches(_t);
}
function yt(e) {
	let t = Se(e);
	return t instanceof Element && vt(t);
}
var bt = /* @__PURE__ */ new Set([" ", "Enter"]);
function xt(e) {
	if (!bt.has(e.key)) return !1;
	let t = Se(e);
	return t instanceof Element && t.matches("button,a[href],[role=\"slider\"],[role=\"button\"]");
}
function St(e) {
	let t = [];
	for (let n = 0; n < e.length; n++) t.push([e.start(n), e.end(n)]);
	return t;
}
function F(e, t, n, r) {
	return e.addEventListener(t, n, r), () => e.removeEventListener(t, n);
}
function Ct(e, t, n) {
	return new Promise((r, i) => {
		let a = n?.signal;
		if (a?.aborted) {
			i(a.reason ?? "Aborted");
			return;
		}
		let o = () => {
			e.removeEventListener(t, s), i(a?.reason ?? "Aborted");
		}, s = (n) => {
			e.removeEventListener(t, s), a?.removeEventListener("abort", o), r(n);
		};
		a?.addEventListener("abort", o, { once: !0 }), e.addEventListener(t, s);
	});
}
var wt = class {
	#e;
	#t = /* @__PURE__ */ new Map();
	get base() {
		return (this.#e ??= new AbortController()).signal;
	}
	clear() {
		for (let e of this.#t.values()) e.abort();
		this.#t.clear();
	}
	reset() {
		this.clear(), this.#e?.abort(), this.#e = void 0;
	}
	supersede(e) {
		this.#t.get(e)?.abort();
		let t = new AbortController();
		return this.#t.set(e, t), Ce([this.base, t.signal]);
	}
}, Tt = class extends Error {
	code;
	cause;
	constructor(e, t) {
		super(t?.message ?? e), this.name = "StoreError", this.code = e, this.cause = t?.cause;
	}
};
function Et() {
	throw new Tt("NO_TARGET");
}
function Dt() {
	throw new Tt("DESTROYED");
}
function Ot() {
	function e(e) {
		let t = Object.values(e.config ?? {}).map((e) => e.state);
		return {
			...e,
			...t.length > 0 ? { preserve: t } : {}
		};
	}
	return e;
}
var I = Ot();
function kt(e) {
	let t = e.map((e) => e.config ?? {});
	return Object.assign({}, ...t);
}
function At(e, t, n) {
	let r = e[t.action];
	if (typeof r != "function") throw TypeError(`Missing config action "${String(t.action)}"`);
	r(n);
}
var L = Ot(), jt = /* @__PURE__ */ new WeakMap();
function Mt(e) {
	return jt.get(e);
}
function Nt(e) {
	let t = e;
	if (l(t.remote) && "state" in t.remote && "prompt" in t.remote) return t.remote;
}
function Pt(e) {
	return Nt(e)?.state === "connected";
}
function Ft(e) {
	return Nt(e)?.state === "connecting";
}
async function It(e) {
	let t = Nt(e);
	if (!t) throw new DOMException("Remote playback not supported", "NotSupportedError");
	return t.prompt();
}
var Lt = /* @__PURE__ */ new WeakMap(), Rt = L({
	name: "controls",
	state: ({ get: e, set: t }) => {
		let n = zt(() => (t({ controlsVisible: !0 }), () => {}), (n) => {
			let r = n ?? !e().userActive;
			return t({
				userActive: r,
				controlsVisible: r
			}), r;
		});
		return Lt.set(n.requestControlsLock, n), {
			userActive: !0,
			controlsVisible: !0,
			requestControlsLock: n.requestControlsLock,
			toggleControls: n.toggleControls
		};
	},
	attach({ target: e, signal: t, get: n, set: r }) {
		let { media: i, container: o } = e;
		if (!j(i) || a(o)) return;
		let s, c = 0, l = (e) => c > 0 || e || i.paused || Pt(i) || Ft(i);
		function u() {
			clearTimeout(s), s = void 0;
		}
		function d() {
			u(), !(c > 0) && (s = setTimeout(p, 2e3));
		}
		function f() {
			n().userActive || r({
				userActive: !0,
				controlsVisible: !0
			}), d();
		}
		function p() {
			u(), r({
				userActive: !1,
				controlsVisible: l(!1)
			});
		}
		function m() {
			c++, u(), n().controlsVisible || r({ controlsVisible: !0 });
			let e = !1;
			return () => {
				e || t.aborted || (e = !0, c--, c === 0 && f());
			};
		}
		function h(e) {
			return e ?? !n().controlsVisible ? f() : p(), n().controlsVisible;
		}
		let g = Lt.get(n().requestControlsLock);
		g.setDelegates(m, h);
		let _ = 0, v = 0, y = () => v > 0 && Date.now() - v < 500, b = 0, x = () => b > 0 && Date.now() - b < 100;
		function ee(e) {
			_ = Date.now(), e.pointerType === "touch" && (v = _);
		}
		function S(e) {
			if (e.pointerType === "touch" && (v = Date.now()), e.pointerType === "touch" && Date.now() - _ < 250) {
				if (Mt(o)?.claimsTap(e, "toggleControls")) return;
				let t = [A(i), o].includes(e.target);
				n().controlsVisible && t ? p() : f();
			} else f();
		}
		let C = () => {
			let { userActive: e } = n();
			r({ controlsVisible: l(e) }), !i.paused && e && d();
		};
		function te(e) {
			e.pointerType === "touch" ? n().userActive && d() : f();
		}
		if (D(o, "pointermove", te, { signal: t }), D(o, "pointerdown", ee, { signal: t }), D(o, "pointerup", S, { signal: t }), D(o, "lostpointercapture", () => {
			b = Date.now();
		}, { signal: t }), D(o, "keydown", f, { signal: t }), D(o, "keyup", f, { signal: t }), D(o, "focusin", () => {
			y() || f();
		}, { signal: t }), D(o, "mouseleave", (e) => {
			y() || x() && e instanceof MouseEvent && ke(o, e) || p();
		}, { signal: t }), D(i, "play", C, { signal: t }), D(i, "pause", C, { signal: t }), D(i, "ended", C, { signal: t }), ct(i)) {
			let e = () => {
				let { userActive: e } = n();
				r({ controlsVisible: l(e) });
			};
			D(i.remote, "connect", e, { signal: t }), D(i.remote, "connecting", e, { signal: t }), D(i.remote, "disconnect", e, { signal: t });
		}
		t.addEventListener("abort", () => {
			g.reset(), c = 0, u();
		}, { once: !0 }), d();
	}
});
function zt(e, t) {
	let n = e, r = t, i = /* @__PURE__ */ new Set(), a = {
		requestControlsLock: () => {
			let e = { release: n() }, t = !1;
			return i.add(e), () => {
				t || (t = !0, i.delete(e), e.release());
			};
		},
		toggleControls: (e) => r(e),
		setDelegates(e, t) {
			if (e !== n) {
				n = e;
				for (let t of i) t.release(), t.release = e();
			}
			r = t;
		},
		reset() {
			a.setDelegates(e, t);
		}
	};
	return a;
}
function Bt() {
	let e = document;
	return e.fullscreenEnabled || e.webkitFullscreenEnabled ? !0 : i(document.createElement("video").webkitSetPresentationMode);
}
function Vt() {
	let e = document;
	return e.fullscreenElement ?? e.webkitFullscreenElement ?? null;
}
function Ht(e) {
	if (!(e instanceof Element)) return !1;
	try {
		return e.matches(":fullscreen");
	} catch {
		return !1;
	}
}
function Ut(e, t) {
	if (t.webkitPresentationMode === "fullscreen") return !0;
	let n = Vt();
	return n && (n === e || n === A(t)) || Ht(e) || Ht(t) ? !0 : t.isFullscreen ?? !1;
}
async function Wt(e, t) {
	let n = document;
	if (e && (n.fullscreenEnabled || n.webkitFullscreenEnabled)) {
		let t = e;
		if (je(e), i(t.requestFullscreen)) return t.requestFullscreen();
		if (i(t.webkitRequestFullscreen)) return t.webkitRequestFullscreen();
	}
	let r = t;
	if (i(r.webkitSetPresentationMode)) {
		r.webkitSetPresentationMode("fullscreen");
		return;
	}
	let a = t;
	if (i(a.requestFullscreen)) return a.requestFullscreen();
}
async function Gt(e) {
	let t = document, n = e;
	if (n.webkitPresentationMode === "fullscreen" && i(n.webkitSetPresentationMode)) {
		n.webkitSetPresentationMode("inline");
		return;
	}
	if (i(t.exitFullscreen)) return t.exitFullscreen();
	if (i(t.webkitExitFullscreen)) return t.webkitExitFullscreen();
	let r = e;
	if (i(r.exitFullscreen)) return r.exitFullscreen();
}
function Kt() {
	if (document.pictureInPictureEnabled) {
		let e = /.*Version\/.*Safari\/.*/.test(navigator.userAgent), t = typeof matchMedia == "function" && matchMedia("(display-mode: standalone)").matches;
		return !e || !t;
	}
	return i(document.createElement("video").webkitSetPresentationMode);
}
function qt(e) {
	return i(e.webkitSetPresentationMode) ? !0 : tt(e);
}
function Jt(e) {
	return e.webkitPresentationMode === "picture-in-picture" || document.pictureInPictureElement === A(e) ? !0 : e.isPictureInPicture ?? !1;
}
async function Yt(e) {
	let t = e;
	if (i(t.webkitSetPresentationMode)) {
		t.webkitSetPresentationMode("picture-in-picture");
		return;
	}
	let n = e;
	if (i(n.requestPictureInPicture)) return n.requestPictureInPicture();
}
async function Xt(e) {
	let t = e;
	if (t.webkitPresentationMode === "picture-in-picture" && i(t.webkitSetPresentationMode)) {
		t.webkitSetPresentationMode("inline");
		return;
	}
	if (i(document.exitPictureInPicture)) return document.exitPictureInPicture();
	let n = e;
	if (i(n.exitPictureInPicture)) return n.exitPictureInPicture();
}
var Zt = L({
	name: "fullscreen",
	state: ({ target: e }) => ({
		isFullscreen: !1,
		fullscreenAvailability: "unavailable",
		async requestFullscreen() {
			let { media: t, container: n } = e();
			return Jt(t) && await Xt(t), Wt(n, t);
		},
		async exitFullscreen() {
			let { media: t } = e();
			return Gt(t);
		}
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r, container: i } = e;
		n({ fullscreenAvailability: Bt() ? "available" : "unsupported" });
		let a = () => n({ isFullscreen: Ut(i, r) });
		a(), D(document, "fullscreenchange", a, { signal: t }), D(document, "webkitfullscreenchange", a, { signal: t }), "webkitPresentationMode" in r && D(r, "webkitpresentationmodechanged", a, { signal: t });
	}
}), Qt = L({
	name: "pip",
	state: ({ target: e }) => ({
		isPictureInPicture: !1,
		pictureInPictureAvailability: "unavailable",
		async requestPictureInPicture() {
			let { media: t, container: n } = e();
			if (qt(t)) {
				if (!N(t) || !qe(t)) throw new DOMException("The media has no video data yet.", "InvalidStateError");
				return Ut(n, t) && await Gt(t), Yt(t);
			}
		},
		async exitPictureInPicture() {
			let { media: t } = e();
			return Xt(t);
		}
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e, i = Kt() && qt(r), a = () => n({
			isPictureInPicture: Jt(r),
			pictureInPictureAvailability: i ? N(r) && qe(r) ? "available" : "unavailable" : "unsupported"
		});
		a(), D(r, "enterpictureinpicture", a, { signal: t }), D(r, "leavepictureinpicture", a, { signal: t }), D(r, "loadstart", a, { signal: t }), D(r, "loadedmetadata", a, { signal: t }), D(r, "emptied", a, { signal: t }), "webkitPresentationMode" in r && D(r, "webkitpresentationmodechanged", a, { signal: t });
	}
}), $t = L({
	name: "remotePlayback",
	state: ({ target: e }) => ({
		remotePlaybackState: "disconnected",
		remotePlaybackAvailability: "unsupported",
		async promptRemotePlayback() {
			let { media: t, container: n } = e();
			return Pt(t) ? It(t) : (Ut(n, t) && await Gt(t), await It(t));
		}
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e;
		if (!ct(r) || r.disableRemotePlayback === !0) return;
		if (Ue(r)) {
			let e = () => {
				n({ remotePlaybackState: r.webkitCurrentPlaybackTargetIsWireless ? "connected" : "disconnected" });
			};
			D(r, "webkitplaybacktargetavailabilitychanged", (e) => {
				let { availability: t } = e;
				n({ remotePlaybackAvailability: t === "available" ? "available" : "unavailable" });
			}, { signal: t }), D(r, "webkitcurrentplaybacktargetiswirelesschanged", e, { signal: t }), e();
			return;
		}
		let i = () => n({ remotePlaybackState: r.remote.state });
		i(), D(r.remote, "connect", i, { signal: t }), D(r.remote, "connecting", i, { signal: t }), D(r.remote, "disconnect", i, { signal: t }), r.remote.watchAvailability((e) => {
			n({ remotePlaybackAvailability: e ? "available" : "unavailable" });
		}).catch(() => {
			n({ remotePlaybackAvailability: "unsupported" });
		}), t.addEventListener("abort", () => {
			r.remote?.cancelWatchAvailability?.()?.catch(O);
		});
	}
});
function en(e, t) {
	return e.id || String(t);
}
function tn(e, t) {
	return {
		id: en(e, t),
		...e.kind !== void 0 && { kind: e.kind },
		label: e.label,
		language: e.language,
		enabled: e.enabled
	};
}
var nn = I({
	name: "audioTrack",
	state: ({ target: e }) => ({
		audioTrackList: [],
		selectAudioTrack(t) {
			let { media: n } = e();
			if (!ot(n)) return;
			let r = [...n.audioTracks], i = r.find((e, n) => en(e, n) === t);
			if (i) for (let e of r) e.enabled = e === i;
		}
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e, i = null, a = null, o = () => ot(r) ? r.audioTracks : null, s = (e = o()) => {
			n({ audioTrackList: e ? [...e].map(tn) : [] });
		}, c = () => {
			let e = o();
			e === i ? s(e) : (a?.abort(), a = new AbortController(), i = e, i && (F(i, "addtrack", () => s(i), { signal: a.signal }), F(i, "removetrack", () => s(i), { signal: a.signal }), F(i, "change", () => s(i), { signal: a.signal })), s(i));
		};
		c(), F(r, "loadstart", c, { signal: t }), t.addEventListener("abort", () => a?.abort(), { once: !0 });
	}
}), rn = I({
	name: "buffer",
	state: () => ({
		buffered: [],
		seekable: []
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e;
		if (!nt(r)) return;
		let i = () => n({
			buffered: St(r.buffered),
			seekable: St(r.seekable)
		});
		i(), F(r, "loadedmetadata", i, { signal: t }), F(r, "durationchange", i, { signal: t }), F(r, "progress", i, { signal: t }), F(r, "emptied", i, { signal: t });
	}
}), an = I({
	name: "error",
	state: ({ set: e }) => ({
		error: null,
		dismissError() {
			e({ error: null });
		}
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e;
		if (!rt(r)) return;
		let i = () => n({ error: r.error });
		i(), F(r, "error", i, { signal: t }), F(r, "emptied", () => n({ error: null }), { signal: t });
	}
}), on = I({
	name: "live",
	state: () => ({
		liveEdgeStart: NaN,
		targetLiveWindow: NaN
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e;
		if (!dt(r)) return;
		let i = () => n({
			liveEdgeStart: r.liveEdgeStart,
			targetLiveWindow: r.targetLiveWindow
		});
		i(), F(r, "targetlivewindowchange", i, { signal: t }), F(r, "streamtypechange", i, { signal: t }), F(r, "loadedmetadata", i, { signal: t }), F(r, "canplay", i, { signal: t }), F(r, "progress", i, { signal: t }), F(r, "durationchange", i, { signal: t }), F(r, "timeupdate", i, { signal: t }), F(r, "emptied", i, { signal: t });
	}
}), sn = Symbol("@videojs/media-title"), cn = Symbol("@videojs/media-poster"), ln = Symbol("@videojs/user-title"), un = Symbol("@videojs/set-user-title"), dn = Symbol("@videojs/user-poster"), fn = Symbol("@videojs/set-user-poster"), pn = I({
	name: "metadata",
	config: {
		title: {
			action: un,
			state: ln,
			html: { attribute: "content-title" }
		},
		poster: {
			action: fn,
			state: dn
		}
	},
	state: ({ set: e }) => ({
		[sn]: void 0,
		[ln]: void 0,
		[un]: (t) => e({ [ln]: t }),
		[cn]: void 0,
		[dn]: void 0,
		[fn]: (t) => e({ [dn]: t })
	}),
	derived: {
		title: ({ get: e }) => e()[ln] ?? e()[sn] ?? "",
		poster: ({ get: e }) => e()[dn] ?? e()[cn] ?? ""
	},
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e, i = () => {
			let e = ut(r) ? r.contentData : void 0;
			n({
				[sn]: e?.title,
				[cn]: e?.poster
			});
		}, a = () => {
			i(), ut(r) && F(r, "contentdatachange", i, { signal: t });
		};
		a(), F(r, "loadstart", a, { signal: t });
	}
}), mn = {
	min: .0625,
	max: 16
};
function hn(e) {
	return e?.playbackRateRange ?? mn;
}
function gn(e) {
	let n = t(e) ? e.trim().split(/\s+/).map(Number) : e ?? [], r = [...new Set(n.filter((e) => Number.isFinite(e) && e > 0))];
	return r.length > 0 ? r : void 0;
}
function _n(e, { min: t, max: n }) {
	return e.filter((e) => e >= t && e <= n);
}
function vn(e) {
	return Math.round(e * 1e5) / 1e5;
}
var yn = [
	.5,
	.75,
	1,
	1.25,
	1.5,
	1.75,
	2
], bn = Symbol("@videojs/default-playback-rates"), xn = Symbol("@videojs/set-default-playback-rates"), Sn = Symbol("@videojs/playback-rate-range");
function Cn(e, t) {
	let n = _n(e, t);
	if (n.length > 0) return n;
	let r = _n(yn, t);
	return r.length > 0 ? r : [P(1, t.min, t.max)];
}
var wn = I({
	name: "playbackRate",
	config: { defaultPlaybackRates: {
		action: xn,
		state: bn
	} },
	state: ({ target: e, get: t, set: n }) => ({
		[bn]: yn,
		[xn]: (e) => {
			let t = gn(e) ?? yn;
			n({ [bn]: t });
		},
		[Sn]: mn,
		playbackRate: 1,
		playbackRateAvailability: "unavailable",
		setPlaybackRate(t) {
			let { media: n } = e();
			if (!et(n)) return;
			let { min: r, max: i } = hn(n);
			n.playbackRate = P(t, r, i);
		}
	}),
	derived: { playbackRates: ({ get: e }) => Cn(e()[bn], e()[Sn]) },
	attach({ target: e, signal: t, get: n, set: r }) {
		let { media: i } = e, a = () => {
			let e = hn(i), t = n()[Sn];
			(e.min !== t.min || e.max !== t.max) && r({ [Sn]: e });
		};
		if (a(), F(i, "loadstart", a, { signal: t }), !et(i)) {
			r({
				playbackRate: 1,
				playbackRateAvailability: "unsupported"
			});
			return;
		}
		let o = () => r({ playbackRate: vn(i.playbackRate) });
		r({ playbackRateAvailability: "available" }), o(), F(i, "ratechange", o, { signal: t });
	}
}), Tn = I({
	name: "playback",
	state: ({ target: e, set: t }) => ({
		paused: !0,
		ended: !1,
		started: !1,
		waiting: !1,
		autoplay: !1,
		autoplaying: !1,
		play() {
			let { media: n } = e(), r = n.play();
			return j(n) && !n.paused && t({
				paused: !1,
				ended: !1,
				started: !0
			}), r;
		},
		pause() {
			let { media: n } = e();
			j(n) && (n.pause(), t({
				paused: n.paused,
				autoplaying: !1
			}));
		}
	}),
	attach({ target: e, signal: t, get: n, set: r }) {
		let { media: i } = e;
		if (!j(i) || !M(i) || !N(i)) return;
		let a = () => Ze(i) && i.autoplay, o, s = () => {
			o !== void 0 && cancelAnimationFrame(o), o = void 0;
		}, c = () => {
			s();
			let e = a() && !!(i.currentSrc || i.src) && i.paused && !i.ended && i.currentTime === 0 && i.readyState < Fe.HAVE_ENOUGH_DATA;
			r({
				autoplay: a(),
				autoplaying: e
			});
		}, l = () => {
			n().autoplaying && r({ autoplaying: !1 });
		}, u = () => {
			n().autoplaying && (s(), o = requestAnimationFrame(() => {
				o = requestAnimationFrame(() => {
					o = void 0, i.paused && l();
				});
			}));
		};
		t.addEventListener("abort", s);
		let d = null, f = () => {
			let e = i.readyState < Fe.HAVE_FUTURE_DATA && !i.paused;
			e ? d ??= i.currentTime : d = null;
			let t = !i.paused || i.currentTime > 0;
			r({
				paused: i.paused,
				ended: i.ended,
				started: t,
				waiting: e && d === i.currentTime,
				autoplay: a(),
				autoplaying: n().autoplaying && !t && !i.ended
			});
		}, p = () => {
			d = i.currentTime, f();
		};
		c(), f(), F(i, "emptied", c, { signal: t }), F(i, "loadstart", c, { signal: t }), F(i, "canplaythrough", u, { signal: t }), F(i, "pause", l, { signal: t }), F(i, "error", l, { signal: t }), F(i, "emptied", p, { signal: t }), F(i, "play", p, { signal: t }), F(i, "pause", f, { signal: t }), F(i, "ended", f, { signal: t }), F(i, "playing", f, { signal: t }), F(i, "waiting", p, { signal: t }), F(i, "seeking", p, { signal: t }), F(i, "seeked", f, { signal: t }), F(i, "canplay", f, { signal: t }), F(i, "timeupdate", f, { signal: t });
	}
});
function En(e, t) {
	return e.id || String(t);
}
function Dn(e, t) {
	return {
		id: En(e, t),
		...e.width !== void 0 && { width: e.width },
		...e.height !== void 0 && { height: e.height },
		...e.bitrate !== void 0 && { bitrate: e.bitrate },
		...e.frameRate !== void 0 && { frameRate: e.frameRate },
		...e.codec !== void 0 && { codec: e.codec },
		selected: e.selected
	};
}
function On(e) {
	return e.width && e.height ? Math.min(e.width, e.height) : e.height ?? e.width;
}
var kn = I({
	name: "quality",
	state: ({ target: e }) => ({
		videoRenditionList: [],
		activeVideoRendition: null,
		selectVideoRendition(t) {
			let { media: n } = e();
			if (!at(n)) return;
			if (t === "auto") {
				n.videoRenditions.selectedIndex = -1;
				return;
			}
			let r = [...n.videoRenditions].findIndex((e, n) => En(e, n) === t);
			r !== -1 && (n.videoRenditions.selectedIndex = r);
		}
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e, i = null, a = null, o = () => at(r) ? r.videoRenditions : null, s = (e) => {
			if (!e) return null;
			let t = [...e], n = t.find((e) => e.active);
			if (n) return n;
			if (!st(r) || !r.videoWidth && !r.videoHeight) return null;
			let i = On({
				width: r.videoWidth || void 0,
				height: r.videoHeight || void 0
			}), a = t.filter((e) => On(e) === i);
			return a.length === 1 ? a[0] : null;
		}, c = (e = o()) => {
			let t = e ? [...e] : [], r = s(e);
			n({
				videoRenditionList: t.map(Dn),
				activeVideoRendition: r ? Dn(r, t.indexOf(r)) : null
			});
		}, l = () => {
			let e = o();
			e === i ? c(e) : (a?.abort(), a = new AbortController(), i = e, i && (F(i, "addrendition", () => c(i), { signal: a.signal }), F(i, "removerendition", () => c(i), { signal: a.signal }), F(i, "change", () => c(i), { signal: a.signal }), F(i, "activechange", () => c(i), { signal: a.signal })), c(i));
		};
		l(), F(r, "loadstart", l, { signal: t }), F(r, "resize", () => c(i), { signal: t }), t.addEventListener("abort", () => a?.abort(), { once: !0 });
	}
}), An = I({
	name: "source",
	state: () => ({
		currentSrc: "",
		canPlay: !1
	}),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e;
		if (!N(r)) return;
		let i = () => n({
			currentSrc: r.currentSrc,
			canPlay: r.readyState >= Fe.HAVE_FUTURE_DATA
		});
		i(), F(r, "canplay", i, { signal: t }), F(r, "canplaythrough", i, { signal: t }), F(r, "loadstart", i, { signal: t }), F(r, "emptied", i, { signal: t });
	}
}), jn = I({
	name: "streamType",
	state: () => ({ streamType: k.UNKNOWN }),
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e;
		if (lt(r)) {
			let e = () => n({ streamType: r.streamType });
			e(), F(r, "streamtypechange", e, { signal: t });
			return;
		}
		if (!M(r)) return;
		let i = () => {
			let { duration: e } = r;
			return e === 1 / 0 ? k.LIVE : Number.isFinite(e) && e > 0 ? k.ON_DEMAND : k.UNKNOWN;
		}, a = () => n({ streamType: i() });
		a(), F(r, "durationchange", a, { signal: t }), F(r, "loadedmetadata", a, { signal: t }), F(r, "emptied", a, { signal: t }), nt(r) && F(r, "progress", a, { signal: t });
	}
});
function Mn(e) {
	let t = requestAnimationFrame(e);
	return () => cancelAnimationFrame(t);
}
function Nn() {
	return globalThis.document?.hidden === !0;
}
var Pn = { seek: Symbol.for("@videojs/seek") }, Fn = I({
	name: "time",
	state: ({ target: e, signals: t, set: n }) => ({
		currentTime: 0,
		duration: 0,
		seeking: !1,
		async seek(r) {
			let { media: i } = e(), a = t.supersede(Pn.seek);
			if (!M(i) || !N(i)) return 0;
			if (F(i, "emptied", () => t.supersede(Pn.seek), { signal: a }), !qe(i) && !await Ct(i, "loadedmetadata", { signal: a }).catch(() => !1)) return i.currentTime;
			let o = Math.max(0, Math.min(r, i.duration || 1 / 0));
			return n({
				currentTime: o,
				seeking: !0
			}), i.currentTime = o, await Ct(i, "seeked", { signal: a }).catch(O), i.currentTime;
		}
	}),
	attach({ target: e, signal: t, set: n, get: r }) {
		let { media: i } = e;
		if (!M(i)) return;
		let a = () => {
			let { duration: e } = i;
			if (e === 1 / 0 && nt(i)) {
				let { seekable: e } = i;
				return e.length > 0 ? e.end(e.length - 1) : 0;
			}
			return Number.isFinite(e) ? e : 0;
		}, o = () => n({
			currentTime: i.currentTime,
			duration: a(),
			seeking: i.seeking
		}), s = () => {
			r().seeking || o();
		}, c, l = () => {
			c?.(), c = void 0;
		}, u = () => {
			if (!j(i) || i.paused || i.ended) {
				l();
				return;
			}
			let e = r(), t = i.currentTime;
			!e.seeking && t !== e.currentTime && n({ currentTime: t }), c = Mn(u);
		}, d = () => {
			!c && j(i) && !i.paused && !i.ended && (c = Mn(u));
		}, f = () => {
			l(), s();
		};
		o(), d(), t.addEventListener("abort", l, { once: !0 }), F(i, "play", d, { signal: t }), F(i, "playing", d, { signal: t }), F(i, "pause", f, { signal: t }), F(i, "ended", f, { signal: t }), F(i, "timeupdate", () => {
			(!c || Nn()) && s();
		}, { signal: t }), F(i, "durationchange", o, { signal: t }), F(i, "seeking", o, { signal: t }), F(i, "seeked", o, { signal: t }), F(i, "loadedmetadata", o, { signal: t }), F(i, "emptied", () => {
			l(), o();
		}, { signal: t }), F(i, "progress", s, { signal: t });
	}
});
function R(e) {
	return e;
}
var In = R(nn), Ln = R(rn), Rn = R(an), zn = R(on), Bn = R(Tn), Vn = R(kn), Hn = R(An), Un = R(jn), Wn = R(Fn), Gn = R(pn), Kn = R(wn);
function qn(e, n) {
	if (i(n)) return n(e);
	let { kind: r, label: a, language: s } = n;
	return !(!o(r) && !(t(r) ? r === e.kind : r.includes(e.kind)) || !o(a) && a !== e.label || !o(s) && s !== e.language);
}
function Jn(e, t) {
	let n = e.endTime > e.startTime ? e.endTime : e.startTime + 1;
	return t >= e.startTime && t < n;
}
function Yn(e, t, n = NaN) {
	if (!Number.isFinite(t)) return [];
	let r = Number.isFinite(n) && n < t;
	return e.filter((e) => Jn(e, t) || r && e.startTime > n && e.startTime <= t);
}
var z = Symbol("@videojs/app-text-tracks"), Xn = Symbol("@videojs/app-text-tracks-change");
function Zn(e) {
	return e[z] ?? [];
}
function Qn(e, t, n) {
	let r = e[Xn];
	if (!r) return;
	let i = r.subscribe(t);
	n.addEventListener("abort", i, { once: !0 });
}
var $n = /* @__PURE__ */ new WeakMap();
function er(e, t) {
	t ? $n.set(e, t) : $n.delete(e);
}
function tr(e) {
	return $n.get(e);
}
function nr(e, t = {}) {
	if (!e) return [];
	let { kind: n, duration: r } = t, i = ir(r), a = Array.from(e), o = dr(a);
	return a.map((e) => ur(e, n, i, o));
}
function rr(e, t, n = {}) {
	let r = ir(n.duration), i = 0;
	for (let a of e ?? []) if (a !== t[i++] || !or(ar.get(a), a, n.kind, r)) return !1;
	return i === t.length;
}
function ir(e = NaN) {
	return Number.isFinite(e) && e > 0 ? e : 1 / 0;
}
var ar = /* @__PURE__ */ new WeakMap();
function or(e, t, n, r) {
	return e ? e.kind === n && e.id === t.id && e.data === ("value" in t ? t.value : void 0) && e.cue.startTime === t.startTime && e.cue.endTime === Math.min(t.endTime, r) && e.cue.text === sr(t) && e.cue.type === lr(t) : !1;
}
function sr(e) {
	return "text" in e && t(e.text) ? e.text : "";
}
var cr = /* @__PURE__ */ new Map([["https://aomedia.org/emsg/ID3", "org.id3"]]);
function lr(e) {
	if (!("value" in e) || o(e.value)) return;
	let n = "type" in e && t(e.type) && e.type ? e.type : void 0;
	return n && (cr.get(n) ?? n);
}
function ur(e, t, n, r) {
	let i = r(e), a = ar.get(e);
	if (or(a, e, t, n) && a.cue.id === i) return a.cue;
	let s = sr(e), c = "value" in e ? e.value : void 0, l = lr(e), u = {
		id: i,
		startTime: e.startTime,
		endTime: Math.min(e.endTime, n),
		text: s
	};
	if (!o(c)) u.value = c, l && (u.type = l);
	else if (t === "metadata") {
		let e = fr(s);
		o(e) || (u.value = e);
	}
	return ar.set(e, {
		kind: t,
		id: e.id,
		data: c,
		cue: u
	}), u;
}
function dr(e) {
	let t = /* @__PURE__ */ new Set(), n = /* @__PURE__ */ new Set(), r = /* @__PURE__ */ new Map();
	for (let n of e) n.id && t.add(n.id);
	return (e) => {
		let i = e.id || `${e.startTime}-${e.endTime}`, a = i;
		if (n.has(a) || !e.id && t.has(a)) {
			let e = r.get(i) ?? 0;
			do
				a = `${i}-${++e}`;
			while (t.has(a) || n.has(a));
			r.set(i, e);
		}
		return n.add(a), a;
	};
}
function fr(e) {
	let t = e.trim();
	if (t.startsWith("{") || t.startsWith("[")) try {
		let e = JSON.parse(t);
		return l(e) ? e : void 0;
	} catch {
		return;
	}
}
function B(e, t) {
	if (!e) return t;
	let n = mr(e, t) ? t : pr(e, t);
	return mr(e, n) ? e : n;
}
function pr(e, t) {
	let n = new Map(e.map((e) => [e.id, e]));
	return t.map((e) => {
		let t = n.get(e.id);
		return t && hr(t, e) ? t : e;
	});
}
function mr(e, t) {
	return e.length === t.length && e.every((e, n) => e === t[n]);
}
function hr(e, t) {
	return e.startTime === t.startTime && e.endTime === t.endTime && e.text === t.text && e.type === t.type && se(e.value, t.value);
}
function gr(e) {
	return e.sort((e, t) => e.startTime - t.startTime || e.endTime - t.endTime);
}
function _r(e, t) {
	if (e.every((e) => e.endTime > e.startTime)) return e;
	let n = Number.isFinite(t) && t > 0 ? t : void 0;
	return e.map((t, r) => t.endTime > t.startTime ? t : {
		...t,
		endTime: e[r + 1]?.startTime ?? n ?? t.endTime
	});
}
function vr(e, t, n) {
	return tr(e) || (e.id && !n?.has(e.id) ? e.id : `track:${t}:${e.kind}:${e.language}:${e.label}`);
}
function yr(e, t, n) {
	return {
		id: vr(e, t, n),
		kind: e.kind,
		label: e.label,
		language: e.language,
		mode: e.mode,
		source: "media"
	};
}
function br(e, t, n) {
	let r = ft(e) && e.querySelectorAll("track") || [], i = e instanceof HTMLElement && e.shadowRoot?.querySelectorAll("track") || [];
	for (let e of [...r, ...i]) e.track?.cues?.length || D(e, "load", t, { signal: n });
}
var xr = Symbol("@videojs/text-cue-filters"), Sr = L({
	name: "textCues",
	state: () => {
		let e = /* @__PURE__ */ new Set(), t = kr();
		return {
			textCues: [],
			watchTextCues(n) {
				let r = { filter: n };
				return e.add(r), t.notify(), () => {
					e.delete(r) && t.notify();
				};
			},
			[xr]: {
				values: () => Array.from(e, ({ filter: e }) => e),
				subscribe: t.subscribe
			}
		};
	},
	attach({ target: e, signal: t, get: n, set: r }) {
		let { media: i } = e, a = it(i) ? i : null, o = /* @__PURE__ */ new Map(), s = null, c = NaN, l = () => M(i) ? i.currentTime : NaN, u = () => M(i) ? i.duration : NaN, d = () => {
			s?.abort(), s = new AbortController();
			let e = n()[xr].values(), t = new Map(n().textCues.map((e) => [e.track.id, e])), i = u(), p = l(), m = [], h = Zn(n()), g = new Set(h.map(({ track: e }) => e.id));
			o = /* @__PURE__ */ new Map();
			for (let n = 0; n < (a?.textTracks.length ?? 0); n++) {
				let r = a.textTracks[n];
				if (tr(r)) continue;
				let l = yr(r, n, g);
				if (!wr(l, e)) continue;
				let u = t.get(l.id), d = Array.from(r.cues ?? []), h = B(u?.cues, gr(nr(d, {
					kind: l.kind,
					duration: i
				}))), _ = B(u?.activeCues, Yn(h, p, c));
				o.set(l.id, {
					track: r,
					read: d
				}), m.push(Dr(u, {
					track: Er(u?.track, l),
					cues: h,
					activeCues: _
				})), r instanceof EventTarget && D(r, "cuechange", f, { signal: s.signal });
			}
			for (let n of h) {
				if (!wr(n.track, e)) continue;
				let r = t.get(n.track.id), a = n.track.kind === "chapters" ? B(r?.cues, _r(n.cues, i)) : n.cues, o = B(r?.activeCues, Yn(a, p, c));
				m.push(Dr(r, {
					track: n.track,
					cues: a,
					activeCues: o
				}));
			}
			a && br(a, d, s.signal), c = p, r({ textCues: Or(n().textCues, m) });
		}, f = () => {
			let e = u(), t = l(), i = n().textCues, a = i.map((n) => {
				let r = o.get(n.track.id), i = r ? Cr(r, n, e) : n.cues, a = B(n.activeCues, Yn(i, t, c));
				return Dr(n, {
					...n,
					cues: i,
					activeCues: a
				});
			});
			c = t, r({ textCues: Or(i, a) });
		}, p = () => {
			c = NaN;
		}, m = () => {
			p(), f();
		};
		d();
		let h = a?.textTracks;
		h instanceof EventTarget && (D(h, "addtrack", d, { signal: t }), D(h, "removetrack", d, { signal: t }), D(h, "change", d, { signal: t })), D(i, "loadstart", d, { signal: t }), D(i, "durationchange", d, { signal: t }), D(i, "timeupdate", f, { signal: t }), D(i, "seeking", p, { signal: t }), D(i, "seeked", m, { signal: t });
		let g = n()[xr].subscribe(d);
		Qn(n(), d, t), t.addEventListener("abort", () => {
			g(), s?.abort();
		}, { once: !0 });
	}
});
function Cr(e, t, n) {
	let r = {
		kind: t.track.kind,
		duration: n
	};
	return rr(e.track.cues, e.read, r) ? t.cues : (e.read = Array.from(e.track.cues ?? []), B(t.cues, gr(nr(e.read, r))));
}
function wr(e, t) {
	return Tr(e) || t.some((t) => qn(e, t));
}
function Tr(e) {
	return e.mode === "disabled" ? !1 : e.kind === "chapters" || e.kind === "metadata" && e.label !== "thumbnails";
}
function Er(e, t) {
	return e && e.id === t.id && e.kind === t.kind && e.label === t.label && e.language === t.language && e.mode === t.mode && e.source === t.source ? e : t;
}
function Dr(e, t) {
	return e && e.track === t.track && e.cues === t.cues && e.activeCues === t.activeCues ? e : t;
}
function Or(e, t) {
	return t.length === e.length && t.every((t, n) => t === e[n]) ? e : t;
}
function kr() {
	let e = /* @__PURE__ */ new Set();
	return {
		subscribe(t) {
			return e.add(t), () => e.delete(t);
		},
		notify() {
			for (let t of [...e]) t();
		}
	};
}
function Ar(e, t) {
	let n = {
		id: e.id || t,
		startTime: e.startTime,
		endTime: e.endTime ?? e.startTime,
		text: e.text ?? ""
	};
	return o(e.value) || (n.value = e.value), e.type && (n.type = e.type), n;
}
async function jr(e, t, n) {
	let r = await fetch(e.src, { signal: n });
	if (!r.ok) throw Error(`[vjs-core] could not load text track ${e.src} (${r.status})`);
	let i = await r.text();
	if (!e.format && i.trimStart().startsWith("WEBVTT")) {
		let { parseVtt: e } = await import("./peach-app.parse-vtt-DSfzEpKc-Db1RZdav.js");
		return e(i, t.kind, n);
	}
	return Mr(e.format ? await e.format(i) : JSON.parse(i)).map((e, n) => Ar(e, `${t.id}-src-${n}`));
}
function Mr(e) {
	if (Array.isArray(e)) return e;
	if (l(e) && "cues" in e && Array.isArray(e.cues)) return e.cues;
	throw Error("[vjs-core] text track cues must be an array, or an object with a `cues` array");
}
function Nr(e, t) {
	let { id: n, kind: r, label: i, language: a, mode: o = "hidden" } = t, s = Pr(e), c = s ? ze(s, r, i, a) : e.addTextTrack?.(r, i, a);
	if (!c) return null;
	let l = s ? Re(s, c) : null;
	l && n && (l.id = n);
	let u = /* @__PURE__ */ new Set(), d = /* @__PURE__ */ new Map(), f = new AbortController(), p = !l || l.readyState >= 2, m = !1, h = (e) => {
		let t = Ir(e);
		t && (c.addCue?.(t), d.set(e, t));
	}, g = () => {
		f.abort(), p = !0;
		for (let e of u) h(e);
		u.clear(), o === "disabled" && c.mode === "hidden" && (c.mode = "disabled");
	};
	return l && !p && (D(l, "load", g, { signal: f.signal }), D(l, "error", g, { signal: f.signal })), c.mode = o === "disabled" && !p ? "hidden" : o, {
		track: c,
		addCue(e) {
			m || u.has(e) || d.has(e) || (p ? h(e) : u.add(e));
		},
		removeCue(e) {
			if (u.delete(e)) return;
			let t = d.get(e);
			if (t) {
				d.delete(e);
				try {
					c.removeCue?.(t);
				} catch {}
			}
		},
		remove() {
			m || (m = !0, f.abort(), u.clear(), d.clear(), c.mode = "disabled", l ? l.remove() : e.removeTextTrack?.(c));
		}
	};
}
function Pr(e) {
	let t = Ke(e);
	if (t) return t;
	let n = l(e) ? A(e).target : null;
	return l(n) && n !== e ? Pr(n) : null;
}
function Fr(e) {
	return "value" in e && !o(e.value);
}
function Ir(e) {
	try {
		let t = Fr(e) ? Lr(e) : Rr(e.startTime, e.endTime, e.text);
		return t && e.id && (t.id = e.id), t;
	} catch {
		return null;
	}
}
function Lr({ startTime: e, endTime: t, value: n, type: r }) {
	let { DataCue: i } = globalThis;
	if (i) return new i(e, t, n, r);
	let a = Rr(e, t, zr(n));
	return a && Object.assign(a, r ? {
		value: n,
		type: r
	} : { value: n });
}
function Rr(e, t, n) {
	let { VTTCue: r } = globalThis;
	return r ? new r(e, t, n) : null;
}
function zr(e) {
	try {
		return JSON.stringify(e) ?? "";
	} catch {
		return "";
	}
}
var Br = /* @__PURE__ */ new WeakMap();
function Vr(e, t) {
	let n = new Set(t.map(({ track: e }) => e.id));
	return Le(Array.from(e.textTracks, (e, t) => ({
		id: vr(e, t, n),
		kind: e.kind,
		track: e
	})));
}
function Hr(e, t) {
	for (let { track: n } of e) {
		let e = n === t ? "showing" : "disabled";
		n.mode !== e && (n.mode = e);
	}
}
function Ur(e, t) {
	return _r(e.find(({ track: e }) => e.kind === "chapters")?.cues ?? [], t);
}
function Wr(e, t) {
	let n = e.find(({ track: e }) => e.kind === "metadata" && e.label === "thumbnails");
	return n ? {
		cues: n.cues,
		src: n.src ? Gr(n.src) : null,
		crossOrigin: t
	} : null;
}
function Gr(e) {
	try {
		return new URL(e, document.baseURI).href;
	} catch {
		return e;
	}
}
function Kr(e, t) {
	let n = E(t), r = _e(t);
	n !== "en" && !n.startsWith("en-") && r.pop();
	for (let t of r) {
		let n = e.find(({ track: e }) => E(e.language) === t);
		if (n) return n;
		let r = e.find(({ track: e }) => E(e.language).startsWith(`${t}-`));
		if (r) return r;
	}
}
var qr = L({
	name: "textTrack",
	state: ({ target: e, get: t, set: n }) => {
		let r = null, i = 0, o = /* @__PURE__ */ new Set(), s = {
			records: [],
			subscribe(e) {
				return o.add(e), () => o.delete(e);
			},
			notify() {
				s.records = Zn(t());
				for (let e of [...o]) e();
			}
		}, c = (e) => {
			n({ [z]: e }), s.notify();
		}, l = (e, t) => {
			let n = s.records;
			n.some((t) => t.track.id === e) && c(n.map((n) => n.track.id === e ? t(n) : n));
		}, u = (e) => {
			let t = s.records, n = t.filter((t) => t.track.id !== e);
			n.length !== t.length && c(n);
		};
		return {
			textTrackList: [],
			subtitlesShowing: !1,
			toggleSubtitles(t) {
				let { media: n } = e();
				if (!it(n)) return !1;
				let i = Vr(n, s.records);
				if (!i.length) return !1;
				let a = i.find(({ track: e }) => e.mode === "showing"), o = t ?? !a;
				if (a && (r = a.id), !o) return Hr(i, null), !1;
				let c = a ?? i.find(({ id: e }) => e === r) ?? Kr(i, globalThis.navigator?.language ?? "") ?? i[0];
				return r = c.id, Hr(i, c.track), !0;
			},
			selectSubtitlesTrack(t) {
				let { media: n } = e();
				if (!it(n)) return;
				let i = Vr(n, s.records);
				if (!i.length) return;
				if (a(t)) {
					let e = i.find(({ track: e }) => e.mode === "showing");
					e && (r = e.id), Hr(i, null);
					return;
				}
				let o = i.find((e) => e.id === t);
				o && (r = o.id, Hr(i, o.track));
			},
			chaptersCues: [],
			thumbnailsTrack: null,
			addTextTrack: (e, t) => {
				let n = `app-text-track-${++i}`, r = 0, a = (e) => Ar(e, `${n}-cue-${r++}`), o = {
					track: {
						id: n,
						kind: e.kind,
						label: e.label ?? "",
						language: e.language ?? "",
						mode: "hidden",
						source: "app"
					},
					cues: gr((t?.cues ?? e.cues ?? []).map(a))
				}, d = t?.src ?? e.src;
				return d && (o.src = d, o.load = {
					src: d,
					format: t?.format ?? e.format
				}), c([...s.records, o]), {
					id: n,
					get removed() {
						return !s.records.some((e) => e.track.id === n);
					},
					addCue(e) {
						l(n, (t) => ({
							...t,
							cues: gr([...t.cues, a(e)])
						}));
					},
					removeCue(e) {
						l(n, (t) => ({
							...t,
							cues: t.cues.filter((t) => t.id !== e)
						}));
					},
					remove() {
						u(n);
					}
				};
			},
			removeTextTrack: u,
			[z]: [],
			[Xn]: s
		};
	},
	attach({ target: e, signal: t, get: n, set: r }) {
		let { media: i } = e, a = it(i) ? i : null, o = () => N(i) ? Pe(i.crossOrigin) : null, s = n()[Xn];
		r({ [z]: s.records }), s.notify();
		let c = /* @__PURE__ */ new Map(), l = () => {
			if (!a) return;
			let e = n()[z].filter(({ track: e }) => Ie(e)), t = new Set(e.map(({ track: e }) => e.id));
			for (let [e, n] of c) t.has(e) || (n.handle.remove(), er(n.handle.track, null), c.delete(e));
			for (let { track: t, cues: n } of e) {
				let e = c.get(t.id);
				if (!e) {
					let { id: n, kind: r, label: i, language: o } = t, l = Br.get(s)?.get(n) ?? "disabled", u = Nr(a, {
						id: n,
						kind: r,
						label: i,
						language: o,
						mode: l
					});
					if (!u) continue;
					er(u.track, n), e = {
						handle: u,
						written: /* @__PURE__ */ new Map()
					}, c.set(n, e);
				}
				let r = new Set(n);
				for (let [t, n] of e.written) r.has(t) || (e.handle.removeCue(n), e.written.delete(t));
				for (let t of n) {
					if (e.written.has(t)) continue;
					let n = {
						id: t.id,
						startTime: t.startTime,
						endTime: t.endTime,
						text: t.text
					};
					e.handle.addCue(n), e.written.set(t, n);
				}
			}
		}, u = /* @__PURE__ */ new Map(), d = () => {
			let e = n()[z];
			for (let [t, n] of u) e.some(({ track: e }) => e.id === t) || (n.abort(), u.delete(t));
			for (let { track: t, load: n } of e) {
				if (!n || u.has(t.id)) continue;
				let e = new AbortController();
				u.set(t.id, e), jr(n, t, e.signal).then((e) => p(t.id, (t) => ({
					...t,
					cues: gr([...t.cues, ...e])
				}))).catch((e) => {
					f(e) || p(t.id, (e) => e);
				}).finally(() => {
					u.get(t.id) === e && u.delete(t.id);
				});
			}
		}, p = (e, i) => {
			if (t.aborted) return;
			let a = n()[z];
			a.some((t) => t.track.id === e) && (r({ [z]: a.map((t) => t.track.id === e ? {
				...i(t),
				load: void 0
			} : t) }), s.notify());
		}, m = null, h = () => {
			let e = n()[z], t = !1, i = e.map((e) => {
				let n = c.get(e.track.id)?.handle.track.mode;
				return !n || n === e.track.mode ? e : (t = !0, {
					...e,
					track: {
						...e.track,
						mode: n
					}
				});
			});
			return t ? (r({ [z]: i }), s.notify(), !0) : !1;
		}, g = () => {
			if (h()) return;
			let e = n()[z];
			if (!a) {
				r({
					textTrackList: e.map(({ track: e }) => e),
					chaptersCues: Ur(e, M(i) ? i.duration : NaN),
					thumbnailsTrack: Wr(e, o())
				});
				return;
			}
			m?.abort(), m = new AbortController();
			let t = null, s = null, c = [], l = !1, u = new Set(e.map(({ track: e }) => e.id));
			for (let e = 0; e < a.textTracks.length; e++) {
				let n = a.textTracks[e];
				tr(n) || (!t && n.kind === "chapters" && (t = n), !s && n.kind === "metadata" && n.label === "thumbnails" && (s = n), c.push(yr(n, e, u))), Ie(n) && n.mode === "showing" && (l = !0);
			}
			for (let { track: t } of e) c.push(t);
			let d = M(i) ? i.duration : NaN, f = t ? nr(t.cues, {
				kind: "chapters",
				duration: d
			}) : Ur(e, d), p = Wr(e, o());
			s && (p = {
				cues: s.cues ? Array.from(s.cues) : [],
				src: Re(a, s)?.src ?? null,
				crossOrigin: o()
			}), br(a, g, m.signal), r({
				textTrackList: c,
				subtitlesShowing: l,
				chaptersCues: f,
				thumbnailsTrack: p
			});
		};
		l(), g(), d();
		let _ = s.subscribe(() => {
			l(), g(), d();
		}), v = a?.textTracks;
		v instanceof EventTarget && (D(v, "addtrack", g, { signal: t }), D(v, "removetrack", g, { signal: t }), D(v, "change", g, { signal: t })), D(i, "loadstart", g, { signal: t }), D(i, "durationchange", g, { signal: t }), t.addEventListener("abort", () => {
			_(), m?.abort();
			for (let e of u.values()) e.abort();
			u.clear(), Br.set(s, new Map(Array.from(c, ([e, { handle: t }]) => [e, t.track.mode])));
			for (let { handle: e } of c.values()) e.remove();
			c.clear();
		}, { once: !0 });
	}
}), Jr = L({
	name: "volume",
	state: ({ target: e, get: t, set: n }) => {
		let r = () => t().volumeAvailability === "unsupported";
		return {
			volume: 1,
			muted: !1,
			volumeAvailability: "unavailable",
			mutedAvailability: "unavailable",
			setVolume(t) {
				let { media: i } = e();
				if (!Qe(i)) return 0;
				let a = Math.max(0, Math.min(1, t));
				return a > 0 && i.muted && (i.muted = !1), r() || (i.volume = a), n({
					volume: i.volume,
					muted: i.muted
				}), i.volume;
			},
			setMuted(t) {
				let { media: i } = e();
				if (!$e(i)) return !1;
				i.muted = t;
				let a = Qe(i);
				return !t && a && !r() && i.volume === 0 && (i.volume = .25), n({
					volume: a ? i.volume : 1,
					muted: i.muted
				}), i.muted;
			}
		};
	},
	attach({ target: e, signal: t, set: n }) {
		let { media: r } = e, i = Qe(r), a = $e(r);
		if (!i && !a) return;
		n({
			volumeAvailability: i ? Yr() : "unavailable",
			mutedAvailability: a ? "available" : "unavailable"
		});
		let o = () => n({
			volume: i ? r.volume : 1,
			muted: a ? r.muted : !1
		});
		o(), D(r, "volumechange", o, { signal: t });
	}
});
function Yr() {
	let e = document.createElement("video");
	try {
		return e.volume = .5, e.volume === .5 ? "available" : "unsupported";
	} catch {
		return "unsupported";
	}
}
// ../web/vendor/videojs/10.8.0/context-BEwcGq-j.js
var V = m(Symbol.for("@videojs/player")), Xr = m(Symbol.for("@videojs/media")), Zr = m(Symbol.for("@videojs/container")), Qr = m(Symbol.for("@videojs/extension")), $r = Object.prototype.hasOwnProperty;
function ei(e, t) {
	if (Object.is(e, t)) return !0;
	if (typeof e != "object" || !e || typeof t != "object" || !t) return !1;
	let n = Reflect.ownKeys(e), r = Reflect.ownKeys(t);
	if (n.length !== r.length) return !1;
	for (let r of n) if (!$r.call(t, r) || !Object.is(e[r], t[r])) return !1;
	return !0;
}
// ../web/vendor/videojs/10.8.0/context-0Uf4tShw.js
var ti = class {
	constructor(e, t, n, r) {
		if (this.subscribe = !1, this.provided = !1, this.value = void 0, this.t = (e, t) => {
			this.unsubscribe && (this.unsubscribe !== t && (this.provided = !1, this.unsubscribe()), this.subscribe || this.unsubscribe()), this.value = e, this.host.requestUpdate(), this.provided && !this.subscribe || (this.provided = !0, this.callback && this.callback(e, t)), this.unsubscribe = t;
		}, this.host = e, t.context !== void 0) {
			let e = t;
			this.context = e.context, this.callback = e.callback, this.subscribe = e.subscribe ?? !1;
		} else this.context = t, this.callback = n, this.subscribe = r ?? !1;
		this.host.addController(this);
	}
	hostConnected() {
		this.dispatchRequest();
	}
	hostDisconnected() {
		this.unsubscribe &&= (this.unsubscribe(), void 0);
	}
	dispatchRequest() {
		this.host.dispatchEvent(new p(this.context, this.host, this.t, this.subscribe));
	}
}, ni = /* @__PURE__ */ new WeakSet(), H = class extends ti {
	hostConnected() {
		ri(this.host.ownerDocument), super.hostConnected();
	}
};
function ri(e) {
	if (ni.has(e)) return;
	ni.add(e);
	let t = /* @__PURE__ */ new Map();
	e.addEventListener("context-request", (e) => {
		let n = e;
		if (n.subscribe !== !0) return;
		let r = n.contextTarget ?? n.composedPath()[0], i = t.get(n.context) ?? [];
		i.some((e) => e.element.deref() === r && e.callback.deref() === n.callback) || (i.push({
			element: new WeakRef(r),
			callback: new WeakRef(n.callback)
		}), t.set(n.context, i));
	}), e.addEventListener("context-provider", (e) => {
		let { context: n } = e, r = t.get(n);
		if (r) {
			t.delete(n);
			for (let e of r) {
				let t = e.element.deref(), r = e.callback.deref();
				t?.isConnected && r && t.dispatchEvent(new p(n, t, r, !0));
			}
		}
	});
}
// ../web/vendor/videojs/10.8.0/snapshot-controller-D07v57w-.js
var ii = class {
	#e;
	#t;
	#n;
	#r;
	#i = O;
	constructor(e, t, n) {
		this.#e = e, this.#n = t, this.#t = n, e.addController(this);
	}
	get value() {
		return this.#t ? (this.#r ??= this.#t(this.#n.current), this.#r) : this.#n.current;
	}
	track(e) {
		this.#n = e, this.#a();
	}
	hostConnected() {
		this.#a();
	}
	hostDisconnected() {
		this.#i(), this.#i = O, this.#r = void 0;
	}
	#a() {
		if (this.#i(), !this.#t) {
			this.#i = this.#n.subscribe(() => this.#e.requestUpdate());
			return;
		}
		let e = this.#t;
		this.#r = e(this.#n.current), this.#i = this.#n.subscribe(() => {
			let t = e(this.#n.current);
			ei(this.#r, t) || (this.#r = t, this.#e.requestUpdate());
		});
	}
}, ai = !1;
function oi() {
	ai || (ai = !0, queueMicrotask(ci));
}
var si = /* @__PURE__ */ new Set();
function ci() {
	ai = !1;
	for (let e of si) e.flush();
	si.clear();
}
var li = Object.prototype.hasOwnProperty, ui = class {
	#e;
	#t = /* @__PURE__ */ new Set();
	#n = !1;
	constructor(e) {
		this.#e = Object.freeze({ ...e });
	}
	get current() {
		return this.#e;
	}
	patch(e) {
		let t = { ...this.#e }, n = !1;
		for (let r of Reflect.ownKeys(e)) {
			if (!li.call(e, r)) continue;
			let i = e[r];
			Object.is(this.#e[r], i) || (t[r] = i, n = !0);
		}
		n && (this.#e = Object.freeze(t), this.#r());
	}
	replace(e) {
		ei(this.#e, e) || (this.#e = Object.freeze({ ...e }), this.#r());
	}
	subscribe(e, t) {
		let n = t?.signal;
		if (n?.aborted) return O;
		if (this.#t.add(e), !n) return () => this.#t.delete(e);
		let r = () => this.#t.delete(e);
		return n.addEventListener("abort", r, { once: !0 }), () => {
			n.removeEventListener("abort", r), this.#t.delete(e);
		};
	}
	flush() {
		if (this.#n) {
			this.#n = !1;
			for (let e of this.#t) e();
		}
	}
	#r() {
		this.#n = !0, si.add(this), oi();
	}
};
function U(e) {
	return new ui(e);
}
// ../web/vendor/videojs/10.8.0/controller-CqVm_P-M.js
var di = Symbol.for("@videojs/store"), fi = Object.prototype.hasOwnProperty;
function pi() {
	return ((e, t = {}) => {
		let n = null, r = !1, o = new AbortController(), s = new wt(), u = /* @__PURE__ */ new WeakMap(), d = /* @__PURE__ */ new WeakSet(), f, p, m;
		function h() {
			r && Dt(), n || Et();
		}
		let g = mi(e.state({
			target: () => (h(), n),
			signals: s,
			get: () => f,
			set: (e) => x(e)
		}));
		f = g, p = v(f), m = U(y(f, p));
		let _ = {
			[di]: !0,
			get $state() {
				return m;
			},
			get target() {
				return n;
			},
			get destroyed() {
				return r;
			},
			get state() {
				return m.current;
			},
			attach: ee,
			destroy: C,
			subscribe: te
		};
		for (let e of Object.keys(m.current)) Object.defineProperty(_, e, {
			get: () => m.current[e],
			enumerable: !0
		});
		for (let e of Object.getOwnPropertySymbols(f)) typeof f[e] == "function" && Object.defineProperty(_, e, { get: () => f[e] });
		try {
			t.onSetup?.({
				store: _,
				signal: o.signal
			});
		} catch (e) {
			w(e);
		}
		return _;
		function v(t, n) {
			let r = {}, i = e.derived;
			if (!i) return r;
			let a = { get: () => t };
			for (let e of Object.keys(i)) {
				let t = i[e](a), o = n?.[e];
				r[e] = n && ei(o, t) ? o : t;
			}
			return r;
		}
		function y(e, t) {
			let n = {};
			for (let t of Object.keys(e)) n[t] = e[t];
			Object.assign(n, t);
			for (let e of Object.keys(n)) {
				let t = n[e];
				i(t) && (n[e] = b(t));
			}
			return n;
		}
		function b(e) {
			let n = u.get(e);
			if (n) return n;
			let r = function(...n) {
				try {
					let r = e.apply(this, n);
					return t.onError && c(r) && r.catch(w), r;
				} catch (e) {
					throw t.onError && w(e), e;
				}
			};
			return u.set(e, r), r;
		}
		function x(e) {
			let t = hi(f, e);
			if (!t) return;
			let n = v(t.next, p);
			f = t.next, p = n, m.replace(y(f, p));
		}
		function ee(i) {
			r && Dt(), s.reset(), n = i;
			let a = {
				target: i,
				signal: s.base,
				get: () => f,
				set: (e) => {
					try {
						x(e);
					} catch (e) {
						w(e);
					}
				},
				reportError: w,
				store: {
					get state() {
						return m.current;
					},
					subscribe: te
				}
			};
			try {
				e.attach?.(a);
			} catch (e) {
				w(e);
			}
			try {
				t.onAttach?.({
					store: _,
					target: i,
					signal: s.base
				});
			} catch (e) {
				w(e);
			}
			return S;
		}
		function S() {
			if (a(n)) return;
			s.reset(), n = null;
			let t = { ...g };
			for (let n of e.preserve ?? []) t[n] = f[n];
			x(t);
		}
		function C() {
			r || (r = !0, S(), o.abort());
		}
		function te(e, t) {
			return m.subscribe(e, t);
		}
		function w(e) {
			if (l(e)) {
				if (d.has(e)) return;
				d.add(e);
			}
			t.onError ? t.onError({
				store: _,
				error: e
			}) : console.error("[vjs-store]", e);
		}
	});
}
function mi(e) {
	return Object.freeze({ ...e });
}
function hi(e, t) {
	let n = { ...e }, r = !1;
	for (let i of Reflect.ownKeys(t)) {
		if (!fi.call(t, i)) continue;
		let a = t[i];
		Object.is(e[i], a) || (n[i] = a, r = !0);
	}
	return r ? { next: Object.freeze(n) } : null;
}
function gi(e) {
	return l(e) && di in e;
}
var _i = class {
	#e;
	#t;
	#n;
	constructor(e, t, n) {
		this.#e = n ?? O, gi(t) ? (this.#n = t, this.#t = null) : (this.#n = null, this.#t = new H(e, {
			context: t,
			callback: (e) => this.#e(e),
			subscribe: !1
		})), e.addController(this);
	}
	get value() {
		return this.#t ? this.#t.value ?? null : this.#n;
	}
	hostConnected() {
		this.#n && this.#e(this.#n);
	}
}, vi = class {
	#e;
	#t;
	#n;
	#r = null;
	constructor(e, t, n) {
		this.#e = e, this.#t = n, this.#n = new _i(e, t, (e) => this.#i(e)), e.addController(this);
	}
	get value() {
		let e = this.#n.value;
		if (a(e)) throw Error("Store not available");
		return o(this.#t) ? e : this.#r.value;
	}
	hostConnected() {}
	#i(e) {
		o(this.#t) || (this.#r ? this.#r.track(e.$state) : this.#r = new ii(this.#e, e.$state, this.#t));
	}
}, W = class {
	#e;
	#t;
	#n;
	#r = null;
	constructor(e, t, n) {
		this.#e = e, this.#t = n, this.#n = new H(e, {
			context: t,
			callback: (e) => this.#i(e),
			subscribe: !0
		}), e.addController(this);
	}
	get value() {
		let e = this.#n.value;
		if (e) return this.#t ? this.#r?.value : e;
	}
	get displayName() {
		return this.#t?.displayName;
	}
	hostConnected() {
		let e = this.#n.value;
		e && this.#i(e);
	}
	hostDisconnected() {
		this.#r = null;
	}
	#i(e) {
		!this.#r && this.#t && (this.#r = new vi(this.#e, e, this.#t));
	}
};
function yi(e) {
	class t extends W {
		constructor(t, n) {
			n ? super(t, e, n) : super(t, e);
		}
	}
	return t;
}
// ../web/vendor/videojs/10.8.0/create-player-B5LHD3fN.js
function bi(e, t) {
	return new Proxy(e, {
		get(e, n) {
			if (n === We) return e;
			let r = xi(t, n) ?? e, a = r[n];
			return i(a) && n !== "constructor" ? a.bind(r) : a;
		},
		set(e, n, r) {
			let i = xi(t, n) ?? e;
			return Reflect.set(i, n, r);
		},
		has(e, n) {
			return !s(xi(t, n)) || n in e;
		}
	});
}
function xi(e, t) {
	if (Object.hasOwn(Object.prototype, t)) return null;
	for (let { mediaOverride: n } of e()) if (!s(n) && !o(n[t])) return n;
	return null;
}
function Si(e) {
	return !!e && "mediaOverride" in e;
}
var Ci = class {
	#e = /* @__PURE__ */ new Map();
	#t = /* @__PURE__ */ new WeakMap();
	#n = { initTime: Date.now() };
	#r;
	#i = null;
	constructor(e) {
		this.#r = e;
	}
	get size() {
		return this.#e.size;
	}
	get(e) {
		return this.#e.get(e);
	}
	register(e) {
		let t = e.constructor, n = this.#e.get(t);
		return n !== e && (n && this.#s(n), this.#e.set(t, e), e.connect?.(this.#n), this.#i && e.attach?.(this.#i), (Si(n) || Si(e)) && this.#r()), () => this.#o(e);
	}
	attach(e) {
		if (this.#i?.media === e.media) this.#i = e;
		else {
			this.detach(), this.#i = e;
			for (let t of this.#e.values()) t.attach?.(e);
		}
	}
	detach() {
		if (this.#i) {
			for (let e of this.#e.values()) e.detach?.();
			this.#i = null;
		}
	}
	destroy() {
		this.detach();
		for (let e of this.#e.values()) e.disconnect?.();
		this.#e.clear();
	}
	getStoreMedia(e) {
		if (!this.#a()) return e;
		let t = this.#t.get(e);
		return t || (t = bi(e, () => this.#e.values()), this.#t.set(e, t)), t;
	}
	#a() {
		for (let e of this.#e.values()) if (Si(e)) return !0;
		return !1;
	}
	#o(e) {
		let t = e.constructor;
		this.#e.get(t) === e && (this.#e.delete(t), this.#s(e), Si(e) && this.#r());
	}
	#s(e) {
		this.#i && e.detach?.(), e.disconnect?.();
	}
};
function wi(...e) {
	let t = e.map((e) => e.derived ?? {});
	return {
		state: (t) => {
			let n = e.map((e) => e.state(t));
			return Object.assign({}, ...n);
		},
		preserve: Array.from(new Set(e.flatMap((e) => e.preserve ?? []))),
		derived: Object.assign({}, ...t),
		attach: (t) => {
			for (let n of e) try {
				n.attach?.(t);
			} catch (e) {
				t.reportError(e);
			}
		}
	};
}
var Ti = [
	Bn,
	Kn,
	Vn,
	In,
	Jr,
	Wn,
	Hn,
	Ln,
	Zt,
	Qt,
	$t,
	Rt,
	qr,
	Sr,
	Rn,
	Gn
];
function Ei(e) {
	return Object.entries(e).map(([e, t]) => {
		let n = t.html?.attribute ?? Ee(e);
		return {
			property: Te(n),
			attribute: n,
			entry: t
		};
	});
}
function Di(e) {
	let t = Ei(e.config);
	class n extends T {
		static {
			this.properties = {
				...T.properties,
				...Object.fromEntries(t.map(({ property: e, attribute: t }) => [e, {
					type: String,
					attribute: t
				}]))
			};
		}
		#e = e.factory();
		#t = null;
		#n = null;
		#r = !1;
		#i = null;
		#a = null;
		#o = null;
		#s = null;
		#c = [];
		#l = [];
		#u = new MutationObserver(() => this.#b());
		#d = new Ci(() => this.#T());
		#f = (e) => this.#d.register(e);
		#p = (e) => {
			let t = { value: e };
			return this.#c.push(t), this.#v(), () => {
				let e = this.#c.indexOf(t);
				e < 0 || (this.#c.splice(e, 1), this.#b(), this.#v());
			};
		};
		#m = (e) => {
			let t = { value: e };
			return this.#l.push(t), this.#y(), () => {
				let e = this.#l.indexOf(t);
				e < 0 || (this.#l.splice(e, 1), this.#y());
			};
		};
		#h = new _(this, {
			context: e.playerContext,
			initialValue: this.store
		});
		#g = new _(this, {
			context: e.mediaContext,
			initialValue: {
				media: this.#i,
				registerMedia: this.#p
			}
		});
		#_ = new _(this, {
			context: e.containerContext,
			initialValue: {
				container: this.#o,
				registerContainer: this.#m
			}
		});
		constructor() {
			super(), new _(this, {
				context: e.extensionContext,
				initialValue: { registerExtension: this.#f }
			});
		}
		get store() {
			return a(this.#e) && (this.#e = e.factory()), this.#e;
		}
		connectedCallback() {
			this.#r = !0, super.connectedCallback(), this.#D(), this.#h.setValue(this.store), this.#x(), this.#S(), this.#u.observe(this, {
				childList: !0,
				subtree: !0
			}), queueMicrotask(() => {
				this.#r && this.#b();
			}), this.#C();
		}
		disconnectedCallback() {
			this.#r = !1, this.#u.disconnect(), this.#E(), super.disconnectedCallback();
		}
		destroyCallback() {
			this.#u.disconnect(), this.#E(), this.#d.destroy(), this.#e?.destroy(), this.#e = null, super.destroyCallback();
		}
		willUpdate(e) {
			super.willUpdate(e);
			for (let { property: n, entry: r } of t) {
				if (!e.has(n)) continue;
				let t = n;
				At(this.store, r, this[t]);
			}
		}
		#v() {
			let e = this.#c.at(-1)?.value ?? null ?? this.#a;
			this.#i !== e && (this.#i = e, this.#x(), this.#C());
		}
		#y() {
			let e = this.#l.at(-1)?.value ?? null;
			this.#o !== e && (this.#o = e, this.#S(), this.#C());
		}
		#b() {
			let e = this.querySelector("video, audio");
			this.#a !== e && (this.#a = e, this.#v());
		}
		#x() {
			this.#g.setValue({
				media: this.#i,
				registerMedia: this.#p
			});
		}
		#S() {
			this.#_.setValue({
				container: this.#o,
				registerContainer: this.#m
			});
		}
		#C() {
			if (!this.#r || !this.#e) return;
			if (!this.#i) {
				this.#E();
				return;
			}
			let e = {
				media: this.#i,
				container: this.#o
			}, t = this.#s?.media !== e.media, n = this.#s?.container !== e.container;
			(t || n) && this.#w(e);
		}
		#w(e) {
			let t = this.#e;
			t && (this.#n?.(), this.#s = e, this.#d.attach(e), this.#n = t.attach({
				media: this.#d.getStoreMedia(e.media),
				container: e.container
			}));
		}
		#T() {
			this.#s && this.#w(this.#s);
		}
		#E() {
			this.#n?.(), this.#n = null, this.#d.detach(), this.#s = null;
		}
		#D() {
			let e = this.store;
			if (this.#t !== e) {
				for (let { property: n, entry: r } of t) {
					let t = n;
					At(e, r, this[t]);
				}
				this.#t = e;
			}
		}
	}
	return n;
}
function Oi(e) {
	let t = wi(...e.features);
	return {
		PlayerElement: Di({
			playerContext: V,
			mediaContext: Xr,
			containerContext: Zr,
			extensionContext: Qr,
			factory: () => pi()(t),
			config: kt(e.features)
		}),
		PlayerController: yi(V),
		playerContext: V
	};
}
// ../web/vendor/videojs/10.8.0/player-Cg275fT4.js
var { PlayerElement: ki, PlayerController: Ai } = Oi({ features: Ti });
e(class extends ki {
	static {
		this.tagName = "video-player";
	}
});
// ../web/vendor/videojs/10.8.0/resolve-text-lYzRwXIu.js
function G(e) {
	return typeof e == "string" ? e : e.text;
}
// ../web/vendor/videojs/10.8.0/translate-text-BRTkqA4G.js
var ji = /\{([^{}]+)\}/g;
function Mi(e, t) {
	return t ? e.replace(ji, (e, n) => Object.hasOwn(t, n) ? String(t[n]) : e) : e;
}
function K(e, t, n) {
	return typeof e == "string" ? e : typeof t == "function" ? t(e, n) : Mi(G(e), t ?? n);
}
// ../web/vendor/videojs/10.8.0/i18n.js
function Ni(e) {
	return l(e) && "key" in e && "text" in e;
}
function Pi(e, t) {
	return (t, n) => {
		let r = n, i = typeof t != "string", a = i ? t.key : t, o = e[a], s = r?.default, c = r ? { ...r } : void 0;
		return c && delete c.default, Mi(o ?? (i ? t.text : s) ?? String(a), c);
	};
}
// ../web/vendor/videojs/10.8.0/controller-BLxk0Jv5.js
var Fi = m(Symbol.for("@videojs/i18n")), Ii;
function Li() {
	return Ii ??= Pi(be("en"), "en"), Ii;
}
var Ri = class {
	#e;
	#t;
	#n;
	constructor(e, t) {
		this.#e = e, this.#t = new H(e, {
			context: t,
			callback: () => this.#e.requestUpdate(),
			subscribe: !0
		}), e.addController(this);
	}
	get value() {
		return this.#t.value?.translator ?? Li();
	}
	get locale() {
		return this.#t.value?.locale ?? "en";
	}
	hostConnected() {
		Ii = void 0, this.#n = xe(() => {
			Ii = void 0, this.#t.value || this.#e.requestUpdate();
		});
	}
	hostDisconnected() {
		this.#n?.(), this.#n = void 0;
	}
};
function zi(e = document) {
	let t = e.activeElement;
	for (; t?.shadowRoot?.activeElement;) t = t.shadowRoot.activeElement;
	return t;
}
// ../web/vendor/videojs/10.8.0/tree-CCJlmp5D.js
function Bi(e, t) {
	let n = t;
	for (; n;) {
		if (n === e || e.contains(n)) return !0;
		let t = n.getRootNode();
		n = n.assignedSlot ?? n.parentElement ?? (v(t) ? t.host : null);
	}
	return !1;
}
// ../web/vendor/videojs/10.8.0/pick-66qBhPHR.js
function Vi(e, t) {
	let n = {};
	for (let r of t) Object.hasOwn(e, r) && (n[r] = e[r]);
	return n;
}
// ../web/vendor/videojs/10.8.0/selectors-CxxbjIWM.js
var Hi = {
	target: Et,
	signals: new wt(),
	get: Et,
	set: Et
};
function q(e) {
	let t = e.state(Hi), n = [...Object.keys(t), ...Object.keys(e.derived ?? {})], r = n[0];
	return Object.assign(r ? (e) => {
		if (r in e) return Vi(e, n);
	} : () => void 0, { displayName: e.name });
}
q(In);
var Ui = q(Ln), Wi = q(Rt);
q(Rn);
var Gi = q(Zt);
q(zn), q(Gn);
var Ki = q(Qt), qi = q(Bn);
q(Kn), q(Vn), q($t), q(Hn), q(Un), q(Sr), q(qr);
var Ji = q(Wn), Yi = q(Jr);
// ../web/vendor/videojs/10.8.0/attributes-rcVBo5zC.js
function Xi(e) {
	return e.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;").replace(/`/g, "&#96;");
}
function Zi(e, t, n) {
	e.getAttribute(t) !== n && e.setAttribute(t, n);
}
function Qi(e) {
	let t = {};
	for (let n of e) t[n.name] = n.value;
	return t;
}
function $i(e) {
	let t = "";
	for (let n in e) {
		let r = e[n];
		t += r === "" ? ` ${n}` : ` ${n}="${Xi(r)}"`;
	}
	return t;
}
// ../web/vendor/videojs/10.8.0/state-data-attrs-DUsl7CU0.js
function J(e, t, n) {
	for (let r in t) {
		if (n && !(r in n)) continue;
		let i = n?.[r] ?? ea(r), a = t[r];
		a ? Zi(e, i, a === !0 ? "" : String(a)) : e.hasAttribute(i) && e.removeAttribute(i);
	}
}
function ea(e) {
	return `data-${e.toLowerCase()}`;
}
// ../web/vendor/videojs/10.8.0/popup-group-context-DtGmevFv.js
var ta = m(Symbol.for("@videojs/popup-group"));
// ../web/vendor/videojs/10.8.0/ui/container.js
function na(e) {
	e.hasAttribute("role") || e.setAttribute("role", "group"), e.hasAttribute("tabindex") || e.setAttribute("tabindex", "0");
}
function ra(e) {
	let t = zi(e.ownerDocument);
	t && t !== e.ownerDocument.body && Bi(e, t) || e.focus({ preventScroll: !0 });
}
function ia() {
	let e = null, t = /* @__PURE__ */ new Set();
	function n() {
		for (let e of t) e();
	}
	return {
		open(t) {
			if (e === t) return;
			let r = e;
			e = t, r?.close("group-open"), n();
		},
		close(t) {
			e === t && (e = null, n());
		},
		isOpenFor(t) {
			return t !== null && e?.triggerElement === t;
		},
		subscribe(e) {
			return t.add(e), () => t.delete(e);
		}
	};
}
var aa = class {
	#e = null;
	setMedia(e) {
		this.#e = e;
	}
	getState() {
		return { controlsVisible: this.#e.controlsVisible };
	}
}, oa = { controlsVisible: "data-controls-visible" }, sa = {
	key: "container.label",
	text: "Media player"
};
e(class extends T {
	static {
		this.tagName = "media-container";
	}
	#e = null;
	#t = null;
	#n = null;
	#r = new aa();
	#i = new W(this, V, Wi);
	#a = new Ri(this, Fi);
	#o = ia();
	#s = new _(this, {
		context: ta,
		initialValue: this.#o
	});
	#c = new H(this, {
		context: Zr,
		callback: (e) => this.#l(e)
	});
	connectedCallback() {
		super.connectedCallback(), this.#s.setValue(this.#o), this.#l(this.#c.value), na(this), this.#u(), this.#t = new AbortController(), D(this, "pointerup", this.#d, { signal: this.#t.signal });
	}
	disconnectedCallback() {
		this.#e?.(), this.#e = null, this.#t?.abort(), this.#t = null, super.disconnectedCallback();
	}
	update(e) {
		super.update(e), this.#u();
		let t = this.#i.value;
		t ? (this.#r.setMedia(t), J(this, this.#r.getState(), oa)) : this.removeAttribute(oa.controlsVisible);
	}
	#l(e) {
		this.#e?.(), this.#e = null, this.isConnected && e && (this.#e = e.registerContainer(this));
	}
	#u() {
		let e = this.getAttribute("aria-label");
		if (e && e !== this.#n) return;
		if (this.hasAttribute("aria-labelledby")) {
			e === this.#n && (this.removeAttribute("aria-label"), this.#n = null);
			return;
		}
		let t = this.#a.value(sa);
		this.setAttribute("aria-label", t), this.#n = t;
	}
	#d = () => {
		ra(this);
	};
});
// ../web/vendor/videojs/10.8.0/defaults-BMkSdEzN.js
function Y(e, t) {
	let n = { ...t };
	for (let r of Object.keys(t)) {
		let t = e[r];
		o(t) || (n[r] = t);
	}
	return n;
}
// ../web/vendor/videojs/10.8.0/playback-GTHf8UYg.js
function ca(e) {
	return e.started || e.autoplaying;
}
// ../web/vendor/videojs/10.8.0/resolve-label-Csj4NyOQ.js
function la(e, t) {
	return i(e) ? e(t) || void 0 : e || void 0;
}
// ../web/vendor/videojs/10.8.0/buttons-CUtb8x8R.js
var ua = "buttons.", da = {
	key: `${ua}play`,
	text: "Play"
}, fa = {
	key: `${ua}pause`,
	text: "Pause"
}, pa = {
	key: `${ua}replay`,
	text: "Replay"
}, ma = {
	key: `${ua}mute`,
	text: "Mute"
}, ha = {
	key: `${ua}unmute`,
	text: "Unmute"
};
// ../web/vendor/videojs/10.8.0/hotkey-DL3z4Pbq.js
function ga() {
	return typeof navigator < "u" && /mac/i.test(navigator.userAgent);
}
var _a = {
	shift: "Shift",
	ctrl: "Control",
	alt: "Alt",
	meta: "Meta"
}, va = {
	shift: "Shift",
	ctrl: "Ctrl",
	alt: "Alt",
	meta: "Meta"
}, ya = [
	"ctrl",
	"shift",
	"alt",
	"meta"
];
function ba(e) {
	return e.map((e) => {
		let t = [];
		for (let n of ya) e.modifiers.has(n) && t.push(_a[n]);
		return t.push(e.originalKey), t.join("+");
	}).join(" ");
}
function xa(e) {
	let t = [];
	for (let n of ya) e.modifiers.has(n) && t.push(va[n]);
	return t.push(Sa(e.originalKey)), t.join("+");
}
function Sa(e) {
	return e.length === 1 ? e.toUpperCase() : e;
}
var Ca = class {
	#e;
	#t = [];
	#n = 0;
	#r = null;
	#i = null;
	#a = /* @__PURE__ */ new Set();
	#o = /* @__PURE__ */ new Set();
	#s = !1;
	constructor(e) {
		this.#e = e;
	}
	subscribe(e) {
		return this.#a.add(e), () => this.#a.delete(e);
	}
	subscribeShortcutChanges(e) {
		return this.#o.add(e), () => this.#o.delete(e);
	}
	add(e) {
		let t = {
			parsed: Ta(e.keys),
			options: e,
			id: this.#n++
		};
		this.#t.push(t), this.#c(), e.target === "document" ? this.#u() : this.#l(), this.#h();
		let n = !1;
		return () => {
			if (n) return;
			n = !0;
			let e = this.#t.indexOf(t);
			e !== -1 && this.#t.splice(e, 1), this.#d(), this.#h();
		};
	}
	getAriaKeys(e) {
		return this.getShortcut(e).aria;
	}
	getShortcut(e, t) {
		let n = this.#p(e, t);
		if (!n.length) return {};
		let r = n.flatMap((e) => e.parsed), i = n[n.length - 1];
		return {
			aria: ba(r),
			shortcut: this.#m(i)
		};
	}
	destroy() {
		this.#s || (this.#s = !0, this.#r?.abort(), this.#r = null, this.#i?.abort(), this.#i = null, this.#t = [], this.#h(), this.#a.clear(), this.#o.clear());
	}
	#c() {
		this.#t.sort((e, t) => {
			let n = t.parsed[0].modifiers.size - e.parsed[0].modifiers.size;
			return n === 0 ? e.id - t.id : n;
		});
	}
	#l() {
		this.#r || (this.#r = new AbortController(), D(this.#e, "keydown", this.#f, { signal: this.#r.signal }));
	}
	#u() {
		this.#i || (this.#i = new AbortController(), D(document, "keydown", this.#f, { signal: this.#i.signal }));
	}
	#d() {
		let e = this.#t.some((e) => e.options.target !== "document"), t = this.#t.some((e) => e.options.target === "document");
		e || (this.#r?.abort(), this.#r = null), t || (this.#i?.abort(), this.#i = null);
	}
	#f = (e) => {
		if (mt(this.#e) || e.key === "Unidentified" || xt(e) || e.defaultPrevented) return;
		let t = yt(e);
		for (let n of this.#t) {
			let { options: r, parsed: i } = n;
			if (!r.disabled && !(e.repeat && r.repeatable === !1) && r.target === "document" == (e.currentTarget === document)) {
				for (let n of i) if (Da(n, e) && !(t && n.modifiers.size === 0)) {
					if (this.#a.size > 0) {
						let t = {
							source: "hotkey",
							action: r.action,
							value: r.value,
							event: e
						};
						for (let e of this.#a) try {
							e(t);
						} catch {}
					}
					e.preventDefault(), r.onActivate(e, n.originalKey);
					return;
				}
			}
		}
	};
	#p(e, t) {
		return this.#t.filter((n) => n.options.disabled || n.options.action !== e ? !1 : o(t) ? !0 : n.options.value === t).sort((e, t) => e.id - t.id);
	}
	#m(e) {
		return e.options.keys === "0-9" ? e.options.keys : xa(e.parsed[0]);
	}
	#h() {
		for (let e of this.#o) e();
	}
}, wa = /* @__PURE__ */ new Set([
	"shift",
	"ctrl",
	"alt",
	"meta"
]);
function Ta(e) {
	if (e === "0-9") return Array.from({ length: 10 }, (e, t) => ({
		modifiers: /* @__PURE__ */ new Set(),
		key: String(t),
		originalKey: String(t)
	}));
	let t = e.split("+"), n = t.pop(), r = /* @__PURE__ */ new Set();
	for (let e of t) {
		let t = e.toLowerCase();
		t === "mod" ? r.add(ga() ? "meta" : "ctrl") : wa.has(t) && r.add(t);
	}
	return [{
		modifiers: r,
		key: n === "Space" ? " " : n.toLowerCase(),
		originalKey: n
	}];
}
function Ea(e) {
	return e.length === 1 && !/[a-z]/i.test(e);
}
function Da(e, t) {
	if (t.key === "Unidentified" || t.key.toLowerCase() !== e.key) return !1;
	let n = Ea(t.key), r = n ? t.shiftKey && e.modifiers.has("shift") : t.shiftKey, i = n ? t.altKey && e.modifiers.has("alt") : t.altKey;
	return r === e.modifiers.has("shift") && t.ctrlKey === e.modifiers.has("ctrl") && i === e.modifiers.has("alt") && t.metaKey === e.modifiers.has("meta");
}
var Oa = /* @__PURE__ */ new WeakMap();
function ka(e) {
	let t = Oa.get(e);
	return t || (t = new Ca(e), Oa.set(e, t)), t;
}
// ../web/vendor/videojs/10.8.0/button-Y55WuR0m.js
function Aa(e) {
	let { onActivate: t, isDisabled: n } = e;
	return {
		role: "button",
		tabIndex: 0,
		onClick(e) {
			n() ? e.preventDefault() : t(e, (e.detail ?? 0) > 0 ? "pointer" : "virtual");
		},
		onPointerDown(e) {
			n() && e.preventDefault();
		},
		onMouseDown(e) {
			n() && e.preventDefault();
		},
		onKeyDown(e) {
			if (e.target === e.currentTarget) {
				if (n()) {
					e.key !== "Tab" && e.preventDefault();
					return;
				}
				e.key === "Enter" ? (e.preventDefault(), t(e, "keyboard")) : e.key === " " && e.preventDefault();
			}
		},
		onKeyUp(e) {
			e.target === e.currentTarget && (n() || e.key === " " && t(e, "keyboard"));
		}
	};
}
// ../web/vendor/videojs/10.8.0/element-props-t0TBsPW7.js
function X(e, t, n) {
	let r = n?.signal;
	for (let [n, a] of Object.entries(t)) if (i(a) && n.startsWith("on")) {
		let t = n.endsWith("Capture") && !n.endsWith("PointerCapture");
		D(e, n.slice(2, t ? -7 : void 0).toLowerCase(), a, r ? {
			capture: t,
			signal: r
		} : { capture: t });
	} else o(a) || a === !1 ? e.hasAttribute(n) && e.removeAttribute(n) : Zi(e, n, a === !0 ? "" : String(a));
}
// ../web/vendor/videojs/10.8.0/media-button-element-CL5wPSBA.js
var ja = class {
	#e;
	#t;
	#n;
	#r;
	#i = null;
	constructor(e, t, n = {}) {
		this.#e = e, this.#t = t, this.#n = n.value, this.#r = new H(e, {
			context: Zr,
			callback: (e) => this.#a(e?.container),
			subscribe: !0
		}), e.addController(this);
	}
	get value() {
		return this.aria;
	}
	get aria() {
		return this.details.aria;
	}
	get shortcut() {
		return this.details.shortcut;
	}
	get details() {
		let e = this.#r.value?.container;
		return e ? ka(e).getShortcut(this.#t, this.#n?.()) : {};
	}
	hostConnected() {
		this.#a(this.#r.value?.container);
	}
	hostDisconnected() {
		this.#o();
	}
	#a(e) {
		if (this.#o(), !e) return;
		let t = ka(e), n = () => {
			this.#e.requestUpdate();
		};
		this.#i = t.subscribeShortcutChanges(n), n();
	}
	#o() {
		this.#i?.(), this.#i = null;
	}
}, Ma = class extends T {
	constructor(...e) {
		super(...e), this.disabled = !1, this.label = "", this.hotkeyAction = void 0, this.#e = null, this.#t = null, this.#r = new Ri(this, Fi);
	}
	static {
		this.properties = {
			label: { type: String },
			disabled: { type: Boolean }
		};
	}
	getIsButtonDisabled() {
		return this.disabled || !this.mediaState.value;
	}
	handleActivate(e, t) {
		Promise.resolve(this.activate(this.mediaState.value, e, t)).catch((e) => {});
	}
	get hotkeyValue() {}
	get $state() {
		return this.core.state;
	}
	#e;
	#t;
	#n;
	#r;
	connectedCallback() {
		if (super.connectedCallback(), this.destroyed) return;
		this.hotkeyAction && !this.#t && (this.#t = new ja(this, this.hotkeyAction, { value: () => this.hotkeyValue })), this.#e = new AbortController();
		let e = Aa({
			onActivate: (e, t) => this.handleActivate(e, t),
			isDisabled: () => this.getIsButtonDisabled()
		});
		X(this, e, { signal: this.#e.signal });
	}
	disconnectedCallback() {
		super.disconnectedCallback(), this.#e?.abort(), this.#e = null;
	}
	getLabel() {
		return this.core.state.current.label ? G(this.core.state.current.label) : void 0;
	}
	getShortcut() {
		return this.#t?.shortcut;
	}
	getResolvedLabel() {
		let e = this.mediaState.value;
		if (!e) return;
		this.core.setMedia(e);
		let t = this.core.getState();
		return this.core.getTooltipLabel ? K(this.core.getTooltipLabel(t), this.#r.value) : K(this.core.getLabel(t), this.#r.value, this.core.getLabelParams?.(t));
	}
	willUpdate(e) {
		super.willUpdate(e), this.core.setProps?.(this);
	}
	update(e) {
		super.update(e);
		let t = this.mediaState.value;
		if (this.#i(), !t) return;
		this.core.setMedia(t);
		let n = this.core.getState(), r = this.core.getAttrs?.(n) ?? {};
		Ni(r["aria-label"]) && (r["aria-label"] = K(r["aria-label"], this.#r.value, this.core.getLabelParams?.(n))), X(this, {
			...r,
			"aria-keyshortcuts": this.#t?.aria,
			...Na(n) && this.reflectsHidden() && { hidden: n.hidden ? "" : void 0 }
		}), J(this, n, this.stateAttrMap);
		for (let [e, t] of Object.entries(this.core.getCSSVars?.(n) ?? {})) this.style.setProperty(e, t);
	}
	reflectsHidden() {
		return !0;
	}
	#i() {
		let e = this.getShortcut();
		e !== this.#n && (this.#n = e, this.dispatchEvent(new CustomEvent("hotkey-shortcut-change")));
	}
};
function Na(e) {
	return l(e) && r(e.hidden);
}
// ../web/vendor/videojs/10.8.0/ui/play-button.js
var Pa = class e {
	static defaultProps = {
		label: "",
		disabled: !1
	};
	state = U({
		paused: !0,
		ended: !1,
		started: !1,
		label: ""
	});
	#e = { ...e.defaultProps };
	#t = null;
	constructor(e) {
		e && this.setProps(e);
	}
	setProps(t) {
		this.#e = Y(t, e.defaultProps);
	}
	getLabel(e) {
		return la(this.#e.label, e) || (e.ended ? pa : e.paused ? da : fa);
	}
	getAttrs(e) {
		return {
			"aria-label": this.getLabel(e),
			"aria-disabled": this.#e.disabled ? "true" : void 0
		};
	}
	setMedia(e) {
		this.#t = e;
	}
	getState() {
		let e = this.#t;
		return this.state.patch({
			paused: e.paused && !e.autoplaying,
			ended: e.ended,
			started: ca(e)
		}), this.state.patch({ label: G(this.getLabel(this.state.current)) }), this.state.current;
	}
	async toggle(e) {
		if (!this.#e.disabled) {
			if (e.paused && !e.autoplaying || e.ended) return e.play();
			e.pause();
		}
	}
}, Fa = {
	paused: "data-paused",
	ended: "data-ended",
	started: "data-started"
};
e(class extends Ma {
	constructor(...e) {
		super(...e), this.core = new Pa(), this.stateAttrMap = Fa, this.mediaState = new W(this, V, qi), this.hotkeyAction = "togglePaused";
	}
	static {
		this.tagName = "media-play-button";
	}
	activate(e) {
		return this.core.toggle(e);
	}
});
// ../web/vendor/videojs/10.8.0/ui/mute-button.js
var Ia = class e {
	static defaultProps = {
		label: "",
		disabled: !1
	};
	state = U({
		muted: !1,
		volumeLevel: "off",
		availability: "unavailable",
		hidden: !0,
		label: ""
	});
	#e = { ...e.defaultProps };
	#t = null;
	constructor(e) {
		e && this.setProps(e);
	}
	setProps(t) {
		this.#e = Y(t, e.defaultProps);
	}
	getLabel(e) {
		return la(this.#e.label, e) || (e.muted ? ha : ma);
	}
	getAttrs(e) {
		return {
			"aria-label": this.getLabel(e),
			"aria-disabled": this.#e.disabled ? "true" : void 0
		};
	}
	setMedia(e) {
		this.#t = e;
	}
	getState() {
		let e = this.#t, t = e.mutedAvailability;
		return this.state.patch({
			muted: e.muted || e.volume === 0,
			volumeLevel: La(e),
			availability: t,
			hidden: t !== "available"
		}), this.state.patch({ label: G(this.getLabel(this.state.current)) }), this.state.current;
	}
	toggle(e) {
		this.#e.disabled || e.mutedAvailability !== "available" || e.setMuted(!(e.muted || e.volume === 0));
	}
};
function La(e) {
	return e.muted || e.volume === 0 ? "off" : e.volume < .5 ? "low" : e.volume < .75 ? "medium" : "high";
}
var Ra = {
	muted: "data-muted",
	volumeLevel: "data-volume-level",
	availability: "data-availability",
	hidden: "data-hidden"
};
e(class extends Ma {
	constructor(...e) {
		super(...e), this.core = new Ia(), this.stateAttrMap = Ra, this.mediaState = new W(this, V, Yi), this.hotkeyAction = "toggleMuted";
	}
	static {
		this.tagName = "media-mute-button";
	}
	activate(e) {
		this.core.toggle(e);
	}
});
// ../web/vendor/videojs/10.8.0/fullscreen-sMHMAZ5s.js
var za = "fullscreen.", Ba = {
	key: `${za}enter`,
	text: "Enter fullscreen"
}, Va = {
	key: `${za}exit`,
	text: "Exit fullscreen"
}, Ha = class e {
	static defaultProps = {
		label: "",
		disabled: !1
	};
	state = U({
		fullscreen: !1,
		availability: "unavailable",
		disabled: !0,
		hidden: !0,
		label: ""
	});
	#e = { ...e.defaultProps };
	#t = null;
	constructor(e) {
		e && this.setProps(e);
	}
	setProps(t) {
		this.#e = Y(t, e.defaultProps);
	}
	getLabel(e) {
		return la(this.#e.label, e) || (e.fullscreen ? Va : Ba);
	}
	getAttrs(e) {
		return {
			"aria-label": this.getLabel(e),
			"aria-disabled": e.disabled ? "true" : void 0,
			hidden: e.hidden ? "" : void 0
		};
	}
	setMedia(e) {
		this.#t = e;
	}
	getState() {
		let e = this.#t, t = e.fullscreenAvailability;
		return this.state.patch({
			fullscreen: e.isFullscreen,
			availability: t,
			disabled: this.#e.disabled || t !== "available",
			hidden: t !== "available"
		}), this.state.patch({ label: G(this.getLabel(this.state.current)) }), this.state.current;
	}
	async toggle(e) {
		if (this.setMedia(e), !this.getState().disabled) return e.isFullscreen ? e.exitFullscreen() : e.requestFullscreen();
	}
}, Ua = {
	fullscreen: "data-fullscreen",
	availability: "data-availability",
	disabled: "data-disabled",
	hidden: "data-hidden"
};
e(class extends Ma {
	constructor(...e) {
		super(...e), this.core = new Ha(), this.stateAttrMap = Ua, this.mediaState = new W(this, V, Gi), this.hotkeyAction = "toggleFullscreen", this.#e = new H(this, {
			context: Zr,
			subscribe: !0
		});
	}
	static {
		this.tagName = "media-fullscreen-button";
	}
	#e;
	activate(e, t, n) {
		return n === "pointer" && this.#e.value?.container?.focus({ preventScroll: !0 }), this.core.toggle(e);
	}
});
// ../web/vendor/videojs/10.8.0/ui/pip-button.js
var Wa = "pip.", Ga = {
	key: `${Wa}enter`,
	text: "Enter picture-in-picture"
}, Ka = {
	key: `${Wa}exit`,
	text: "Exit picture-in-picture"
}, qa = class e {
	static defaultProps = {
		label: "",
		disabled: !1
	};
	state = U({
		pip: !1,
		availability: "unavailable",
		disabled: !0,
		hidden: !0,
		label: ""
	});
	#e = { ...e.defaultProps };
	#t = null;
	constructor(e) {
		e && this.setProps(e);
	}
	setProps(t) {
		this.#e = Y(t, e.defaultProps);
	}
	getLabel(e) {
		return la(this.#e.label, e) || (e.pip ? Ka : Ga);
	}
	getAttrs(e) {
		return {
			"aria-label": this.getLabel(e),
			"aria-disabled": e.disabled ? "true" : void 0,
			hidden: e.hidden ? "" : void 0
		};
	}
	setMedia(e) {
		this.#t = e;
	}
	getState() {
		let e = this.#t, t = e.pictureInPictureAvailability, n = e.isPictureInPicture || t === "available";
		return this.state.patch({
			pip: e.isPictureInPicture,
			availability: t,
			disabled: this.#e.disabled || !n,
			hidden: !n
		}), this.state.patch({ label: G(this.getLabel(this.state.current)) }), this.state.current;
	}
	async toggle(e) {
		if (this.setMedia(e), !this.getState().disabled) return e.isPictureInPicture ? e.exitPictureInPicture() : e.requestPictureInPicture();
	}
}, Ja = {
	pip: "data-pip",
	availability: "data-availability",
	disabled: "data-disabled",
	hidden: "data-hidden"
};
e(class extends Ma {
	constructor(...e) {
		super(...e), this.core = new qa(), this.stateAttrMap = Ja, this.mediaState = new W(this, V, Ki), this.hotkeyAction = "togglePictureInPicture";
	}
	static {
		this.tagName = "media-pip-button";
	}
	activate(e) {
		return this.core.toggle(e);
	}
});
// ../web/vendor/videojs/10.8.0/device-pixel-ratio-BHQMoAGQ.js
function Ya() {
	return globalThis.devicePixelRatio || 1;
}
// ../web/vendor/videojs/10.8.0/observe-elements-DVlFNzIr.js
function Xa(e, t) {
	if (typeof ResizeObserver > "u") return O;
	let n = new ResizeObserver(t), r = Symbol.iterator in Object(e) ? e : [e];
	for (let e of r) n.observe(e);
	return () => n.disconnect();
}
// ../web/vendor/videojs/10.8.0/data-Brsj9jWZ.js
function Za(e, t, n) {
	let r = n?.leading ?? !1, i = null, a, o = !1;
	function s() {
		i = setTimeout(() => {
			i = null, o && (o = !1, e(...a), s());
		}, t);
	}
	let c = (...n) => {
		if (a = n, r) i === null ? (e(...a), s()) : o = !0;
		else {
			if (i !== null) return;
			i = setTimeout(() => {
				i = null, e(...a);
			}, t);
		}
	};
	return c.cancel = () => {
		i !== null && (clearTimeout(i), i = null), o = !1;
	}, c;
}
function Qa(e, t, n) {
	let r;
	return r = n === "vertical" ? 1 - (e.clientY - t.top) / t.height : (e.clientX - t.left) / t.width, Number.isFinite(r) ? P(r * 100, 0, 100) : 0;
}
function $a(e) {
	let t = U({
		pointerPercent: 0,
		dragPercent: 0,
		dragging: !1,
		pointing: !1,
		focused: !1
	}), n = new AbortController(), r = e.changeThrottle ?? 0, i = !1, o = null, s = null, c = 0, l = 0, u = 0, d = null, f = !1, p = !1, m = r > 0 ? Za((t) => e.onValueChange?.(t), r, { leading: !0 }) : null;
	function h(t, n) {
		n && m ? m(t) : e.onValueChange?.(t);
	}
	function g() {
		if (a(s)) return;
		let t = s;
		s = null;
		try {
			e.getElement().releasePointerCapture(t);
		} catch {}
	}
	function _() {
		if (!i) return;
		let n = f && p, r = t.current.dragging;
		f || e.onValueCommit?.(u), i = !1, t.patch({
			dragging: !1,
			pointing: n
		}), r && e.onDragEnd?.(), e.onPressEnd?.(), f = !1, p = !1, v();
	}
	function v() {
		m?.cancel(), s = null, o = null;
	}
	let y = {
		onPointerDown(n) {
			if (e.isDisabled()) return;
			n.stopPropagation(), n.preventDefault();
			let r = e.getElement();
			o = r.getBoundingClientRect(), f = !1, p = !1, g(), s = n.pointerId, r.setPointerCapture(n.pointerId);
			let a = Qa(n, o, e.getOrientation());
			i = !0, c = n.clientX, l = n.clientY, u = a, d = a, t.patch({
				pointing: !0,
				pointerPercent: a,
				dragPercent: a
			}), e.onPressStart?.(), e.onValueChange?.(a), e.getThumbElement?.()?.focus({
				preventScroll: !0,
				focusVisible: !1
			});
		},
		onPointerMove(n) {
			if (e.isDisabled()) return;
			if (!a(s)) {
				if (n.pointerType !== "touch" && n.buttons === 0) {
					_();
					return;
				}
				let r = Qa(n, o, e.getOrientation()), i = !t.current.dragging;
				if (i && Math.hypot(n.clientX - c, n.clientY - l) < 3) return;
				u = r, d = r, t.patch({
					dragging: !0,
					dragPercent: r,
					pointerPercent: r
				}), i && e.onDragStart?.(), h(r, !0);
				return;
			}
			let r = Qa(n, e.getElement().getBoundingClientRect(), e.getOrientation());
			t.patch({
				pointing: !0,
				pointerPercent: r
			});
		},
		onPointerUp(t) {
			if (e.isDisabled() || (t.stopPropagation(), a(s))) return;
			let n = Qa(t, o, e.getOrientation());
			p = t.pointerType !== "touch" && ke(e.getElement(), t), m?.cancel(), e.onValueChange?.(n), e.onValueCommit?.(n), f = !0;
		},
		onPointerLeave() {
			a(s) && t.patch({ pointing: !1 });
		},
		onLostPointerCapture() {
			_();
		}
	}, b = {
		onKeyDownCapture(n) {
			if (e.isDisabled()) {
				n.key !== "Tab" && n.preventDefault();
				return;
			}
			let r = e.getStepPercent(), i = e.getLargeStepPercent(), o = gt(n.repeat && !a(d) ? d : e.getPercent(), r, 0), s = n.shiftKey ? i : r, c = null;
			switch (n.key) {
				case "ArrowRight":
					c = o + s;
					break;
				case "ArrowLeft":
					c = o - s;
					break;
				case "ArrowUp":
					c = o + s;
					break;
				case "ArrowDown":
					c = o - s;
					break;
				case "PageUp":
					c = o + i;
					break;
				case "PageDown":
					c = o - i;
					break;
				case "Home":
					c = 0;
					break;
				case "End": c = 100;
			}
			c !== null && (n.preventDefault(), c = P(c, 0, 100), d = c, t.patch({
				pointerPercent: c,
				dragPercent: c,
				pointing: !1
			}), e.onValueChange?.(c), e.onValueCommit?.(c));
		},
		onFocus() {
			t.patch({ focused: !0 });
		},
		onBlur() {
			t.patch({ focused: !1 });
		}
	};
	function x(t) {
		if (!e.adjustPercent || t.thumbAlignment !== "edge") return t;
		let n = e.getElement(), r = e.getThumbElement?.();
		if (!r) return t;
		let i = t.orientation === "horizontal", a = i ? r.offsetWidth : r.offsetHeight, o = i ? n.offsetWidth : n.offsetHeight;
		return {
			...t,
			fillPercent: e.adjustPercent(t.fillPercent, a, o),
			pointerPercent: e.adjustPercent(t.pointerPercent, a, o)
		};
	}
	let ee = null, S = null, C = null;
	function te(t) {
		let n = e.getElement();
		if (!n) return 0;
		if (n !== ee && (C?.(), ee = n, S = null, C = Xa(n, () => S = null)), !S) {
			let e = {
				width: n.offsetWidth,
				height: n.offsetHeight
			};
			if (!e.width && !e.height) return 0;
			S = e;
		}
		return t === "horizontal" ? S.width : S.height;
	}
	function w(e) {
		let t = te(e.orientation) * Ya();
		if (t <= 0) return e;
		let n = Math.round(e.fillPercent / 100 * t) / t * 100;
		return n === e.fillPercent ? e : {
			...e,
			fillPercent: n
		};
	}
	let ne = null;
	return e.onResize && (ne = Xa(e.getElement(), () => e.onResize())), {
		input: t,
		rootProps: y,
		rootStyle: {
			touchAction: "none",
			userSelect: "none"
		},
		thumbProps: b,
		adjustForAlignment: x,
		snapToPixels: w,
		destroy() {
			n.signal.aborted || (n.abort(), ne?.(), C?.(), g(), v());
		}
	};
}
var eo = class e {
	static defaultProps = {
		label: "",
		step: 1,
		largeStep: 10,
		orientation: "horizontal",
		disabled: !1,
		thumbAlignment: "center",
		value: 0,
		min: 0,
		max: 100
	};
	static defaultInput = {
		pointerPercent: 0,
		dragPercent: 0,
		dragging: !1,
		pointing: !1,
		focused: !1
	};
	#e = { ...e.defaultProps };
	#t = { ...e.defaultInput };
	get props() {
		return this.#e;
	}
	get input() {
		return this.#t;
	}
	constructor(e) {
		e && this.setProps(e);
	}
	setProps(t) {
		this.#e = Y(t, e.defaultProps);
	}
	setInput(e) {
		this.#t = e;
	}
	getSliderState(e) {
		let { orientation: t, disabled: n, thumbAlignment: r } = this.#e, { pointerPercent: i, dragging: a, pointing: o, focused: s } = this.#t;
		return {
			value: e,
			fillPercent: this.percentFromValue(e),
			pointerPercent: i,
			dragging: a,
			pointing: o,
			interactive: a || o || s,
			orientation: t,
			disabled: n,
			thumbAlignment: r
		};
	}
	getLabel(e) {
		return la(this.#e.label, e) || "";
	}
	getAttrs(e) {
		return {
			role: "slider",
			tabIndex: e.disabled ? -1 : 0,
			autoComplete: "off",
			"aria-label": this.getLabel(e),
			"aria-valuemin": this.#e.min,
			"aria-valuemax": this.#e.max,
			"aria-valuenow": e.value,
			"aria-orientation": e.orientation,
			"aria-disabled": e.disabled ? "true" : void 0
		};
	}
	valueFromPercent(e) {
		let { min: t, max: n, step: r } = this.#e;
		return gt(P(t + e / 100 * (n - t), t, n), r, t);
	}
	rawValueFromPercent(e) {
		let { min: t, max: n } = this.#e;
		return P(t + e / 100 * (n - t), t, n);
	}
	percentFromValue(e) {
		let { min: t, max: n } = this.#e;
		return ht(e, t, n);
	}
	getStepPercent() {
		let { step: e, min: t, max: n } = this.#e, r = n - t;
		return r > 0 ? e / r * 100 : 0;
	}
	getLargeStepPercent() {
		let { largeStep: e, min: t, max: n } = this.#e, r = n - t;
		return r > 0 ? e / r * 100 : 0;
	}
	adjustPercentForAlignment(e, t, n) {
		if (this.#e.thumbAlignment === "center" || n === 0) return e;
		let r = t / n * 100 / 2, i = r, a = 100 - r;
		return i + e / 100 * (a - i);
	}
}, to = {
	dragging: "data-dragging",
	pointing: "data-pointing",
	interactive: "data-interactive",
	orientation: "data-orientation",
	disabled: "data-disabled"
}, no = /* @__PURE__ */ new Map();
function ro(e, t, n) {
	if (e === "digital") {
		let e = new Intl.NumberFormat(n, { useGrouping: !1 }), r = new Intl.NumberFormat(n, {
			minimumIntegerDigits: 2,
			useGrouping: !1
		});
		return { format: (n) => {
			let i = `${r.format(n.minutes ?? 0)}:${r.format(n.seconds ?? 0)}`;
			return t === "always" || n.hours !== void 0 ? `${e.format(n.hours ?? 0)}:${i}` : i;
		} };
	}
	let r = [
		["hours", new Intl.NumberFormat(n, {
			style: "unit",
			unit: "hour",
			unitDisplay: e
		})],
		["minutes", new Intl.NumberFormat(n, {
			style: "unit",
			unit: "minute",
			unitDisplay: e
		})],
		["seconds", new Intl.NumberFormat(n, {
			style: "unit",
			unit: "second",
			unitDisplay: e
		})]
	], i = typeof Intl.ListFormat == "function" ? new Intl.ListFormat(n, {
		type: "unit",
		style: e
	}) : { format: (t) => [...t].join(e === "narrow" ? " " : ", ") };
	return { format: (e) => i.format(r.filter(([t]) => e[t] !== void 0).map(([t, n]) => n.format(e[t] ?? 0))) };
}
function io(e) {
	return e === void 0 ? "" : Array.isArray(e) ? e.join(":") : e;
}
function ao(e, t = "long", n) {
	let r = `${io(e)}:${t}:${n ?? ""}`, i = no.get(r);
	return i || (i = ro(t, n, e), no.set(r, i)), i;
}
var oo = /* @__PURE__ */ new Map();
function so(e) {
	let t = io(e), n = oo.get(t);
	if (!n) {
		let r = new Intl.NumberFormat(e, { useGrouping: !1 }).format(0);
		n = RegExp(`^${r}(?=\\p{Nd}\\D)`, "u"), oo.set(t, n);
	}
	return n;
}
function co(e) {
	return n(e) && Number.isFinite(e);
}
function lo(e, t, n) {
	if (!co(e)) return "0:00";
	let r = e < 0, i = Math.floor(Math.abs(e)), a = Math.floor(i / 3600), o = Math.floor(i % 3600 / 60), s = i % 60, c = co(t ?? 0) ? Math.abs(t ?? 0) : 0, l = Math.floor(c / 3600), u = Math.floor(c / 60 % 60), d = a > 0 || l > 0, f = d || u >= 10, p = d ? {
		hours: a,
		minutes: o,
		seconds: s
	} : {
		minutes: o,
		seconds: s
	}, { locale: m = "en" } = n ?? {}, h = ao(m, "digital", d ? "always" : "auto").format(p);
	return f || (h = h.replace(so(m), "")), `${r ? "-" : ""}${h}`;
}
function uo(e, t) {
	if (!co(e)) return "";
	let { locale: n = "en", style: r = "long", formatRemaining: i } = t ?? {}, a = e < 0, o = Math.floor(Math.abs(e)), s = Math.floor(o / 3600), c = Math.floor(o % 3600 / 60), l = o % 60, u = {};
	s > 0 && (u.hours = s), c > 0 && (u.minutes = c), (l > 0 || s === 0 && c === 0) && (u.seconds = l);
	let d = ao(n, r).format(u);
	return a ? i ? i(d) : ue(n) ? `${d} remaining` : d : d;
}
// ../web/vendor/videojs/10.8.0/css-vars-7FASVoTa.js
var fo = {
	fill: "--media-slider-fill",
	pointer: "--media-slider-pointer",
	buffer: "--media-slider-buffer"
};
function po(e) {
	return {
		[fo.fill]: `${e.fillPercent.toFixed(3)}%`,
		[fo.pointer]: `${e.pointerPercent.toFixed(3)}%`
	};
}
function mo(e) {
	return {
		...po(e),
		[fo.buffer]: `${e.bufferPercent.toFixed(3)}%`
	};
}
// ../web/vendor/videojs/10.8.0/time-DYSdevo1.js
var ho = "time.", go = {
	key: `${ho}position`,
	text: "{current} of {duration}"
}, _o = {
	key: `${ho}unknown`,
	text: "Media not loaded, unknown time."
}, Z = m(Symbol("@videojs/slider"));
// ../web/vendor/videojs/10.8.0/ui/time-slider.js
function vo(e) {
	let t = requestAnimationFrame(e);
	return () => cancelAnimationFrame(t);
}
function yo(e) {
	let t = U({ percent: void 0 }), n, r = !1, i = null;
	function a() {
		let o = i?.getAnimations?.().some((t) => "transitionProperty" in t && t.transitionProperty === e && t.playState !== "finished");
		r || o ? n = vo(a) : (n = void 0, t.patch({ percent: void 0 }));
	}
	function o(e) {
		n?.(), t.patch({ percent: e }), n = vo(a);
	}
	return {
		state: t,
		seek: o,
		update(e, n, a) {
			i = a, e && !r && t.current.percent === void 0 && o(n), r = e;
		},
		destroy() {
			n?.(), n = void 0, r = !1, i = null, t.patch({ percent: void 0 });
		}
	};
}
var bo = {
	key: "slider.seek",
	text: "Seek"
}, Q = class e extends eo {
	static defaultProps = {
		...eo.defaultProps,
		label: "",
		changeThrottle: 100,
		pauseOnDrag: !1
	};
	#e = { ...e.defaultProps };
	#t = null;
	#n;
	#r = !1;
	#i;
	constructor(e) {
		super(), e && this.setProps(e);
	}
	setProps(t) {
		this.#e = Y(t, e.defaultProps), super.setProps({
			...t,
			min: 0
		});
	}
	setMedia(e) {
		this.#t = e;
	}
	setFormatLocale(e) {
		this.#n !== e && (this.#i = void 0), this.#n = e;
	}
	getState() {
		let e = this.#t, { currentTime: t, seeking: n, buffered: r } = e, i = Je(e);
		super.setProps({
			...this.#e,
			disabled: this.#e.disabled || !Ye(e),
			min: 0,
			max: i
		});
		let a = super.getSliderState(t), o = ht(r.length > 0 ? r[r.length - 1][1] : 0, 0, i);
		return {
			...a,
			currentTime: t,
			duration: i,
			seeking: n,
			bufferPercent: o
		};
	}
	getLabel(e) {
		return super.getLabel(e) || bo;
	}
	#a(e) {
		return e.dragging ? this.rawValueFromPercent(e.pointerPercent) : e.value;
	}
	#o(e) {
		return this.#n === void 0 ? uo(e) : uo(e, { locale: this.#n });
	}
	getValueText(e) {
		return e.duration <= 0 ? _o : Number.isFinite(e.duration) ? go : this.getValueTextParams(e).current;
	}
	getValueTextParams(e) {
		let t = Math.floor(this.#a(e)), n = Math.floor(e.duration);
		if (this.#i && this.#i.current === t && this.#i.duration === n) return this.#i.params;
		let r = Number.isFinite(n) ? {
			current: this.#o(t),
			duration: this.#o(n)
		} : { current: this.#o(t) };
		return this.#i = {
			current: t,
			duration: n,
			params: r
		}, r;
	}
	startDrag(e) {
		this.#r = !1, this.#e.pauseOnDrag && e && !e.paused && (this.#r = !0, e.pause());
	}
	endDrag(e) {
		this.#r && e?.play().catch(() => {}), this.#r = !1;
	}
	getAttrs(e) {
		let t = super.getAttrs(e), n = this.#a(e);
		return {
			...t,
			"aria-valuenow": n,
			"aria-valuetext": this.getValueText(e)
		};
	}
}, xo = {
	...to,
	seeking: "data-seeking"
};
e(class extends T {
	constructor(...e) {
		super(...e), this.label = "", this.changeThrottle = Q.defaultProps.changeThrottle, this.step = Q.defaultProps.step, this.largeStep = Q.defaultProps.largeStep, this.orientation = Q.defaultProps.orientation, this.disabled = Q.defaultProps.disabled, this.thumbAlignment = Q.defaultProps.thumbAlignment, this.pauseOnDrag = Q.defaultProps.pauseOnDrag, this.#e = new Q(), this.#t = new W(this, V, Wi), this.#n = new _(this, { context: Z }), this.#r = new W(this, V, Ji), this.#i = new W(this, V, Ui), this.#a = new W(this, V, qi), this.#o = yo(fo.fill), this.#s = new Ri(this, Fi), this.#c = {}, this.#l = null, this.#u = null, this.#d = null;
	}
	static {
		this.tagName = "media-time-slider";
	}
	static {
		this.properties = {
			label: { type: String },
			changeThrottle: {
				type: Number,
				attribute: "change-throttle"
			},
			step: { type: Number },
			largeStep: {
				type: Number,
				attribute: "large-step"
			},
			orientation: { type: String },
			disabled: { type: Boolean },
			thumbAlignment: {
				type: String,
				attribute: "thumb-alignment"
			},
			pauseOnDrag: {
				type: Boolean,
				attribute: "pause-on-drag"
			}
		};
	}
	#e;
	#t;
	#n;
	#r;
	#i;
	#a;
	#o;
	#s;
	#c;
	#l;
	#u;
	#d;
	connectedCallback() {
		if (super.connectedCallback(), this.destroyed) return;
		this.#u = new AbortController();
		let e = this.#u.signal, t, n = (e) => {
			let t = this.#r.value;
			if (t) {
				let n = this.#e.rawValueFromPercent(e);
				this.#o.seek(e), t.seek(n);
			}
		};
		this.#l = $a({
			getElement: () => this,
			getThumbElement: () => this.querySelector("media-slider-thumb"),
			getOrientation: () => this.orientation,
			isDisabled: () => {
				let e = this.#r.value, t = this.#i.value;
				return this.disabled || !e || !Ye({
					...e,
					...t ?? {
						buffered: [],
						seekable: []
					}
				});
			},
			getPercent: () => {
				let e = this.#r.value;
				return e ? this.#e.percentFromValue(e.currentTime) : 0;
			},
			getStepPercent: () => this.#e.getStepPercent(),
			getLargeStepPercent: () => this.#e.getLargeStepPercent(),
			onValueChange: (e) => {
				this.#l?.input.current.dragging && e !== t && (t = e, n(e));
			},
			onValueCommit: (e) => {
				e !== t && n(e), t = void 0;
			},
			changeThrottle: this.changeThrottle,
			onPressStart: () => {
				this.#d ??= this.#t.value?.requestControlsLock() ?? null;
			},
			onPressEnd: () => this.#p(),
			onDragStart: () => {
				this.#e.startDrag(this.#a.value), this.dispatchEvent(new CustomEvent("drag-start", { bubbles: !0 }));
			},
			onDragEnd: () => {
				this.#e.endDrag(this.#a.value), this.dispatchEvent(new CustomEvent("drag-end", { bubbles: !0 }));
			},
			adjustPercent: (e, t, n) => this.#e.adjustPercentForAlignment(e, t, n),
			onResize: () => {
				this.thumbAlignment === "edge" && this.requestUpdate();
			}
		}), X(this, this.#l.rootProps, { signal: e }), Oe(this, this.#l.rootStyle), this.#l.input.subscribe(() => this.requestUpdate(), { signal: e }), this.#o.state.subscribe(() => this.requestUpdate(), { signal: e });
	}
	disconnectedCallback() {
		this.#p(), this.#f(), this.#o.destroy(), super.disconnectedCallback(), this.#u?.abort(), this.#u = null;
	}
	destroyCallback() {
		this.#p(), this.#f(), this.#o.destroy(), this.#l?.destroy(), super.destroyCallback();
	}
	#f() {
		this.#e.endDrag(this.#a.value);
	}
	#p() {
		this.#d?.(), this.#d = null;
	}
	willUpdate(e) {
		super.willUpdate(e), this.#e.setProps({
			label: this.label,
			changeThrottle: this.changeThrottle,
			step: this.step,
			largeStep: this.largeStep,
			orientation: this.orientation,
			disabled: this.disabled,
			thumbAlignment: this.thumbAlignment,
			pauseOnDrag: this.pauseOnDrag
		}), this.#e.setFormatLocale(this.#s.locale);
	}
	update(e) {
		if (super.update(e), !this.#l) return;
		let t = this.#r.value, n = this.#i.value;
		if (!t) {
			this.#o.destroy(), this.removeAttribute("data-playing");
			return;
		}
		this.#e.setInput(this.#l.input.current);
		let r = {
			...t,
			...n ?? {
				buffered: [],
				seekable: []
			}
		};
		this.#e.setMedia(r);
		let i = this.#l.snapToPixels(this.#e.getState());
		this.#o.update(i.seeking, i.fillPercent, this);
		let a = this.#o.state.current.percent;
		this.toggleAttribute("data-playing", Xe(this.#a.value) && !i.disabled && !i.dragging && !i.seeking && a === void 0);
		let o = a === void 0 || i.dragging || i.disabled ? i : {
			...i,
			fillPercent: a
		}, s = mo(this.#l.adjustForAlignment(o)), c = Object.fromEntries(Object.entries(s).filter(([e, t]) => this.#c[e] !== t));
		Oe(this, c), this.#c = s;
		let l = this.#e.getAttrs(i);
		J(this, i, xo), this.#n.setValue({
			state: i,
			stateAttrMap: xo,
			pointerValue: this.#e.rawValueFromPercent(i.pointerPercent),
			fillValue: this.#e.rawValueFromPercent(i.fillPercent),
			thumbAttrs: {
				...l,
				"aria-label": K(l["aria-label"], this.#s.value),
				"aria-valuetext": K(l["aria-valuetext"], this.#s.value, this.#e.getValueTextParams(i))
			},
			thumbProps: this.#l.thumbProps,
			formatValue: (e) => lo(e, i.duration, { locale: this.#s.locale })
		});
	}
});
// ../web/vendor/videojs/10.8.0/volume-bLkHAx2V.js
var So = "volume.", Co = {
	key: `${So}mutedValue`,
	text: "{percent}, muted"
}, wo = {
	key: `${So}label`,
	text: "Volume"
};
// ../web/vendor/videojs/10.8.0/ui/volume-slider.js
function To(e) {
	return { onWheel(t) {
		if (e.isDisabled()) return;
		let n = Math.sign(t.deltaY);
		if (n === 0) return;
		t.preventDefault();
		let r = e.getStepPercent(), i = P(e.getPercent() - n * r, 0, 100);
		e.onValueChange?.(i);
	} };
}
var Eo = /* @__PURE__ */ new Map();
function Do(e) {
	return e === void 0 ? "" : Array.isArray(e) ? e.join(":") : e;
}
function Oo(e) {
	let t = Do(e), n = Eo.get(t);
	if (!n) try {
		n = new Intl.NumberFormat(e, {
			style: "percent",
			maximumFractionDigits: 0
		}), Eo.set(t, n);
	} catch {
		return;
	}
	return n;
}
function ko(e) {
	return `${Math.round(Math.min(1, Math.max(0, e)) * 100)}%`;
}
function Ao(e, t) {
	let r = !n(e) || !Number.isFinite(e) ? 0 : Math.min(1, Math.max(0, e));
	try {
		let e = Oo(t) ?? Oo(void 0);
		if (e) return e.format(r);
	} catch {}
	return ko(r);
}
var $ = class e extends eo {
	static defaultProps = {
		...eo.defaultProps,
		label: "",
		step: 5,
		wheelStep: 5
	};
	#e = e.defaultProps.wheelStep;
	#t = null;
	#n;
	constructor(e) {
		super(), e && this.setProps(e);
	}
	setProps(t) {
		let n = Y(t, e.defaultProps);
		this.#e = n.wheelStep, super.setProps(n);
	}
	setMedia(e) {
		this.#t = e;
	}
	setFormatLocale(e) {
		this.#n = e;
	}
	getState() {
		let e = this.#t, { volume: t, muted: n } = e, r = n || t === 0, { dragging: i, dragPercent: a } = this.input, o = t * 100, s = i ? this.valueFromPercent(a) : o, c = super.getSliderState(s), l = e.volumeAvailability;
		return {
			...c,
			disabled: c.disabled || l !== "available",
			fillPercent: r ? 0 : c.fillPercent,
			volume: t,
			muted: r,
			availability: l,
			hidden: l !== "available"
		};
	}
	getWheelStepPercent() {
		let { min: e, max: t } = this.props, n = t - e;
		return n > 0 ? this.#e / n * 100 : 0;
	}
	getLabel(e) {
		return super.getLabel(e) || wo;
	}
	getValueText(e) {
		return e.muted ? Co : this.getValueTextParams(e).percent;
	}
	getValueTextParams(e) {
		return { percent: Ao(e.value / 100, this.#n) };
	}
	getAttrs(e) {
		return {
			...super.getAttrs(e),
			"aria-valuetext": this.getValueText(e)
		};
	}
}, jo = {
	...to,
	availability: "data-availability",
	hidden: "data-hidden"
};
e(class extends T {
	constructor(...e) {
		super(...e), this.label = "", this.step = $.defaultProps.step, this.largeStep = $.defaultProps.largeStep, this.wheelStep = $.defaultProps.wheelStep, this.orientation = $.defaultProps.orientation, this.disabled = $.defaultProps.disabled, this.thumbAlignment = $.defaultProps.thumbAlignment, this.#e = new $(), this.#t = new W(this, V, Wi), this.#n = new _(this, { context: Z }), this.#r = new W(this, V, Yi), this.#i = new Ri(this, Fi), this.#a = null, this.#o = null, this.#s = null;
	}
	static {
		this.tagName = "media-volume-slider";
	}
	static {
		this.properties = {
			label: { type: String },
			step: { type: Number },
			largeStep: {
				type: Number,
				attribute: "large-step"
			},
			wheelStep: {
				type: Number,
				attribute: "wheel-step"
			},
			orientation: { type: String },
			disabled: { type: Boolean },
			thumbAlignment: {
				type: String,
				attribute: "thumb-alignment"
			}
		};
	}
	#e;
	#t;
	#n;
	#r;
	#i;
	#a;
	#o;
	#s;
	connectedCallback() {
		if (super.connectedCallback(), this.destroyed) return;
		this.#o = new AbortController();
		let e = this.#o.signal, t = () => {
			let e = this.#r.value;
			return this.disabled || !e || e.volumeAvailability !== "available";
		}, n = () => (this.#r.value?.volume ?? 0) * 100, r = () => this.#e.getStepPercent(), i = (e) => this.#l(e);
		this.#a = $a({
			getElement: () => this,
			getThumbElement: () => this.querySelector("media-slider-thumb"),
			getOrientation: () => this.orientation,
			isDisabled: t,
			getPercent: n,
			getStepPercent: r,
			getLargeStepPercent: () => this.#e.getLargeStepPercent(),
			onValueChange: i,
			onValueCommit: i,
			onPressStart: () => {
				this.#s ??= this.#t.value?.requestControlsLock() ?? null;
			},
			onPressEnd: () => this.#c(),
			onDragStart: () => {
				this.dispatchEvent(new CustomEvent("drag-start", { bubbles: !0 }));
			},
			onDragEnd: () => {
				this.dispatchEvent(new CustomEvent("drag-end", { bubbles: !0 }));
			},
			adjustPercent: (e, t, n) => this.#e.adjustPercentForAlignment(e, t, n),
			onResize: () => {
				this.thumbAlignment === "edge" && this.requestUpdate();
			}
		});
		let a = To({
			isDisabled: t,
			getPercent: n,
			getStepPercent: () => this.#e.getWheelStepPercent(),
			onValueChange: (e) => this.#r.value?.setVolume(this.#e.rawValueFromPercent(e) / 100)
		});
		X(this, this.#a.rootProps, { signal: e }), X(this, a, { signal: e }), Oe(this, this.#a.rootStyle), this.#a.input.subscribe(() => this.requestUpdate(), { signal: e });
	}
	disconnectedCallback() {
		this.#c(), super.disconnectedCallback(), this.#o?.abort(), this.#o = null;
	}
	destroyCallback() {
		this.#c(), this.#a?.destroy(), super.destroyCallback();
	}
	#c() {
		this.#s?.(), this.#s = null;
	}
	willUpdate(e) {
		super.willUpdate(e), this.#e.setProps(this), this.#e.setFormatLocale(this.#i.locale);
	}
	update(e) {
		if (super.update(e), !this.#a) return;
		let t = this.#r.value;
		if (!t) return;
		this.#e.setInput(this.#a.input.current), this.#e.setMedia(t);
		let n = this.#e.getState(), r = po(this.#a.adjustForAlignment(n)), i = this.#e.getAttrs(n);
		Oe(this, r), J(this, n, jo), X(this, { hidden: n.hidden ? "" : void 0 }), this.#n.setValue({
			state: n,
			stateAttrMap: jo,
			pointerValue: this.#e.valueFromPercent(n.pointerPercent),
			thumbAttrs: {
				...i,
				"aria-label": K(i["aria-label"], this.#i.value),
				"aria-valuetext": K(i["aria-valuetext"], this.#i.value, this.#e.getValueTextParams(n))
			},
			thumbProps: this.#a.thumbProps,
			formatValue: (e) => `${Math.round(e)}%`
		});
	}
	#l(e) {
		this.#r.value?.setVolume(this.#e.valueFromPercent(e) / 100);
	}
});
// ../web/vendor/videojs/10.8.0/context-part-element-BvXj2kp-.js
var Mo = class extends T {
	connectedCallback() {
		super.connectedCallback(), this.#e();
	}
	update(e) {
		super.update(e), this.#e();
	}
	#e() {
		let e = this.consumer.value;
		e && J(this, e.state, e.stateAttrMap);
	}
};
// ../web/vendor/videojs/10.8.0/locales/zh-CN.js
e(class extends Mo {
	constructor(...e) {
		super(...e), this.consumer = new H(this, {
			context: Z,
			subscribe: !0
		});
	}
	static {
		this.tagName = "media-slider-track";
	}
}), e(class extends Mo {
	constructor(...e) {
		super(...e), this.consumer = new H(this, {
			context: Z,
			subscribe: !0
		});
	}
	static {
		this.tagName = "media-slider-fill";
	}
}), e(class extends Mo {
	constructor(...e) {
		super(...e), this.consumer = new H(this, {
			context: Z,
			subscribe: !0
		});
	}
	static {
		this.tagName = "media-slider-buffer";
	}
}), e(class extends T {
	static {
		this.tagName = "media-slider-thumb";
	}
	#e = new H(this, {
		context: Z,
		subscribe: !0
	});
	#t = null;
	#n = !1;
	connectedCallback() {
		super.connectedCallback(), this.#t = new AbortController(), this.#n = !1;
	}
	disconnectedCallback() {
		super.disconnectedCallback(), this.#t?.abort(), this.#t = null, this.#n = !1;
	}
	update(e) {
		super.update(e);
		let t = this.#e.value;
		t && (!this.#n && this.#t && (X(this, t.thumbProps, { signal: this.#t.signal }), this.#n = !0), X(this, t.thumbAttrs), J(this, t.state, t.stateAttrMap));
	}
}), e(class extends T {
	constructor(...e) {
		super(...e), this.type = "current", this.#e = new H(this, {
			context: Z,
			subscribe: !0
		});
	}
	static {
		this.tagName = "media-slider-value";
	}
	static {
		this.properties = { type: { type: String } };
	}
	#e;
	connectedCallback() {
		super.connectedCallback(), this.setAttribute("aria-live", "off");
	}
	update(e) {
		super.update(e);
		let t = this.#e.value;
		if (!t) return;
		let n = this.type === "pointer" ? t.pointerValue : t.state.value, r = t.formatValue ? t.formatValue(n, this.type) : String(Math.round(n));
		this.textContent !== r && (this.textContent = r), J(this, t.state, t.stateAttrMap);
	}
}), ye("zh-CN", {
	buttons: {
		play: "播放",
		pause: "暂停",
		replay: "重新播放",
		mute: "静音",
		unmute: "取消静音"
	},
	seek: {
		forward: "快进 {seconds} 秒",
		backward: "快退 {seconds} 秒"
	},
	fullscreen: {
		enter: "全屏",
		exit: "退出全屏"
	},
	captions: {
		enable: "开启字幕",
		disable: "关闭字幕"
	},
	pip: {
		enter: "画中画",
		exit: "退出画中画"
	},
	live: {
		playing: "正在直播",
		seekToEdge: "跳转到直播",
		badge: "直播"
	},
	cast: {
		start: "开始投屏",
		stop: "停止投屏",
		connecting: "正在连接"
	},
	airplay: {
		start: "启动 AirPlay",
		stop: "停止 AirPlay"
	},
	slider: { seek: "定位" },
	time: {
		current: "当前时间",
		duration: "时长",
		remaining: "剩余时间",
		elapsedSuffix: "已播放时间 {duration}",
		durationSuffix: "时长 {duration}",
		remainingSuffix: "剩余 {duration}",
		showElapsed: "显示已播放时间，{duration}。",
		showDuration: "显示时长，{duration}。",
		showRemaining: "显示剩余时间，{duration}。",
		toggleElapsed: "在已播放时间和剩余时间之间切换。",
		toggleDuration: "在时长和剩余时间之间切换。",
		position: "{current}，总时长 {duration}",
		unknown: "媒体未加载，时间未知。"
	},
	playback: { rate: "播放速度，{rate}" },
	volume: {
		mutedValue: "{percent}，已静音",
		muted: "已静音",
		label: "音量",
		value: "音量 {value}"
	},
	status: {
		captionsOn: "字幕已开启",
		captionsOff: "字幕已关闭",
		paused: "已暂停",
		playing: "正在播放",
		fullscreen: "全屏",
		pip: "画中画",
		exitPip: "退出画中画",
		seekedTo: "已跳转至 {time}"
	},
	container: { label: "媒体播放器" },
	errors: {
		aborted: "您在媒体播放完成前停止了播放。",
		network: "由于网络或服务器问题，无法加载此媒体。",
		decode: "无法播放此媒体。文件可能已损坏，或您的浏览器可能不支持其格式。",
		source: "无法加载此媒体。媒体可能已不可用，或您的浏览器可能不支持其格式。",
		encrypted: "无法播放此媒体，因为无法解密。",
		unplayable: "播放器不支持此媒体。",
		title: "出现问题。",
		unexpected: "发生了意外错误。"
	},
	common: {
		empty: "",
		ok: "关闭"
	},
	menu: {
		settings: "设置",
		quality: "画质",
		audio: "音频",
		default: "默认",
		speed: "速度",
		captions: "字幕",
		playbackRate: "播放速度",
		customRate: "自定义，{rate}",
		back: "返回",
		off: "关闭",
		auto: "自动",
		autoWithLabel: "自动（{label}）",
		subtitles: "字幕"
	}
});
export { nr as J, $i as a, f as d, Vi as e, D as e$1, p as e$2, t as e$3, e as e$4, Qi as i, Ie as i$1, Ve as l, u as l$1, Xr as n, Ee as n$1, se as n$2, Ge as o, s as o$1, k as r, i as r$1, Ue as t };

//# debugId=30050fa4-0d4b-40aa-83c7-a1ae87e2db5d