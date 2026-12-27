// The 3D news tree on the Today and News pages, hanging from the top: your stocks fork into companies, and each company's last two weeks fork into
// days and stories, the newest nearest the company. It's drawn as nerve fibers: every story is a few strands that run all
// the way from the top, so a limb is as thick as the news it carries. Pointing at a story lights its strands.
// The headlines stand in columns beside the chosen company, and the List button shows the same stories as text.
// Uses app.js's and research.js's helpers ($, api, esc, itemHtml).
import * as T from "/static/vendor/three.bundle.js";

const GOLDEN = 2.39996;                          // the angle between stories, so none hangs right under the last
const SIZE = { high: 0.34, medium: 0.26 };       // more important, bigger end and more strands
const STRANDS = { high: 8, medium: 6 };
const COLOR = { root: "#dbeaff", fresh: "#6fe6ff", mid: "#5a8dff", old: "#7a55d6", good: "#4fe0a0", bad: "#ff6f7d", aside: "#4d5a75" };
const REFRESH = 5 * 60 * 1000, WAITING = 30 * 1000;
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const narrow = matchMedia("(max-width: 760px)");
const small = () => narrow.matches && !st.compact;       // the News page on a phone: the headlines are in the list below

const st = { days: 14, aside: false, ratings: true, extra: [], data: null, focus: null, sel: null, hover: null, point: null, compact: false, big: false, wanted: null, run: 0, timer: 0 };
let el, gl, trees = new Map(), leaves = [], root = null, flight = null, queued = false, seen = true, grown = 0;

// ---------------------------------------------------------------- the card
export function open() {
  if (!el) build();
  load();
}

/** Another page has it now. Compact is the Today page's: only `sym`, always close up, its headlines in one column. */
export function host(compact, sym) {
  Object.assign(st, { compact, sel: null, focus: null, wanted: sym });
  if (!el) build();
  enlarge(false);
  el.classList.toggle("compact", compact);
  el.classList.add("busy");
  load();
}

/** Turn to one company, adding it if it isn't there: the search box and the stock chips call this. */
export function show(sym) {
  if (st.compact && el && st.wanted === sym) return;
  st.wanted = sym;
  if (!el) return open();
  if (st.compact) { st.sel = null; unfold(); el.classList.add("busy"); return load(); }
  if (trees.has(sym)) { st.wanted = null; return focus(sym); }
  st.extra = [...new Set([...st.extra, sym])];
  load();
}

/** Back to every company. */
export function all() {
  st.wanted = null;
  if (el && st.data) focus(null);
}

/** From the list beside the tree: light this story and its company, and let the rest step back. The view stays put. */
export function point(id) {
  if (st.point === id) return;
  st.point = id;
  if (gl) draw();
}
/** ... and when it's clicked: turn to its company and open it there. A second click goes back to the whole tree. */
export function pick(id) {
  if (st.sel === id) { select(id); focus(null); } else select(id);
}

/** The whole window, or back to its pane. What's behind is out of reach meanwhile. */
function enlarge(on) {
  if (st.big === on) return;
  st.big = on;
  el.classList.toggle("full", on);
  document.documentElement.classList.toggle("tree-big", on);
  document.querySelectorAll("site-shell, #news-form, #news-out, #news-company, #news-letters, .foot").forEach((x) => (x.inert = on));
  const b = el.querySelector("#tree-big");
  b.textContent = on ? "Shrink" : "Enlarge";
  b.setAttribute("aria-pressed", String(on));
}

function build() {
  el = $("#news-tree");
  el.innerHTML = `
    <div class="tree-stage" tabindex="-1"><svg class="tree-lines" aria-hidden="true"><path/><path class="on"/></svg><div class="tree-labels"></div><p class="tree-msg">Growing the tree…</p></div>
    <div class="tree-head">
      <div><h2>News tree</h2><div class="sub" id="tree-sub"></div></div>
      <button type="button" class="secondary sm" data-co="" id="tree-back" hidden>Show all</button>
      <button type="button" class="secondary sm" data-newsym="" id="tree-brief" hidden>Brief</button>
      <button type="button" class="secondary sm" id="tree-big" aria-pressed="false">Enlarge</button>
      <label title="Upgrades, downgrades, target changes and new coverage from the last 90 days"><input type="checkbox" id="tree-ratings" checked> Broker ratings</label>
      <label><input type="checkbox" id="tree-aside"> Stories set aside</label>
      <div class="seg" role="group" aria-label="How far back"><button type="button" data-days="7" aria-pressed="false">1 week</button><button type="button" data-days="14" aria-pressed="true">2 weeks</button></div>
    </div>
    <p class="tree-key"><span><i class="age" style="background:linear-gradient(90deg,${COLOR.fresh},${COLOR.mid},${COLOR.old})"></i>new to old</span>
      <span><i style="background:${COLOR.good}"></i>broker raised</span><span><i style="background:${COLOR.bad}"></i>broker cut</span><span>bigger = matters more</span></p>
    <div class="tree-zoom"><button type="button" data-zoom="0.8" aria-label="Zoom in">+</button><button type="button" data-zoom="1.25" aria-label="Zoom out">−</button></div>
    <div class="tree-list" tabindex="0" aria-label="Stories, newest first" hidden></div>`;
  try { gl = stage(el.querySelector(".tree-stage")); }
  catch (e) {
    console.warn("No WebGL:", e);
    message("This browser can't draw 3D here. The stories are in the list.");
    el.querySelector(".tree-zoom").hidden = el.querySelector(".tree-key").hidden = true;
  }

  el.addEventListener("click", (e) => {
    const d = e.target.closest("[data-days]"), z = e.target.closest("[data-zoom]"), co = e.target.closest("[data-co]");
    const li = e.target.closest(".tree-list .desk-item"), leaf = e.target.closest("[data-story]");
    if (d) {
      st.days = +d.dataset.days;
      el.querySelectorAll("[data-days]").forEach((b) => b.setAttribute("aria-pressed", String(b === d)));
      load();
    } else if (z) zoom(+z.dataset.zoom);
    else if (e.target.closest("#tree-big")) enlarge(!st.big);
    else if (e.target.closest("[data-fold]")) select(st.sel);
    else if (co) focus(co.dataset.co && co.dataset.co !== st.focus ? co.dataset.co : null);
    else if (leaf) select(leaf.dataset.story);
    else if (li && !e.target.closest("a, button, .article")) select(li.dataset.id);
  });
  el.querySelector("#tree-ratings").onchange = (e) => { st.ratings = e.target.checked; load(); };
  el.querySelector("#tree-aside").onchange = (e) => { st.aside = e.target.checked; load(); };
  // From anywhere on the page: a story is often opened from the list beside the tree, which keeps the keyboard's place.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.defaultPrevented || !el.offsetWidth || e.target.closest?.("input:not([type=checkbox]), textarea, select")) return;
    if (st.sel) select(st.sel);
    else if (st.focus && !st.compact) focus(null);
    else if (st.big) enlarge(false);
  });
}

const message = (text) => { const m = el.querySelector(".tree-msg"); m.textContent = text; m.hidden = !text; };

// ---------------------------------------------------------------- data
async function load() {
  const run = ++st.run;
  clearTimeout(st.timer);
  let wait = REFRESH;
  try {
    const d = await api(st.compact ? `/api/newsdesk/tree?only=1&ratings=1&symbols=${encodeURIComponent(st.wanted)}`
      : `/api/newsdesk/tree?days=${st.days}${st.aside ? "&aside=1" : ""}${st.ratings ? "&ratings=1" : ""}&symbols=${encodeURIComponent(st.extra.join(","))}`);
    if (run !== st.run) return;
    if (d.waiting) wait = WAITING;
    const key = (x) => x && JSON.stringify([x.days, x.companies, x.items.map((i) => [i.id, i.tickers, i.also.length])]);
    const same = key(d) === key(st.data);
    st.data = d;
    if (st.compact) st.focus = st.wanted;
    el.classList.remove("busy");
    note();
    if (!st.compact) window.onTreeStories?.(d);
    if (same) { if (st.data && !st.focus && !st.wanted) { list(); frame(); } } else {
      if (st.focus && !d.companies.some((c) => c.ticker === st.focus)) st.focus = null;
      grow();
    }
    if (!st.compact && st.wanted && trees.has(st.wanted)) { const w = st.wanted; st.wanted = null; focus(w); }
  } catch (e) {
    if (run !== st.run) return;
    wait = WAITING;
    if (!st.data || st.compact) message(`Couldn't load the news: ${e.message}`);
    else el.querySelector("#tree-sub").textContent = `Couldn't refresh: ${e.message}`;
  }
  st.timer = setTimeout(function again() {       // not while another tab is open
    if (document.hidden || !el.offsetWidth) st.timer = setTimeout(again, WAITING);
    else load();
  }, wait);
}

function note() {
  const d = st.data, co = d.companies.find((c) => c.ticker === st.focus), on = co ? d.items.filter((i) => i.tickers.includes(co.ticker)) : d.items, rated = on.filter(isRating).length, n = on.length - rated;
  const ratings = rated ? `${rated} broker ${rated === 1 ? "rating" : "ratings"}` : "";
  if (st.compact) {
    el.querySelector("#tree-sub").textContent = `${co?.name || st.focus}: ${n} ${n === 1 ? "story" : "stories"} in 2 weeks${ratings && `, ${ratings}`}${d.waiting ? `, ${d.waiting} being read` : ""}`;
    return;
  }
  const bits = [`${co ? co.name || co.ticker : "All companies"}: ${n} ${n === 1 ? "story" : "stories"} in ${d.days} days, newest nearest the top.`, ratings && `${ratings} from the last ${d.rating_days} days.`, d.status.ok ? "" : "Plain headlines: the local model that reads stories isn't running.",
    d.waiting ? `${d.waiting} still being read.` : "", d.cut.length ? `Newest ${d.most} only for ${d.cut.join(", ")}.` : "", `Updated ${d.updated}.`];
  el.querySelector("#tree-sub").textContent = bits.filter(Boolean).join(" ");
}

const isRating = (i) => i.type === "broker";       // from the brokers' data; a story about a rating is a story
const time = (iso) => (iso ? new Date(iso).getTime() : 0);
function ago(iso) {
  const m = Math.max(0, (Date.now() - time(iso)) / 60000);
  return m < 60 ? `${Math.round(m)}m` : m < 1440 ? `${Math.round(m / 60)}h` : new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
}
function dayName(iso) {
  const day = (t) => new Date(t).setHours(0, 0, 0, 0), n = Math.round((day(Date.now()) - day(time(iso))) / 864e5);
  return n <= 0 ? "Today" : n === 1 ? "Yesterday" : new Date(iso).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
}

// ---------------------------------------------------------------- the list
function list() {
  const box = el.querySelector(".tree-list"), all = !gl || small();       // where the headlines can't stand beside the tree
  const items = st.data.items.filter((i) => !st.focus || i.tickers.includes(st.focus));
  note();
  if (!st.compact) window.onTreeTurn?.(st.focus, st.sel);
  el.querySelector("#tree-back").hidden = el.querySelector("#tree-brief").hidden = !st.focus;
  el.querySelector("#tree-brief").dataset.newsym = st.focus || "";
  box.hidden = !all;
  if (box.hidden) { box.innerHTML = ""; return; }
  box.innerHTML = `<h3><span>Newest first</span></h3>
    ${items.length ? `<ul class="desk-list">${items.map((i) => itemHtml(i, st.focus)).join("")}</ul>` : `<p class="small">Nothing in the last ${st.data.days} days.</p>`}`;
  box.querySelectorAll(".desk-item").forEach((li, n) => { li.dataset.id = items[n].id; li.classList.toggle("sel", items[n].id === st.sel); });
  const on = box.querySelector(".sel");
  box.scrollTop = on ? on.offsetTop - 50 : 0;
}

function select(id) {
  st.sel = st.sel === id ? null : id;
  st.hover = null;
  const on = leaves.filter((l) => l.item.id === st.sel), turn = on.length && !on.some((l) => l.co === st.focus);
  if (turn) st.focus = on[0].co;
  list();
  unfold();
  if (turn) { frame(); window.onTreeCompany?.(st.focus, trees.get(st.focus)?.name); }       // the same company: leave the view as the reader has it
}

/** Open the chosen story where its headline stands: what happened, then the article itself (up to 400 words). labels() makes room for it. */
function unfold() {
  if (!gl) return;
  const item = st.sel && st.data.items.find((i) => i.id === st.sel);
  if (gl.open?.dataset.id === (item ? item.id : undefined)) return;
  const had = gl.labels.contains(document.activeElement), before = !!gl.open;
  gl.open?.remove();
  gl.open = null;
  if (item) {
    gl.open = document.createElement("div");
    gl.open.className = "tree-open";
    gl.open.dataset.id = item.id;
    gl.open.innerHTML = `<button type="button" class="tree-fold" data-fold aria-label="Close this story">×</button><ul class="desk-list">${itemHtml(item, st.focus)}</ul>`;
    gl.open.tabIndex = -1;
    gl.labels.append(gl.open);
    const read = gl.open.querySelector("[data-read]");
    if (read) toggleArticle(read).then(draw);      // research.js
  }
  if (had) (gl.open || gl.box).focus({ preventScroll: true });      // its headline is gone: keep Escape and Tab working from here
  el.classList.toggle("reading", !!gl.open);
  if (before !== !!gl.open && !st.compact) frame();       // the tree makes room for the story, or takes it back
  draw();
}

function focus(sym) {
  if (st.compact) sym = st.wanted;               // always close up
  st.focus = sym && trees.has(sym) ? sym : null;
  if (!st.focus || !leaves.some((l) => l.co === st.focus && l.item.id === st.sel)) st.sel = null;
  list();
  unfold();
  frame();
  window.onTreeCompany?.(st.focus, trees.get(st.focus)?.name);
}

// ---------------------------------------------------------------- the 3D stage
const COMMON = `
  attribute vec3 tint; attribute float along, story, co, fresh;
  uniform float uTime, uLit, uFocus, uDim, uGrow, uDist, uPx;
  varying vec3 vTint; varying float vGlow, vAlong, vFresh, vOn;
  float shine(float z) {                                    // nearer is brighter; what isn't chosen steps back
    vTint = tint; vAlong = along; vFresh = fresh;
    vOn = uLit >= 0. && abs(story - uLit) < .5 ? 1. : 0.;
    float depth = mix(1., .3, smoothstep(uDist - 5., uDist + 9., z));
    float away = uFocus >= 0. && abs(co - uFocus) > .5 ? uDim : 0.;
    return depth * mix(1., .05, away) * (uLit >= 0. ? mix(.5, 1., vOn) : 1.);
  }`;
const FIBER = {
  vertexShader: `${COMMON}
  attribute vec3 way; attribute float side, wide, seed; varying float vSide, vSeed;
  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.);
    vec3 n = cross(mat3(modelViewMatrix) * way, normalize(-mv.xyz));
    vGlow = shine(-mv.z);
    float least = uPx * -mv.z * .7, w = max(wide * (1. + vOn * .9), least);
    vGlow *= clamp(wide / w, .1, 1.);
    mv.xyz += n / max(length(n), .001) * side * w;
    vSide = side; vSeed = seed;
    gl_Position = projectionMatrix * mv;
  }`,
  fragmentShader: `uniform float uTime, uGrow; varying vec3 vTint; varying float vGlow, vAlong, vFresh, vOn, vSide, vSeed;
  void main() {
    if (vAlong > uGrow) discard;
    float p = fract(vAlong * .11 - uTime * .16 + vSeed), pulse = smoothstep(.86, .99, p) * smoothstep(1., .99, p);
    float edge = 1. - vSide * vSide, tipOfGrowth = smoothstep(uGrow - .7, uGrow, vAlong);
    vec3 c = mix(vTint, vec3(1.), min(.75, vOn * .5 + pulse * .5 * vFresh + tipOfGrowth * .6));
    c *= edge * vGlow * (.42 + vOn * .5 + pulse * vFresh * .5 + tipOfGrowth);
    gl_FragColor = vec4(c, min(1., max(c.r, max(c.g, c.b))));
  }`,
};
const NODE = {
  vertexShader: `${COMMON}
  attribute float size; varying float vShow;
  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.);
    vGlow = shine(-mv.z);
    vShow = smoothstep(along, along + .8, uGrow);
    gl_Position = projectionMatrix * mv;
    gl_PointSize = min(400., size * (1. + vOn * .7) * vShow * 3.4 / (uPx * -mv.z)) * PIXELS;
  }`,
  fragmentShader: `varying vec3 vTint; varying float vGlow, vFresh, vOn, vAlong, vShow;
  void main() {
    float d = length(gl_PointCoord - .5) * 2.;
    if (d > 1. || vShow <= 0.) discard;
    float core = smoothstep(.3, .19, d), halo = pow(1. - d, 2.6) * .42;
    vec3 c = (mix(vTint, vec3(1.), .4 * smoothstep(.3, 0., d) + vOn * .3) * core + vTint * halo) * vGlow;
    gl_FragColor = vec4(c, min(1., max(c.r, max(c.g, c.b))));
  }`,
};

function stage(box) {
  const renderer = new T.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
  const pixels = Math.min(devicePixelRatio, 2);
  renderer.setPixelRatio(pixels);
  renderer.setClearColor("#000000", 0);          // the card shows through
  box.prepend(renderer.domElement);
  renderer.domElement.setAttribute("aria-hidden", "true");
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(32, 1, 0.1, 400);
  camera.position.set(0, 2, 40);
  // Before OrbitControls listens: a plain scroll moves the page; pinch, or Ctrl/Cmd and scroll, zooms.
  box.addEventListener("wheel", (e) => { if (!e.ctrlKey && !e.metaKey && !st.big) e.stopPropagation(); }, { capture: true, passive: true });
  const controls = new T.OrbitControls(camera, renderer.domElement);
  Object.assign(controls, { minDistance: 3, maxDistance: 120, minPolarAngle: 0.5, maxPolarAngle: 2.3, enableDamping: !calm.matches, dampingFactor: 0.08 });
  renderer.domElement.style.touchAction = "pan-y";
  controls.addEventListener("change", draw);
  controls.addEventListener("start", () => { flight = null; });

  let down = null;
  const canvas = renderer.domElement;
  canvas.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
  canvas.addEventListener("pointermove", (e) => { if (!e.buttons) hover(nearest(e)); });
  canvas.addEventListener("pointerleave", () => hover(null));
  canvas.addEventListener("click", (e) => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;     // that was a drag
    const l = nearest(e);
    if (l) select(l.item.id);
  });
  const uniforms = Object.fromEntries(Object.entries({ uTime: 0, uLit: -1, uFocus: -1, uDim: 0, uGrow: 0, uDist: 30, uPx: 0.001 }).map(([k, value]) => [k, { value }]));
  const material = (m) => new T.ShaderMaterial({ ...m, vertexShader: m.vertexShader.replace("PIXELS", pixels.toFixed(2)), uniforms, transparent: true, premultipliedAlpha: true, depthTest: false, depthWrite: false, blending: T.AdditiveBlending, side: T.DoubleSide });
  new ResizeObserver(() => {
    const w = box.clientWidth, h = box.clientHeight;
    if (!w || !h) return;                        // the tab is hidden
    renderer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    if (st.data) { list(); frame(!flight); }      // making room for a stock's page doesn't cut the flight to it short
  }).observe(box);
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; if (seen) draw(); }).observe(box);
  document.addEventListener("visibilitychange", draw);
  narrow.addEventListener("change", () => { if (st.data) grow(); });
  return { renderer, scene, camera, controls, box, uniforms, fiber: material(FIBER), node: material(NODE), labels: box.querySelector(".tree-labels"), lines: box.querySelectorAll(".tree-lines path"), last: 0, time: 0 };
}

// ---------------------------------------------------------------- growing it
/** A steady random number from a story's id, so its branch grows the same way every time. */
function seeded(text) {
  let h = 2166136261;
  for (const c of String(text)) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return () => { h = Math.imul(h ^ (h >>> 15), 2246822519) + 0x9e3779b9 | 0; return ((h ^ (h >>> 13)) >>> 0) / 4294967296; };
}

/** Grow from a point of the arbor to `to`: leave the way the parent was heading, bend over, and wander a little. */
function sprout(node, to, rand) {
  const from = node.p, d = from.distanceTo(to), way = to.clone().sub(from).normalize();
  const heading = node.up ? from.clone().sub(node.up.p).normalize() : new T.Vector3(0, -1, 0);
  const bend = from.clone().addScaledVector(heading.multiplyScalar(0.75).add(way.clone().multiplyScalar(0.55)).normalize(), d * 0.45);
  const curve = new T.QuadraticBezierCurve3(from, bend, to), n = Math.max(5, Math.min(18, Math.round(d * 6)));
  const side = new T.Vector3(-way.z, 0.35, way.x).normalize(), over = way.clone().cross(side), a = rand() * 6, b = rand() * 6;
  const chain = [node];
  for (let i = 1; i <= n; i++) {
    const t = i / n, calmEnds = Math.sin(t * Math.PI) * d * 0.055, p = curve.getPoint(t);
    p.addScaledVector(side, Math.sin(t * 8 + a) * calmEnds).addScaledVector(over, Math.sin(t * 11 + b) * calmEnds);
    const up = chain[chain.length - 1];
    chain.push({ p, up, load: 0, path: up.path + up.p.distanceTo(p) });
  }
  return chain;
}

/** Where a branch to `tip` should leave the part already grown: soonest, without a long way round. That's how dendrites
    are laid out, short wiring and short paths, and it's what makes the forks look grown rather than drawn. */
function fork(near, tip, slack) {
  let best = near[0], least = Infinity;
  for (const q of near) {
    const cost = q.p.distanceTo(tip) + 0.3 * (q.path - near[0].path);
    if (q.p.y > tip.y + slack && cost < least) { least = cost; best = q; }
  }
  return best;
}
const early = (chain, part) => chain.slice(1, Math.max(2, Math.ceil(chain.length * part)));    // where others may fork off
const rgb = (hex) => { const c = new T.Color(hex).convertLinearToSRGB(); return [c.r, c.g, c.b]; };
const mix = (a, b, t) => a.map((x, i) => x + (b[i] - x) * t);

/** Build the whole tree from st.data. */
function grow() {
  list();
  trees = new Map(st.data.companies.map((c) => [c.ticker, { ...c, leaves: [] }]));
  leaves = [];
  st.hover = null;
  if (!gl) return;
  for (const o of gl.scene.children) o.geometry.dispose();
  gl.scene.clear();
  for (const n of [...gl.labels.children]) if (n !== gl.open) n.remove();      // someone may be reading the open story
  message(st.data.items.length ? "" : `No stories in the last ${st.data.days} days yet.`);

  // The busiest company in the middle, the others outward from it, some hanging lower so the tree is deep and not flat
  const by = (t) => st.data.items.filter((i) => i.tickers.includes(t.ticker));
  const order = [...trees.values()].map((t, n) => Object.assign(t, { n, items: by(t) })).sort((a, b) => b.items.length - a.items.length || a.n - b.n);
  const room = (t) => (t.items.length ? 1.5 + Math.min(1.5, Math.sqrt(t.items.length) * 0.32) : 0.8);
  let left = 0, right = 0;
  order.forEach((t, i) => {
    const w = room(t);
    if (!i) { t.x = 0; left = right = w; } else if (right <= left) { t.x = right + w; right += 2 * w; } else { t.x = -left - w; left += 2 * w; }
  });
  const wide = Math.max(left, right, 1), tiers = (small() ? 4 : 3) + (order.length > 12 ? 1 : 0), storyNo = new Map(st.data.items.map((i, n) => [i.id, n]));
  // As wide as suits the stage's shape, so many companies hang in more levels rather than in one long row
  const f = free(true), drop = order.length > 12 ? 2.9 : 2.3, deep = 6.4 + (tiers - 1) * drop, tight = Math.min(0.74, Math.max(0.24, deep * (f.x1 - f.x0) / (f.y1 - f.y0) * 0.88 / (2 * wide)));
  const shape = seeded("trunk"), color = Object.fromEntries(Object.entries(COLOR).map(([k, h]) => [k, rgb(h)]));
  root = { p: new T.Vector3(0, 0, 0), up: null, load: 0, path: 0 };
  const trunk = sprout(root, new T.Vector3(0.1, -1.1, 0), shape), boughs = [trunk[trunk.length - 1], ...early(trunk, 1)], strands = [], nodes = [];
  nodes.push({ p: root.p, c: color.root, size: 0.42, along: 0, story: -9, co: -9, fresh: 0 });
  const per = st.data.items.length > 200 ? 0.5 : 1;

  order.forEach((t, place) => {
    const out = t.x / wide, step = place ? Math.ceil(place / 2) + (place % 2) : 0, tier = place ? step % tiers : 0, rand = seeded(t.ticker), n = t.items.length;
    const body = new T.Vector3(t.x * tight, -2.5 - tier * drop - 0.8 * out * out - rand() * 0.7, place ? (rand() - 0.5) * 4.5 : 0);
    const bough = sprout(fork(boughs, body, 0.4), body, rand), soma = bough[bough.length - 1];
    boughs.push(...early(bough, 0.7));
    t.soma = soma;
    nodes.push({ p: body, c: n ? color.fresh : color.aside, size: n ? 0.42 + Math.min(0.4, Math.sqrt(n) * 0.075) : 0.18, along: soma.path, story: -9, co: t.n, fresh: 0 });
    if (!n) { for (let q = soma; q; q = q.up) q.load++; strands.push({ t, end: soma, c: color.aside, count: 2, story: -9, fresh: 0, rand }); }

    const gap = n ? (st.compact ? Math.min(1.1, 8.5 / n) : Math.min(0.6, 6.8 / n)) : 0;
    let day = "", hub = soma, near = [soma];
    t.items.forEach((item, i) => {
      const r = seeded(item.id + t.ticker), y = body.y - 0.95 - i * gap, name = dayName(item.published);
      if (name !== day) {                        // the stem runs on to the next day, and that day's stories fork from there
        const turn = rand() * 6.28, stem = sprout(hub, new T.Vector3(body.x + Math.cos(turn) * 0.2, y + 0.42, body.z + Math.sin(turn) * 0.2), rand);
        hub = stem[stem.length - 1];
        near = day ? [hub, ...early(stem, 1).slice(-4)] : [hub, ...early(stem, 1)];
        day = name;
      }
      const angle = i * GOLDEN + (r() - 0.5) * 0.8, reach = (1.05 + r() * 0.85) * (item.aside ? 0.72 : 1) * (st.compact ? 0.62 : 1);
      const tip = new T.Vector3(body.x + Math.cos(angle) * reach, y, body.z + Math.sin(angle) * reach);
      const chain = sprout(fork(near, tip, 0.12), tip, r), end = chain[chain.length - 1];
      near.push(...early(chain, 0.55));
      for (let q = end; q; q = q.up) q.load++;
      const age = Math.min(1, Math.max(0, Date.now() - time(item.published)) / (st.data.days * 864e5)), k = Math.sqrt(age) * 2;
      const c = item.aside ? color.aside : color[item.effect] || (k < 1 ? mix(color.fresh, color.mid, k) : mix(color.mid, color.old, k - 1));
      const fresh = item.aside ? 0 : Math.max(0.15, 1 - (Date.now() - time(item.published)) / 1728e5), story = storyNo.get(item.id);
      strands.push({ t, end, c, story, fresh, rand: r, count: item.aside ? 2 : Math.ceil((STRANDS[item.matters] || 4) * per), facts: item.aside ? 0 : Math.min(5, item.facts.length) });
      nodes.push({ p: tip, c, size: item.aside ? 0.09 : SIZE[item.matters] || 0.2, along: end.path, story, co: t.n, fresh });
      const l = { item, co: t.ticker, tree: t, tip, story, label: storyLabel(item, c) };
      t.leaves.push(l);
      leaves.push(l);
    });
    t.label = companyLabel(t);
  });

  if (st.sel && !storyNo.has(st.sel)) st.sel = null;
  unfold();
  const fibers = weave(strands, color);
  gl.scene.add(new T.Mesh(fibers, gl.fiber), new T.Points(points(nodes), gl.node));
  gl.scene.children.forEach((o) => (o.frustumCulled = false));
  gl.reach = Math.max(...nodes.map((x) => x.along)) + 2;
  if (calm.matches || grown) grown = gl.reach;                    // it grows once, the first time
  frame(true);
}

/** Every story's strands, from the top to its end, wound loosely together where they share a limb. */
function weave(strands, color) {
  const a = { position: [], way: [], tint: [], side: [], wide: [], along: [], story: [], co: [], fresh: [], seed: [] }, idx = [];
  let base = 0;
  const lay = (pts, s) => {                      // one strand, as a thin ribbon that turns to face you
    const n = pts.length;
    pts.forEach(({ p, along, c, w }, i) => {
      const q = pts[Math.min(n - 1, i + 1)].p, o = pts[Math.max(0, i - 1)].p, d = Math.hypot(q.x - o.x, q.y - o.y, q.z - o.z) || 1;
      for (const side of [-1, 1]) {
        a.position.push(p.x, p.y, p.z); a.way.push((q.x - o.x) / d, (q.y - o.y) / d, (q.z - o.z) / d); a.tint.push(...c);
        a.side.push(side); a.wide.push(w); a.along.push(along); a.story.push(s.story); a.co.push(s.co); a.fresh.push(s.fresh); a.seed.push(s.seed);
      }
      if (i) { const k = base + i * 2; idx.push(k - 2, k - 1, k, k, k - 1, k + 1); }
    });
    base += n * 2;
  };
  for (const { t, end, c, count, story, fresh, rand, facts = 0 } of strands) {
    const way = [];
    for (let q = end; q; q = q.up) way.push(q);
    way.reverse();
    const n = way.length, line = way.map((q) => q.p.clone()), thick = way.map((q) => 0.056 * Math.sqrt(q.load));
    const body = way.indexOf(t.soma), pin = new Set([0, body, n - 1]);
    for (let pass = 0; pass < 5; pass++) for (let i = 1; i < n - 1; i++) {     // strands peel off a limb gently
      if (!pin.has(i)) line[i].lerp(line[i - 1].clone().add(line[i + 1]).multiplyScalar(0.5), 0.5);
      thick[i] = (thick[i - 1] + thick[i] * 2 + thick[i + 1]) / 4;
    }
    const seed = rand(), ease = way.map((q) => 1 / (1 + 0.055 * q.load));      // a crowded limb glows, it doesn't burn out
    for (let s = 0; s < count + facts; s++) {
      const a0 = rand() * 6.28, r = Math.sqrt(rand()), spin = 0.5 + rand() * 0.7, own = 0.5 + rand() * 0.9;
      const pts = way.map((q, i) => {
        const f = a0 + q.path * spin, ends = Math.min(1, (n - 1 - i) / 5), spread = (thick[i] * r + 0.02 * Math.sin(q.path * 2.3 + a0)) * ends;
        const past = Math.max(0, (i - body) / Math.max(1, n - 1 - body));
        return { p: line[i].clone().add(new T.Vector3(Math.cos(f) * spread, Math.sin(f * 1.3) * spread * 0.5, Math.sin(f) * spread)), along: q.path,
          c: (i <= body ? mix(color.root, c, 0.4 + 0.3 * i / Math.max(1, body)) : mix(mix(color.root, c, 0.7), c, Math.min(1, past * 1.6))).map((x) => x * ease[i]), w: (0.011 + 0.007 * (1 - i / n)) * own };
      });
      if (s >= count) {                          // a fact: this strand runs on past the story and frays out
        const last = line[n - 1], out = last.clone().sub(line[Math.max(0, n - 4)]).normalize();
        const dir = out.add(new T.Vector3(rand() - 0.5, rand() * 0.5 - 0.55, rand() - 0.5).multiplyScalar(1.7)).normalize(), far = 0.34 + rand() * 0.26, curl = rand() * 6;
        for (let i = 1; i <= 7; i++) {
          const u = i / 7;
          pts.push({ p: last.clone().addScaledVector(dir, far * u).add(new T.Vector3(Math.sin(u * 4 + curl) * 0.04, -0.09 * u * u, Math.cos(u * 4 + curl) * 0.04)), along: end.path + far * u, c: mix(c, [0, 0, 0], u * 0.35), w: 0.014 * (1 - u * 0.7) });
        }
      }
      lay(pts, { story, co: t.n, fresh, seed });
    }
  }
  // A thread between the companies one story is about
  const shared = new Map();
  for (const l of leaves) shared.set(l.item.id, [...(shared.get(l.item.id) || []), l]);
  for (const ends of shared.values()) for (let i = 1; i < ends.length; i++) {
    const [p, q] = [ends[i - 1], ends[i]], mid = p.tip.clone().add(q.tip).multiplyScalar(0.5);
    mid.y -= 0.7 + p.tip.distanceTo(q.tip) * 0.18;
    const c = color[p.item.effect] || color.mid;
    for (const [from, to] of [[p, q], [q, p]]) {      // half belongs to each, so it shows whichever is chosen
      const curve = new T.QuadraticBezierCurve3(from.tip, mid, to.tip);
      lay(curve.getPoints(40).map((v3, k) => ({ p: v3, along: 6 + k / 12, c: mix([0, 0, 0], c, 0.5), w: 0.009 })), { story: from.story, co: from.tree.n, fresh: 0.6, seed: 0.3 });
    }
  }
  const g = geometry(a, { position: 3, way: 3, tint: 3 });
  g.setIndex(idx);
  return g;
}
function points(nodes) {
  const pick = (k) => nodes.map((x) => x[k]);
  return geometry({ position: nodes.flatMap(({ p }) => [p.x, p.y, p.z]), tint: pick("c").flat(), size: pick("size"), along: pick("along"), story: pick("story"), co: pick("co"), fresh: pick("fresh") }, { position: 3, tint: 3 });
}
function geometry(arrays, sizes) {
  const g = new T.BufferGeometry();
  for (const [k, v3] of Object.entries(arrays)) g.setAttribute(k, new T.Float32BufferAttribute(v3, sizes[k] || 1));
  return g;
}

function storyLabel(item, c) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = `tree-story${item.aside ? " aside" : ""}`;
  b.dataset.story = item.id;
  b.title = item.finding;
  b.innerHTML = `<i style="background:rgb(${c.map((x) => Math.round(x * 255)).join(",")})"></i><time>${esc(ago(item.published))}</time>${esc(item.finding)}`;
  b.style.display = "none";
  b.onpointerenter = b.onfocus = () => hover(leaves.find((l) => l.label === b));
  b.onpointerleave = b.onblur = () => hover(null);
  gl.labels.append(b);
  return b;
}
function companyLabel(t) {
  const b = document.createElement("button"), n = t.items.length;
  b.type = "button";
  b.className = `tree-co${n ? "" : " none"}`;
  b.dataset.co = t.ticker;
  b.title = t.name || t.ticker;
  b.style.fontSize = n ? `${(small() ? 0.8 : 1) * Math.min(20, 13 + Math.sqrt(n) * 1.3)}px` : "";
  b.innerHTML = `${esc(t.market ? t.name || t.ticker : t.ticker)}${n ? `<span>${n}</span>` : ""}`;
  b.setAttribute("aria-label", `${t.name || t.ticker}, ${n} ${n === 1 ? "story" : "stories"}`);
  gl.labels.append(b);
  return b;
}

// ---------------------------------------------------------------- pointing
function hover(l) {
  if (st.hover === l) return;
  st.hover = l;
  gl.box.classList.toggle("over", !!l);
  draw();
}
const v = new T.Vector3();
function screen(p, cam = gl.camera) {
  v.copy(p).project(cam);
  return { x: (v.x + 1) / 2 * gl.box.clientWidth, y: (1 - v.y) / 2 * gl.box.clientHeight, z: v.z };
}
function nearest(e) {
  const r = gl.box.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  let best = null, far = 18;
  for (const l of leaves) {
    if (st.focus && l.co !== st.focus) continue;
    const s = screen(l.tip), d = Math.hypot(s.x - x, s.y - y);
    if (s.z < 1 && d < far) { far = d; best = l; }
  }
  return best;
}

// ---------------------------------------------------------------- camera
/** The part of the stage that's free: under the heading, and between the columns of headlines. */
function free(everyone = !st.focus) {
  const W = gl.box.clientWidth, H = gl.box.clientHeight, small = narrow.matches;
  if (st.compact) { const col = Math.round(W * 0.56); return { W, H, w: W, col, x0: 16, x1: W - col - 34, y0: el.querySelector(".tree-head").offsetHeight + 14, y1: H - 18 }; }
  const w = W;
  if (gl.open && !small) {                       // reading: a wide story on the right, the tree beside it, and no other headlines
    const card = Math.round(Math.min(720, w * 0.66));
    el.style.setProperty("--card", `${card}px`);
    return { W, H, w, col: 0, card, x0: 26, x1: w - card - 40, y0: el.querySelector(".tree-head").offsetHeight + 14, y1: H - 70 };
  }
  const col = !everyone && !small ? Math.min(350, Math.max(150, w * 0.31)) : 0;
  return { W, H, w, col, x0: col ? col + 34 : 26, x1: w - (col ? col + 34 : 26), y0: small ? 150 : el.querySelector(".tree-head").offsetHeight + 26, y1: H - 52 };
}
/** Fit the chosen company, from the side the reader has turned to, or all of them from the front. */
function frame(now = false) {
  if (!gl?.scene.children.length) return;
  const f = free(), cam = gl.camera, t = trees.get(st.focus), pts = [];
  cam.setViewOffset(f.W, f.H, f.W / 2 - (f.x0 + f.x1) / 2, f.H / 2 - (f.y0 + f.y1) / 2, f.W, f.H);
  for (const on of t ? [t] : trees.values()) pts.push(on.soma.p.clone().add(new T.Vector3(0, 0.5, 0)), on.soma.p, ...on.leaves.map((l) => l.tip));
  if (!t) pts.push(root.p.clone().add(new T.Vector3(0, 0.4, 0)));
  const lo = pts[0].clone(), hi = pts[0].clone();
  pts.forEach((p) => { lo.min(p); hi.max(p); });
  const side = st.compact ? 1.1 : 1.9;
  if (t) { lo.x = Math.min(lo.x, t.soma.p.x - side); hi.x = Math.max(hi.x, t.soma.p.x + side); lo.y = Math.min(lo.y, t.soma.p.y - 2.6); pts.push(lo.clone(), hi.clone()); }
  const target = lo.clone().add(hi).multiplyScalar(0.5), test = cam.clone();
  const turn = t ? Math.atan2(cam.position.x - gl.controls.target.x, cam.position.z - gl.controls.target.z) : 0, tilt = t ? 0.02 : 0.06;
  const dir = new T.Vector3(Math.sin(turn) * Math.cos(tilt), Math.sin(tilt), Math.cos(turn) * Math.cos(tilt));
  for (let far = 4; far < 110; far *= 1.03) {
    test.position.copy(target).addScaledVector(dir, far);
    test.lookAt(target);
    test.updateMatrixWorld();
    if (pts.every((p) => { const s = screen(p, test); return s.z < 1 && s.x > f.x0 && s.x < f.x1 && s.y > f.y0 && s.y < f.y1; })) break;
  }
  fly(test.position.clone(), target, now);
}
function fly(position, target, now) {
  if (now || calm.matches) {
    flight = null;
    gl.camera.position.copy(position);
    gl.controls.target.copy(target);
    gl.controls.update();
  } else flight = { from: gl.camera.position.clone(), look: gl.controls.target.clone(), position, target, start: performance.now() };
  draw();
}
function zoom(by) {
  if (!gl) return;
  const c = gl.controls, off = gl.camera.position.clone().sub(c.target);
  off.setLength(Math.min(c.maxDistance, Math.max(c.minDistance, off.length() * by)));
  fly(c.target.clone().add(off), c.target.clone());
}

// ---------------------------------------------------------------- drawing
function draw() {
  if (!queued && gl) { queued = true; requestAnimationFrame(render); }
}
/** Light keeps running along the fibers while the tree is in view; at 30 frames a second unless something moves. */
function render(now) {
  queued = false;
  if (!gl.scene.children.length || document.hidden || !seen || !gl.box.clientWidth) return;
  const u = gl.uniforms, step = now - gl.last, pointed = pointedAt(), lit = st.hover || leaves.find((l) => l.item.id === st.sel) || pointed;
  const dim = st.focus ? 1 : pointed ? 0.8 : 0, still = !flight && grown >= gl.reach && u.uDim.value === dim && u.uLit.value === (lit ? lit.story : -1);
  if (!calm.matches) draw();
  if (still && step < 30 && !calm.matches) return;
  gl.last = now;
  const dt = Math.min(0.05, step / 1000);
  gl.time += calm.matches ? 0 : dt;
  grown = Math.min(gl.reach, grown + dt * 13);
  if (flight) {
    const f = flight, k = Math.min(1, Math.max(0, (now - f.start) / 900)), ease = k < 0.5 ? 4 * k ** 3 : 1 - (2 - 2 * k) ** 3 / 2;
    gl.camera.position.lerpVectors(f.from, f.position, ease);
    gl.controls.target.lerpVectors(f.look, f.target, ease);
    if (k === 1) flight = null;
  }
  gl.controls.update();
  if (dim) u.uFocus.value = trees.get(st.focus || pointed.co).n;
  u.uDim.value = calm.matches ? dim : u.uDim.value < dim ? Math.min(dim, u.uDim.value + dt * 2.5) : Math.max(dim, u.uDim.value - dt * 2.5);
  if (!u.uDim.value) u.uFocus.value = -1;
  u.uLit.value = lit ? lit.story : -1;
  u.uTime.value = gl.time;
  u.uGrow.value = grown;
  u.uDist.value = gl.camera.position.distanceTo(gl.controls.target);
  u.uPx.value = 2 * Math.tan(gl.camera.fov * Math.PI / 360) / gl.box.clientHeight;
  gl.renderer.render(gl.scene, gl.camera);
  labels(lit);
}

const pointedAt = () => (st.focus || !st.point || st.compact ? undefined : leaves.find((l) => l.item.id === st.point));

/** Company names on the tree. With one chosen, all its headlines in a column either side, each with a line to its story. */
function labels(lit) {
  const f = free(), taken = [], lines = ["", ""], pointed = pointedAt();
  for (const t of [...trees.values()].sort((a, b) => b.items.length - a.items.length)) {
    const s = screen(t.soma.p), w = (t.width ||= t.label.offsetWidth), h = 24;
    const show = !st.compact && s.z < 1 && (!st.focus || st.focus === t.ticker);
    t.label.style.display = show ? "" : "none";
    t.label.classList.toggle("on", !!pointed && pointed.item.tickers.includes(t.ticker));
    t.label.classList.toggle("back", !!pointed && !pointed.item.tickers.includes(t.ticker));
    if (!show) continue;
    const off = 7 + 0.3 / (gl.uniforms.uPx.value * gl.camera.position.distanceTo(t.soma.p));
    const x = Math.min(Math.max(4, t.x < 0 ? s.x - off - w : s.x + off), f.w - w - 4), hits = (y) => taken.some((r) => x < r[2] && x + w > r[0] && y < r[3] && y + h > r[1]);
    let y = s.y - h / 2 - 4;
    for (let k = 0; k < 40 && hits(y); k++) y -= 4;                             // step over a neighbor's name
    taken.push([x, y, x + w, y + h]);
    t.label.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
  }
  const card = gl.open, shown = new Set(), chosen = f.col ? leaves.filter((l) => l.co === st.focus) : [];
  const spots = chosen.map((l) => ({ l, s: screen(l.tip) })).sort((a, b) => a.s.x - b.s.x), half = st.compact ? 0 : Math.ceil(spots.length / 2);       // compact: one column, on the right
  [spots.slice(0, half), spots.slice(half)].forEach((side, right) => {
    side.sort((a, b) => a.l.story - b.l.story);             // newest first, as on the tree
    const top = f.y0 - 6, bottom = f.y1 + 12, x = right ? f.w - 16 - f.col : 16, at = card ? side.findIndex((o) => o.l.item.id === st.sel) : -1;
    if (at >= 0) {
      card.style.width = `${f.W - 20}px`;           // only on Today: the story covers the little card
      card.style.maxHeight = `${f.H - 16}px`;
      side[at].h = card.offsetHeight + 8;
      const fit = Math.max(0, Math.floor((bottom - top - side[at].h) / 21));      // no room for every headline: keep the ones around it
      if (side.length - 1 > fit) {
        const from = Math.min(Math.max(0, at - Math.floor(fit / 2)), side.length - 1 - fit);
        side.splice(0, side.length, ...side.slice(from, from + fit + 1));
      }
    }
    else if (side.length * 19 > bottom - top) {               // what fits, with a third kept for ratings; the rest show when pointed at
      const fit = Math.floor((bottom - top) / 19), rated = side.filter((o) => isRating(o.l.item)), told = side.filter((o) => !isRating(o.l.item));
      const some = Math.min(rated.length, Math.max(Math.floor(fit / 3), fit - told.length));
      side.splice(0, side.length, ...told.slice(0, fit - some), ...rated.slice(0, some));
    }
    const big = side.find((o) => o.h), h = Math.min(27, (bottom - top - (big?.h || 0)) / Math.max(1, side.length - (big ? 1 : 0)));
    let next = top;
    for (const o of side) { o.h ||= h; o.y = Math.max(o.s.y - 11, next); next = o.y + o.h; }
    for (let i = side.length - 1, low = bottom; i >= 0; i--) { side[i].y = Math.min(side[i].y, low - side[i].h); low = side[i].y; }
    for (const o of side) {
      const { l, s, y } = o, on = !!lit && l.item.id === lit.item.id, edge = right ? x - 4 : x + f.col + 4, bend = edge + (right ? -14 : 14), node = o === big ? card : l.label;
      if (o !== big) {
        l.label.className = `tree-story${l.item.aside ? " aside" : ""}${right ? "" : " left"}${on ? " on" : ""}`;
        l.label.style.width = `${f.col}px`;
      }
      l.label.style.display = o === big ? "none" : "";
      node.style.transform = `translate(${o === big ? 10 : x}px, ${o === big ? 8 : y.toFixed(1)}px)`;
      shown.add(l);
      const from = y + (o === big ? 22 : 11);
      lines[on ? 1 : 0] += `M${edge} ${from.toFixed(1)}H${bend}L${s.x.toFixed(1)} ${s.y.toFixed(1)}`;
    }
  });
  if (card && f.card) {
    const l = leaves.find((x) => x.item.id === st.sel && x.co === st.focus), x = f.w - 12 - f.card;
    card.style.width = `${f.card}px`;
    card.style.maxHeight = `${f.H - 24}px`;
    card.style.transform = `translate(${x}px, 12px)`;
    if (l) { const s = screen(l.tip); lines[1] += `M${x} 34H${x - 14}L${s.x.toFixed(1)} ${s.y.toFixed(1)}`; }
  } else if (card && !f.col) {                   // a phone: under the story's end, or over it near the bottom
    const l = leaves.find((x) => x.item.id === st.sel && x.co === st.focus), s = l ? screen(l.tip) : { x: 0, y: f.y0 };
    card.style.width = `${f.w - 24}px`;
    card.style.maxHeight = `${Math.round(f.H * 0.7)}px`;
    const h = card.offsetHeight, y = s.y + 24 + h < f.H - 8 ? s.y + 24 : Math.max(8, s.y - 24 - h);
    card.style.transform = `translate(12px, ${y.toFixed(1)}px)`;
    lines[1] += `M${s.x.toFixed(1)} ${s.y.toFixed(1)}V${(y > s.y ? y : y + h).toFixed(1)}`;
  }
  for (const l of leaves) if (!shown.has(l)) {
    const on = l === lit && (!st.focus || !f.col || st.compact) && l.item.id !== st.sel;
    l.label.style.display = on ? "" : "none";
    if (!on) continue;
    l.label.className = "tree-story tip";
    l.label.style.width = "";
    const s = screen(l.tip), w = Math.min(l.label.offsetWidth, f.w - 16);
    l.label.style.transform = `translate(${Math.min(Math.max(8, s.x + 16), f.w - w - 8).toFixed(1)}px, ${(s.y - 11).toFixed(1)}px)`;
  }
  gl.lines.forEach((p, i) => p.setAttribute("d", lines[i]));
}
