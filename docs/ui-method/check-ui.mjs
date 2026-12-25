// Screenshots every page and fails on the mistakes that keep coming back.
// node check-ui.mjs <url> [--routes /,/settings] [--fill /] [--walk] [--out shots] [--theme-storage key:field]
// An app that saves its own light/dark choice ignores the system's. --theme-storage says where: the localStorage key,
// and after the last colon the field when the value is JSON (my-app.settings:theme).
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

// Playwright is taken from the project you run this in.
const { chromium } = createRequire(path.join(process.cwd(), "check-ui.cjs"))("playwright");

const args = process.argv.slice(2);
const base = args[0];
if (!base || base.startsWith("--")) {
  console.error("Usage: node check-ui.mjs <url> [--routes /,/settings] [--fill /] [--walk] [--out shots] [--theme-storage key:field]");
  process.exit(2);
}
const option = (name, fallback) => (args.includes(name) ? args[args.indexOf(name) + 1] : fallback);
const list = (name, fallback) => option(name, fallback).split(",").filter(Boolean);
const routes = list("--routes", "/");
const fill = new Set(list("--fill", ""));
const out = option("--out", "shots");
const walk = args.includes("--walk");
const themeStorage = option("--theme-storage", "");

const MAX_EMPTY_BAND = 64;
const SIZES = [
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
  { width: 390, height: 844 },
];
const address = (route) =>
  route.startsWith("#") ? base.split("#")[0] + route : new URL(route, base).href;
const fileName = (route) => route.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "") || "home";

const problems = [];
const report = (where, what) => problems.push(where + ": " + what);

/** Runs in the page: text that is heavier than the rules allow. */
function heavyText() {
  const found = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const text = walker.currentNode.textContent.trim();
    const element = walker.currentNode.parentElement;
    if (!text || !element || !element.checkVisibility()) continue;
    const weight = Number(getComputedStyle(element).fontWeight);
    const inMenu = element.closest("nav, aside");
    if (element.closest('[data-weight="brand"]')) continue;
    const greeting = element.closest('h1, [data-weight="greeting"]');
    if (weight > 500 && !greeting) found.push(weight + ' "' + text.slice(0, 40) + '"');
    else if (weight > 400 && inMenu && element.closest("a")) {
      found.push("menu " + weight + ' "' + text.slice(0, 40) + '"');
    }
  }
  return [...new Set(found)];
}

/** Runs in the page: empty pixels between the last visible content and the bottom of the window. */
function emptyBand() {
  let last = 0;
  for (const element of document.querySelectorAll("main *, body > * *")) {
    if (element.closest("nav, aside") || !element.checkVisibility()) continue;
    const ownText = [...element.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!ownText && !element.matches("img, svg, canvas, video, input, textarea, button")) continue;
    last = Math.max(last, element.getBoundingClientRect().bottom);
  }
  return Math.max(0, Math.round(innerHeight - last));
}

/** Runs before the page's own scripts: saves the theme the way the app does. */
function saveTheme([place, theme]) {
  const at = place.lastIndexOf(":");
  if (at < 0) return localStorage.setItem(place, theme);
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(place.slice(0, at))) ?? {}; } catch { /* start afresh */ }
  localStorage.setItem(place.slice(0, at), JSON.stringify({ ...saved, [place.slice(at + 1)]: theme }));
}

/** Runs in the page: how bright what lies behind the content is, from 0 (black) to 1. */
function brightness() {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#fff";
  pen.fillRect(0, 0, 1, 1);
  for (const element of [document.documentElement, document.body, document.querySelector("#root, #app, main")]) {
    if (!element) continue;
    pen.fillStyle = getComputedStyle(element).backgroundColor;
    pen.fillRect(0, 0, 1, 1);
  }
  const [red, green, blue] = pen.getImageData(0, 0, 1, 1).data;
  return (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255;
}

const CONTROLS = "button:visible:enabled, a[href]:visible, [role=tab]:visible, [role=button]:visible";

async function open(page, route) {
  await page.goto(address(route), { waitUntil: "load" });
  await page.waitForLoadState("networkidle", { timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(600);
}

/** Clicks each control on a fresh page; one that changes nothing is dead. */
async function findDeadControls(page, route) {
  await open(page, route);
  const count = await page.locator(CONTROLS).count();
  for (let index = 0; index < count; index++) {
    await open(page, route);
    const control = page.locator(CONTROLS).nth(index);
    if (!(await control.count())) continue;
    const about = await control.evaluate((element) => ({
      name: (element.getAttribute("aria-label") || element.innerText || element.tagName).trim().slice(0, 40),
      outside: element.tagName === "A" && element.origin !== location.origin,
      // The current page's own link and the chosen tab have nothing to change.
      current: element.matches('[aria-current], [aria-selected="true"], [aria-pressed="true"], [aria-checked="true"]') ||
        element.href === location.href,
    }));
    if (about.outside || about.current) continue;
    const before = page.url();
    await page.evaluate(() => {
      window.__changed = false;
      new MutationObserver(() => (window.__changed = true)).observe(document, {
        subtree: true, childList: true, attributes: true, characterData: true,
      });
    });
    try {
      // Hover first, so that a hover effect does not count as a result.
      await control.hover({ timeout: 2000 });
      await page.waitForTimeout(250);
      await page.evaluate(() => (window.__changed = false));
      await control.click({ timeout: 2000 });
    } catch {
      report(route, 'cannot be clicked: "' + about.name + '"');
      continue;
    }
    await page.waitForTimeout(400);
    const changed = page.url() !== before || (await page.evaluate(() => window.__changed).catch(() => true));
    if (!changed) report(route, 'does nothing: "' + about.name + '"');
  }
}

fs.mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
try {
  for (const theme of ["dark", "light"]) {
    const page = await browser.newPage({ colorScheme: theme });
    if (themeStorage) await page.addInitScript(saveTheme, [themeStorage, theme]);
    let where = "";
    page.on("pageerror", (error) => report(where, "browser error: " + error.message.slice(0, 160)));
    for (const route of routes) {
      for (const size of SIZES) {
        where = route + " " + size.width + " " + theme;
        await page.setViewportSize(size);
        await open(page, route);
        await page.screenshot({ path: path.join(out, [fileName(route), size.width, theme].join("_") + ".png") });
        const bright = await page.evaluate(brightness);
        if (theme === "dark" ? bright > 0.5 : bright < 0.5) {
          report(where, "is still " + (theme === "dark" ? "light" : "dark") + (themeStorage ? "" : ". Does the app save its own theme? Pass --theme-storage"));
        }
        for (const text of await page.evaluate(heavyText)) report(where, "too bold: " + text);
        const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        if (wide > 0) report(where, "wider than the screen by " + wide + "px");
        const band = fill.has(route) && size.width > 600 ? await page.evaluate(emptyBand) : 0;
        if (band > MAX_EMPTY_BAND) report(where, "empty band of " + band + "px at the bottom");
      }
    }
    await page.close();
  }
  if (walk) {
    const page = await browser.newPage({ viewport: SIZES[0] });
    page.on("dialog", (dialog) => dialog.dismiss());
    for (const route of routes) await findDeadControls(page, route);
  }
} finally {
  await browser.close();
}

const unique = [...new Set(problems)];
console.log(unique.length ? unique.join("\n") : "All checks passed.");
console.log("Screenshots: " + path.resolve(out));
process.exit(unique.length ? 1 : 0);
