// Übersicht desktop widget for Stock Seasonality.
// Shows the compact /widget page from the local dashboard server (started at login by the LaunchAgent).
// Drag it by the header strip; the position is remembered. Double-click the header to reset it to the top right.
// Installed by macos/install.sh into ~/Library/Application Support/Übersicht/widgets/.
import { run } from "uebersicht";

const URL = "http://127.0.0.1:8060";
const W = 340, H = 600, MARGIN = 22, TOP = 36, HANDLE = 34;
const KEY = "stock-seasonality-widget-pos";

// Only checks that the server is up; the embedded page refreshes its own data.
export const command = `curl -s -o /dev/null -m 3 -w '%{http_code}' ${URL}/widget`;
export const refreshFrequency = 30 * 1000;

// The widget root is a zero-size anchor; the panel itself is position:fixed so it can go anywhere on screen.
export const className = `top: 0; left: 0; font-family: system-ui, -apple-system, sans-serif;`;

const defaultPos = () => ({ x: window.innerWidth - W - MARGIN, y: TOP });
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

function resetPos(e) {
  pos = defaultPos();
  const box = e.currentTarget.parentElement;
  box.style.left = `${pos.x}px`;
  box.style.top = `${pos.y}px`;
  savePos();
}

const panel = (p) => ({
  position: "fixed", left: p.x, top: p.y, width: W, height: H, borderRadius: 14, overflow: "hidden",
  WebkitBackdropFilter: "blur(18px) saturate(1.4)", backdropFilter: "blur(18px) saturate(1.4)",
});
const handle = {
  position: "absolute", top: 0, left: 0, right: 64, height: HANDLE, cursor: "grab", zIndex: 2,
};
const btn = {
  position: "absolute", top: 8, right: 12, padding: "2px 8px", borderRadius: 7, cursor: "pointer", zIndex: 3,
  font: "600 11px system-ui", color: "#f3f2ee", background: "rgba(255,255,255,0.12)", border: 0,
};

export const render = ({ output }) => {
  const up = String(output || "").trim() === "200";
  return (
    <div style={panel(pos)}>
      <div style={handle} onMouseDown={startDrag} onDoubleClick={resetPos}
           title="Drag to move · double-click to reset position" />
      {up ? (
        <iframe src={`${URL}/widget`} title="Stock Seasonality"
                style={{ border: 0, width: "100%", height: "100%", background: "transparent", colorScheme: "dark" }} />
      ) : (
        <div style={{ padding: 16, color: "#bdbbb4", font: "12.5px system-ui", background: "rgba(22,22,24,0.72)",
                      borderRadius: 14, height: "100%" }}>
          <b style={{ color: "#f3f2ee" }}>Stock Seasonality</b><br />
          Waiting for the dashboard server on {URL}…<br />
          <span style={{ fontSize: 11 }}>Log: ~/Library/Logs/stock-seasonality.log</span>
        </div>
      )}
      <button style={btn} onClick={() => run(`open ${URL}/`)} title="Open the full dashboard">Open ↗</button>
    </div>
  );
};
