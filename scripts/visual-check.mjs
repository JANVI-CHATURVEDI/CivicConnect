/**
 * Screenshot + layout probe for a running local page.
 *
 * Usage:
 *   node scripts/visual-check.mjs --url http://localhost:8000/ --width 1440 --height 1000 --out shots/home-1440.png
 *
 * Launches headless Chrome, sets an exact viewport, reports overflow and
 * out-of-viewport elements, and writes a PNG of the viewport or full page.
 * No extra dependencies: uses Chrome's DevTools protocol over the built-in
 * WebSocket client in Node 22+.
 */
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync, rmSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { tmpdir } from "node:os";

const args = new Map();
for (let i = 2; i < process.argv.length; i += 2) {
  args.set(process.argv[i].replace(/^--/, ""), process.argv[i + 1]);
}

const url = args.get("url") || "http://localhost:8000/";
const width = Number(args.get("width") || 1440);
const height = Number(args.get("height") || 1000);
const out = args.get("out") || `shots/page-${width}.png`;
const fullPage = args.has("full") ? args.get("full") !== "false" : true;
const login = args.get("login") || "";
const port = 9300 + Math.floor(Math.random() * 400);
const profile = resolve(tmpdir(), `civicconnect-chrome-${process.pid}`);

const chromeCandidates = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  `${process.env.LOCALAPPDATA}/Google/Chrome/Application/chrome.exe`,
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
];
const { existsSync } = await import("node:fs");
const chrome = chromeCandidates.find((p) => existsSync(p));
if (!chrome) {
  console.error("No Chrome or Edge found.");
  process.exit(1);
}

const child = spawn(chrome, [
  "--headless=new",
  "--disable-background-networking",
  "--disable-extensions",
  "--disable-sync",
  "--no-first-run",
  "--no-default-browser-check",
  "--hide-scrollbars",
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${profile}`,
  "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function getPageTarget() {
  for (let i = 0; i < 60; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      const list = await res.json();
      const page = list.find((t) => t.type === "page");
      if (page) return page;
    } catch {
      /* Chrome is still starting. */
    }
    await sleep(150);
  }
  throw new Error("Chrome did not expose a page target.");
}

const page = await getPageTarget();
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolveOpen, rejectOpen) => {
  ws.addEventListener("open", resolveOpen, { once: true });
  ws.addEventListener("error", rejectOpen, { once: true });
});

let nextId = 0;
const pending = new Map();
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve: done, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(new Error(JSON.stringify(msg.error)));
    else done(msg.result);
  }
});
function send(method, params = {}) {
  const id = ++nextId;
  return new Promise((done, reject) => {
    pending.set(id, { resolve: done, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", {
  width,
  height,
  deviceScaleFactor: 1,
  mobile: width < 600,
  screenWidth: width,
  screenHeight: height,
});

const origin = new URL(url).origin;
if (login) {
  const [username, password] = login.split(":");
  await send("Page.navigate", { url: `${origin}/login/` });
  await sleep(1200);
  await send("Runtime.evaluate", {
    expression: `(() => {
      const form = document.querySelector('form');
      const user = form && form.querySelector('input[name="username"]');
      const pass = form && form.querySelector('input[name="password"]');
      if (!form || !user || !pass) return 'no-login-form';
      user.value = ${JSON.stringify(username)};
      pass.value = ${JSON.stringify(password)};
      form.requestSubmit();
      return 'submitted';
    })()`,
  });
  await sleep(1600);
}

await send("Page.navigate", { url });
await sleep(2500);

const metrics = await send("Runtime.evaluate", {
  returnByValue: true,
  expression: `(() => {
    const vw = document.documentElement.clientWidth;
    const offenders = [];
    for (const el of document.querySelectorAll('body *')) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 && r.height === 0) continue;
      if (r.right > vw + 1 || r.left < -1) {
        const style = getComputedStyle(el);
        if (style.position === 'fixed' || style.position === 'absolute') continue;
        offenders.push({
          tag: el.tagName.toLowerCase(),
          cls: String(el.className).slice(0, 80),
          left: Math.round(r.left),
          right: Math.round(r.right),
          width: Math.round(r.width),
        });
      }
    }
    return {
      title: document.title,
      viewport: { width: vw, height: innerHeight },
      scrollWidth: document.documentElement.scrollWidth,
      scrollHeight: document.documentElement.scrollHeight,
      bodyScrollHeight: document.body.scrollHeight,
      mainHeight: document.querySelector('main') ? Math.round(document.querySelector('main').getBoundingClientRect().height) : null,
      mainChildren: document.querySelector('main') ? document.querySelector('main').children.length : 0,
      bodyClass: document.body.className,
      overflow: Math.max(0, document.documentElement.scrollWidth - vw),
      offenders: offenders.slice(0, 20),
      sections: [...document.querySelectorAll('main > section')].map((s) => ({
        id: s.id || null,
        h: Math.round(s.getBoundingClientRect().height),
      })),
    };
  })()`,
});

const { result } = metrics;
const value = result.value;

// Optional runtime probe: `--eval "expr"` runs after load, before the shot.
const evalExpression = args.get("eval") || "";
let evalValue;
if (evalExpression) {
  const probe = await send("Runtime.evaluate", {
    expression: evalExpression,
    returnByValue: true,
    awaitPromise: true,
    userGesture: true,
  });
  evalValue = probe.result ? probe.result.value : null;
  if (probe.exceptionDetails) {
    evalValue = { error: probe.exceptionDetails.text, detail: probe.result && probe.result.description };
  }
}

let shotParams = { format: "png" };
if (fullPage) {
  const lm = await send("Page.getLayoutMetrics");
  const size = lm.cssContentSize || lm.contentSize;
  shotParams = {
    format: "png",
    clip: {
      x: 0,
      y: 0,
      width: Math.min(size.width, 4000),
      height: Math.min(size.height, 20000),
      scale: 1,
    },
    captureBeyondViewport: true,
  };
}
const shot = await send("Page.captureScreenshot", shotParams);
mkdirSync(dirname(resolve(out)), { recursive: true });
writeFileSync(resolve(out), Buffer.from(shot.data, "base64"));

console.log(JSON.stringify({ url, width, height, out: resolve(out), ...value, ...(evalExpression ? { eval: evalValue } : {}) }, null, 2));

ws.close();
child.kill();
await sleep(250);
try { rmSync(profile, { recursive: true, force: true }); } catch { /* best effort */ }
