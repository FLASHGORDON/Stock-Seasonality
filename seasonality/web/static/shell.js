"use strict";
// The header every dashboard page shares: <site-shell page="analyze"></site-shell>. Loaded in <head>, so the saved theme
// is set before anything paints. On the dashboard itself the tabs are buttons (app.js switches them); on the other
// pages (Ideas, Predictor, Agents, Settings) they link back to /#/<tab>.
const SHELL_GROUPS = [
  { id: "today", label: "Today", pages: [["today", "Today"]] },
  { id: "season", label: "Seasonality", pages: [["analyze", "Analyze a stock"], ["scan", "Scan groups"]] },
  { id: "markets", label: "Markets", pages: [["hot", "Hot stocks"], ["news", "News"], ["investors", "Investors"]] },
  { id: "trade", label: "Trade", pages: [["picks", "Stock picks"], ["hedge", "Overnight"]] },
  { id: "ideas", label: "Ideas", pages: [["ideas", "Cases", "/ideas"], ["predict", "Intraday predictor", "/ideas/predict"], ["agents", "Agents", "/agents"]] },
];
const savedTheme = () => { try { return localStorage.getItem("theme"); } catch { return null; } };
// Dark glass like the widget, unless light is chosen.
const isDark = () => document.documentElement.dataset.theme !== "light";
document.documentElement.dataset.theme = savedTheme() === "light" ? "light" : "dark";

if (location.pathname === "/" && ["", "#", "#/", "#/today"].includes(location.hash)) document.documentElement.dataset.view = "today";

customElements.define("site-shell", class extends HTMLElement {
  connectedCallback() {
    const page = this.getAttribute("page"), app = this.hasAttribute("app");
    const tab = ([id, label, url]) => (app && !url
      ? `<button type="button" class="mode" data-mode="${id}">${label}</button>`
      : `<a class="mode" data-page="${id}" href="${url || `/#/${id}`}">${label}</a>`);
    const first = (g) => g.pages[0];
    this.innerHTML = `
      <header class="topbar"><div class="bar">
        <a class="brand" href="/#/today" aria-label="Stock Seasonality, home">
          <svg viewBox="0 0 28 28" width="28" height="28" aria-hidden="true"><rect width="28" height="28" rx="7" fill="var(--brand-bg)"/>
            <rect x="5" y="14" width="3" height="8" rx="1" fill="#fff" opacity=".45"/><rect x="10" y="10" width="3" height="12" rx="1" fill="#fff" opacity=".7"/>
            <rect x="15" y="5" width="3" height="17" rx="1" fill="var(--accent)"/><rect x="20" y="12" width="3" height="10" rx="1" fill="#fff" opacity=".55"/></svg>
          <span>Stock Seasonality</span></a>
        <nav class="groups" aria-label="Sections">${SHELL_GROUPS.map((g) => (app && !first(g)[2]
          ? `<button type="button" class="group" data-group="${g.id}">${g.label}</button>`
          : `<a class="group" data-group="${g.id}" href="${first(g)[2] || `/#/${first(g)[0]}`}"${g.id === "ideas" ? ' id="ideas-link"' : ""}>${g.label}</a>`)).join("")}</nav>
        ${app ? `<form class="site-search" id="site-search" role="search" autocomplete="off">
          <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true"><circle cx="9" cy="9" r="6" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M13.5 13.5 18 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
          <input id="site-q" placeholder="Find a stock" aria-label="Analyze any stock, currency or commodity" role="combobox" aria-expanded="false" aria-controls="site-sug" aria-autocomplete="list" spellcheck="false">
          <kbd>/</kbd><div class="suggest" id="site-sug" role="listbox" hidden></div></form>` : `<span class="spacer"></span>`}
        <button type="button" class="icon-btn" data-theme-toggle></button>
        <a class="settings-link${page === "settings" ? " active" : ""}" href="/settings">Settings</a>
      </div></header>
      <div class="subrow"><nav class="subnav" aria-label="Pages">${SHELL_GROUPS.map((g) => `<div class="bar" data-sub="${g.id}" hidden>${g.pages.map(tab).join("")}</div>`).join("")}</nav>
        ${app ? `<div class="tape-wrap"><div id="ticker" class="ticker" aria-label="Market prices"><span class="tick-status">Loading prices…</span></div></div>` : ""}</div>`;
    this.themeButton();
    this.querySelector("[data-theme-toggle]").onclick = () => {
      const t = isDark() ? "light" : "dark";
      document.documentElement.dataset.theme = t;
      try { localStorage.setItem("theme", t); } catch { /* storage unavailable: lasts until reload */ }
      this.themeButton();
      window.dispatchEvent(new Event("themechange"));
    };
    if (page) this.select(page);
  }
  themeButton() {
    const b = this.querySelector("[data-theme-toggle]"), to = isDark() ? "light" : "dark";
    b.setAttribute("aria-label", `Switch to ${to} theme`);
    b.title = `Switch to ${to} theme`;
    b.innerHTML = to === "dark" ? `<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M16.5 12.2A7 7 0 0 1 7.8 3.5a7 7 0 1 0 8.7 8.7Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>`
      : `<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="10" cy="10" r="3.4"/><path d="M10 1.8v2M10 16.2v2M1.8 10h2M16.2 10h2M4.2 4.2l1.4 1.4M14.4 14.4l1.4 1.4M4.2 15.8l1.4-1.4M14.4 5.6l1.4-1.4"/></g></svg>`;
  }
  /** Mark a page as the current one, in both rows. A section with a single page needs no second row. */
  select(page) {
    this.themeButton();
    const g = SHELL_GROUPS.find((x) => x.pages.some(([id]) => id === page));
    const mark = (el, on) => { el.classList.toggle("active", on); if (on) el.setAttribute("aria-current", "page"); else el.removeAttribute("aria-current"); };
    this.querySelectorAll(".group").forEach((b) => mark(b, b.dataset.group === g?.id));
    this.querySelectorAll(".mode").forEach((b) => mark(b, (b.dataset.mode || b.dataset.page) === page));
    this.querySelectorAll("[data-sub]").forEach((r) => (r.hidden = r.dataset.sub !== g?.id));
    this.querySelector(".subnav").hidden = !g || g.pages.length < 2;
  }
});
