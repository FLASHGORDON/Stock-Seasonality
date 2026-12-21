// Übersicht desktop widget for Stock Seasonality.
// Shows the compact /widget page from the local dashboard server (started at login by the LaunchAgent).
// Drag it by the header strip; the position is remembered. Double-click the header to reset it to the top right.
// Resize it from the bottom-right corner; the size is remembered. Double-click the corner to reset the size.
// Installed by macos/install.sh into ~/Library/Application Support/Übersicht/widgets/.
import { run } from "uebersicht";

const URL = "http://127.0.0.1:8060";
const W = 340, H = 680, MARGIN = 22, TOP = 36, HANDLE = 34;
const KEY = "stock-seasonality-widget-pos";
const SIZE_KEY = "stock-seasonality-widget-size";
const MIN_W = 280, MIN_H = 320, GRIP = 16;

// Only checks that the server is up; the embedded page refreshes its own data.
export const command = `curl -s -o /dev/null -m 3 -w '%{http_code}' ${URL}/widget`;
export const refreshFrequency = 30 * 1000;

// The embedded page can't open windows from inside Übersicht, so it posts the links it wants opened (news stories,
// "Full analysis") here. Only web links from our own server's page are accepted; the URL is single-quoted for the
// shell, and quotes, backslashes and whitespace are refused so it can't break out.
const SAFE_URL = /^https?:\/\/[^\s'"\\`$]+$/;
// Übersicht hot-reloads this file into the same page, so swap out the previous version's listener rather than add another.
function onMessage(e) {
  const d = e.data || {};
  if (e.origin !== URL) return;
  if (d.type === "stock-seasonality:ready") { window.__stockSeasonalityReady = Date.now(); return; }  // see healFrame
  if (d.type !== "stock-seasonality:open" || typeof d.url !== "string") return;
  if (d.url.length > 2000 || !SAFE_URL.test(d.url)) return;
  run(`/usr/bin/open '${d.url}'`);
}
window.removeEventListener("message", window.__stockSeasonalityOnMessage);
window.__stockSeasonalityOnMessage = onMessage;
window.addEventListener("message", onMessage);

// Self-heal: if the frame ever loads something other than the widget page (it announced nothing just before this
// load event), point it back at the widget. At most once every 10 seconds, so a broken page can't loop.
let lastHeal = 0;
function healFrame(e) {
  const frame = e.currentTarget;
  // Check a moment later: the announcement and the load event can arrive in either order.
  setTimeout(() => {
    if (Date.now() - (window.__stockSeasonalityReady || 0) < 10000 || Date.now() - lastHeal < 10000) return;
    lastHeal = Date.now();
    frame.src = `${URL}/widget`;
  }, 1500);
}

// The widget root is a zero-size anchor; the panel itself is position:fixed so it can go anywhere on screen.
export const className = `top: 0; left: 0; font-family: system-ui, -apple-system, sans-serif;`;

// Kept in memory, like the position, so the 30-second re-render never undoes a resize.
const clampSize = ({ w, h }) => ({
  w: Math.round(Math.min(Math.max(w, MIN_W), window.innerWidth)),
  h: Math.round(Math.min(Math.max(h, MIN_H), window.innerHeight)),
});
let size = (() => {
  try { const s = JSON.parse(localStorage.getItem(SIZE_KEY)); if (s && Number.isFinite(s.w)) return clampSize(s); } catch (e) { /* none saved */ }
  return { w: W, h: H };
})();
const saveSize = () => { try { localStorage.setItem(SIZE_KEY, JSON.stringify(size)); } catch (e) { /* ignore */ } };

const defaultPos = () => ({ x: window.innerWidth - size.w - MARGIN, y: TOP });
const clamp = ({ x, y }) => ({
  x: Math.round(Math.min(Math.max(x, 0), window.innerWidth - 80)),
  y: Math.round(Math.min(Math.max(y, 0), window.innerHeight - HANDLE)),
});
// Kept in memory so the 30-second re-render never snaps the panel back mid-drag.
let pos = (() => {
  try { const p = JSON.parse(localStorage.getItem(KEY)); if (p && Number.isFinite(p.x)) return clamp(p); } catch (e) { /* none saved */ }
  return defaultPos();
})();
const savePos = () => { try { localStorage.setItem(KEY, JSON.stringify(pos)); } catch (e) { /* ignore */ } };

function startDrag(e) {
  if (e.button !== 0) return;
  e.preventDefault();
  const grip = e.currentTarget;          // capture now: React may recycle the event object after this handler
  const box = grip.parentElement;
  const frame = box.querySelector("iframe");
  const dx = e.clientX - pos.x, dy = e.clientY - pos.y;
  if (frame) frame.style.pointerEvents = "none";  // otherwise the iframe swallows mousemove when the cursor crosses it
  box.style.cursor = grip.style.cursor = "grabbing";
  const move = (ev) => {
    pos = clamp({ x: ev.clientX - dx, y: ev.clientY - dy });
    box.style.left = `${pos.x}px`;
    box.style.top = `${pos.y}px`;
  };
  const up = () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    if (frame) frame.style.pointerEvents = "";
    box.style.cursor = "";
    grip.style.cursor = "grab";
    savePos();
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

function startResize(e) {
  if (e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();
  const box = e.currentTarget.parentElement;
  const frame = box.querySelector("iframe");
  const x0 = e.clientX, y0 = e.clientY, start = { ...size };
  if (frame) frame.style.pointerEvents = "none";  // same reason as in startDrag
  document.body.style.cursor = "nwse-resize";
  const move = (ev) => {
    size = clampSize({ w: start.w + ev.clientX - x0, h: start.h + ev.clientY - y0 });
    box.style.width = `${size.w}px`;
    box.style.height = `${size.h}px`;
  };
  const up = () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    if (frame) frame.style.pointerEvents = "";
    document.body.style.cursor = "";
    saveSize();
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

function resetSize(e) {
  size = { w: W, h: H };
  const box = e.currentTarget.parentElement;
  box.style.width = `${size.w}px`;
  box.style.height = `${size.h}px`;
  saveSize();
}

function resetPos(e) {
  pos = defaultPos();
  const box = e.currentTarget.parentElement;
  box.style.left = `${pos.x}px`;
  box.style.top = `${pos.y}px`;
  savePos();
}

// Focus cover. Übersicht's window sits on the desktop; once you click another app it stops passing scrolls and clicks
// into the iframe (until something outside the iframe, like the header, is clicked to focus it again). While the
// window is unfocused, a transparent cover lies over the iframe: it scrolls the page under the cursor via postMessage,
// and a click on it focuses the window, removes the cover and passes the click through, so one click is enough.
let focused = document.hasFocus();
const syncCover = () => {
  const c = document.getElementById("stock-seasonality-cover");
  if (c) c.style.display = focused ? "none" : "block";
};
function onFocusChange() {
  // A click inside the iframe blurs this window too, but hasFocus() stays true then; check once focus has settled.
  setTimeout(() => { focused = document.hasFocus(); syncCover(); }, 0);
}
for (const t of ["focus", "blur"]) {
  window.removeEventListener(t, window.__stockSeasonalityOnFocus);
  window.addEventListener(t, onFocusChange);
}
window.__stockSeasonalityOnFocus = onFocusChange;

// Hover to activate. Übersicht is a background app, so macOS only makes it active when you click it, and until then
// clicks never reach the page. Pointing at the widget for a moment now activates Übersicht (NSRunningApplication, not
// an Apple event, so no permission prompt), so the first click lands on the button under it.
const ACTIVATE = `osascript -l JavaScript -e 'ObjC.import("AppKit"); `
  + `const a = $.NSRunningApplication.runningApplicationsWithBundleIdentifier("tracesOf.Uebersicht"); `
  + `if (a.count) a.objectAtIndex(0).activateWithOptions(0);'`;
const HOVER_MS = 150;  // a pointer just passing over doesn't take focus from the app you're typing in
let hoverTimer = null, lastActivate = 0;
function onHover() {
  focused = document.hasFocus();  // re-check: a stale "focused" left the cover off while clicks weren't arriving
  syncCover();
  if (focused || hoverTimer) return;
  hoverTimer = setTimeout(() => {
    hoverTimer = null;
    if (document.hasFocus() || Date.now() - lastActivate < 1500) return;
    lastActivate = Date.now();
    Promise.resolve(run(ACTIVATE)).catch(() => {}).then(() => { window.focus(); onFocusChange(); });
  }, HOVER_MS);
}
function onLeave() {
  clearTimeout(hoverTimer);
  hoverTimer = null;
}

function toFrame(e, msg) {
  const frame = e.currentTarget.parentElement.querySelector("iframe");
  if (!frame || !frame.contentWindow) return;
  const r = frame.getBoundingClientRect();
  frame.contentWindow.postMessage({ ...msg, x: e.clientX - r.left, y: e.clientY - r.top }, URL);
}
const coverWheel = (e) => toFrame(e, { type: "stock-seasonality:wheel", dx: e.deltaX, dy: e.deltaY });
function coverClick(e) {
  if (e.button !== 0) return;
  e.preventDefault();
  toFrame(e, { type: "stock-seasonality:click" });
  focused = true;           // the click focuses Übersicht's window; the focus event confirms it
  syncCover();
}

// No backdrop-filter: macOS draws a backdrop blur only while Übersicht's window is active, so the panel used to turn
// see-through whenever you clicked another app. A fixed tint looks the same focused or not. It sits under the page's
// own rgba(22,22,24,0.72) panel, giving about 87% opacity in all.
const panel = (p) => ({
  position: "fixed", left: p.x, top: p.y, width: size.w, height: size.h, borderRadius: 14, overflow: "hidden",
  background: "rgba(22,22,24,0.55)",
});
const handle = {
  position: "absolute", top: 0, left: 0, right: 160, height: HANDLE, cursor: "grab", zIndex: 2,
};
// Bottom-right corner grip: two short diagonal strokes, drawn above the iframe.
const grip = {
  position: "absolute", right: 0, bottom: 0, width: GRIP, height: GRIP, cursor: "nwse-resize", zIndex: 3,
  borderBottomRightRadius: 14,
  background: "linear-gradient(135deg, transparent 55%, rgba(255,255,255,0.35) 55%, rgba(255,255,255,0.35) 62%, "
    + "transparent 62%, transparent 75%, rgba(255,255,255,0.35) 75%, rgba(255,255,255,0.35) 82%, transparent 82%)",
};
const btn = {
  position: "absolute", top: 8, right: 12, padding: "2px 8px", borderRadius: 7, cursor: "pointer", zIndex: 3,
  font: "600 11px system-ui", color: "#f3f2ee", background: "rgba(255,255,255,0.12)", border: 0,
};

export const render = ({ output }) => {
  const up = String(output || "").trim() === "200";
  return (
    <div style={panel(pos)} onMouseEnter={onHover} onMouseLeave={onLeave}>
      <div style={handle} onMouseDown={startDrag} onDoubleClick={resetPos}
           title="Drag to move · double-click to reset position" />
      {up ? (
        <iframe src={`${URL}/widget`} title="Stock Seasonality" onLoad={healFrame}
                style={{ border: 0, width: "100%", height: "100%", background: "transparent", colorScheme: "dark" }} />
      ) : null}
      {up ? (
        <div id="stock-seasonality-cover" onWheel={coverWheel} onMouseDown={coverClick} onMouseMove={onHover}
             style={{ position: "absolute", inset: 0, zIndex: 1, display: focused ? "none" : "block" }} />
      ) : (
        <div style={{ padding: 16, color: "#bdbbb4", font: "12.5px system-ui", background: "rgba(22,22,24,0.72)",
                      borderRadius: 14, height: "100%" }}>
          <b style={{ color: "#f3f2ee" }}>Stock Seasonality</b><br />
          Waiting for the dashboard server on {URL}…<br />
          <span style={{ fontSize: 11 }}>Log: ~/Library/Logs/Stock Seasonality.log</span>
        </div>
      )}
      <div style={grip} onMouseDown={startResize} onDoubleClick={resetSize}
           title="Drag to resize · double-click to reset size" />
      <button style={btn} onClick={() => run(`open ${URL}/`)} title="Open the full dashboard">Open ↗</button>
    </div>
  );
};
