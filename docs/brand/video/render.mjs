// Renders demo.html to vehibot-demo.mp4, frame by frame, with headless Edge (or Chrome) and ffmpeg.
//
//   node docs/brand/video/render.mjs [--from 0] [--to 80] [--out file.mp4] [--still 42]
//
// No npm packages: it serves this folder over http, drives the browser through the DevTools
// protocol (Node's built-in WebSocket) and pipes JPEG frames into ffmpeg. --still writes one PNG.
// Set BROWSER or FFMPEG to override the executables it finds.

import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) =>
  a.startsWith('--') ? [...acc, [a.slice(2), all[i + 1]]] : acc, []));

function findBrowser() {
  const candidates = [
    process.env.BROWSER,
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/microsoft-edge',
  ];
  const found = candidates.find(p => p && existsSync(p));
  if (!found) throw new Error('No Edge or Chrome found; set BROWSER to its path.');
  return found;
}

// winget's Gyan.FFmpeg puts ffmpeg on PATH only for new shells, so look in its package folder too.
function findFfmpeg() {
  if (process.env.FFMPEG) return process.env.FFMPEG;
  const packages = process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'Microsoft/WinGet/Packages');
  if (packages && existsSync(packages)) {
    for (const pkg of readdirSync(packages).filter(n => n.startsWith('Gyan.FFmpeg'))) {
      for (const build of readdirSync(join(packages, pkg))) {
        const exe = join(packages, pkg, build, 'bin', 'ffmpeg.exe');
        if (existsSync(exe)) return exe;
      }
    }
  }
  return 'ffmpeg';
}

const TYPES = { '.html': 'text/html', '.svg': 'image/svg+xml', '.png': 'image/png', '.mjs': 'text/javascript' };
function serve() {
  const server = createServer((req, res) => {
    const path = normalize(join(HERE, decodeURIComponent(new URL(req.url, 'http://x').pathname)));
    if (!path.startsWith(HERE) || !existsSync(path)) { res.writeHead(404).end(); return; }
    res.writeHead(200, { 'content-type': TYPES[extname(path)] || 'application/octet-stream' });
    res.end(readFileSync(path));
  });
  return new Promise(ok => server.listen(0, '127.0.0.1', () => ok(server)));
}

async function connect(port) {
  for (let i = 0; i < 100; i++) {
    try {
      const pages = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = pages.find(p => p.type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch { /* not up yet */ }
    await new Promise(r => setTimeout(r, 150));
  }
  throw new Error('The browser did not open its DevTools port.');
}

function cdp(url) {
  const ws = new WebSocket(url);
  let id = 0;
  const pending = new Map();
  ws.onmessage = e => {
    const msg = JSON.parse(e.data);
    if (msg.id && pending.has(msg.id)) {
      const { ok, fail } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? fail(new Error(msg.error.message)) : ok(msg.result);
    }
  };
  const send = (method, params = {}) => new Promise((ok, fail) => {
    pending.set(++id, { ok, fail });
    ws.send(JSON.stringify({ id, method, params }));
  });
  return new Promise(ok => { ws.onopen = () => ok({ send, close: () => ws.close() }); });
}

async function main() {
  const server = await serve();
  const site = `http://127.0.0.1:${server.address().port}`;
  const profile = mkdtempSync(join(tmpdir(), 'vehibot-render-'));
  const debugPort = 9300 + Math.floor(Math.random() * 600);
  const browser = spawn(findBrowser(), [
    '--headless=new', `--remote-debugging-port=${debugPort}`, `--user-data-dir=${profile}`,
    '--window-size=1920,1080', '--hide-scrollbars', '--force-device-scale-factor=1',
    '--no-first-run', '--no-default-browser-check', '--disable-extensions', 'about:blank',
  ], { stdio: 'ignore' });

  try {
    const page = await cdp(await connect(debugPort));
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false });
    await page.send('Page.enable');
    await page.send('Page.navigate', { url: `${site}/demo.html?render=1` });
    const evaluate = async expr => (await page.send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })).result.value;
    for (let i = 0; i < 100 && !(await evaluate('typeof window.ready === "object"')); i++) await new Promise(r => setTimeout(r, 100));
    await evaluate('window.ready');
    const [fps, duration] = await evaluate('[window.FPS, window.DURATION]');
    const clip = { x: 0, y: 0, width: 1920, height: 1080, scale: 1 };

    if (args.still !== undefined) {
      await evaluate(`seek(${Number(args.still)})`);
      const { data } = await page.send('Page.captureScreenshot', { format: 'png', clip });
      const file = args.out || join(HERE, `still-${args.still}.png`);
      writeFileSync(file, Buffer.from(data, 'base64'));
      console.log(`Wrote ${file}`);
      return;
    }

    const from = Number(args.from ?? 0), to = Number(args.to ?? duration);
    const outFile = args.out || join(HERE, 'vehibot-demo.mp4');
    const ffmpeg = spawn(findFfmpeg(), [
      '-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(fps), '-c:v', 'mjpeg', '-i', '-',
      '-c:v', 'libx264', '-preset', 'slow', '-crf', '20', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', outFile,
    ], { stdio: ['pipe', 'inherit', 'inherit'] });
    const done = new Promise((ok, fail) => {
      ffmpeg.on('error', e => fail(new Error(`Could not run ffmpeg (${e.code}); install it or set FFMPEG.`)));
      ffmpeg.on('close', c => (c === 0 ? ok() : fail(new Error(`ffmpeg exited ${c}`))));
    });
    ffmpeg.stdin.on('error', () => {});   // reported through `done`

    const total = Math.round((to - from) * fps);
    for (let i = 0; i < total; i++) {
      await evaluate(`seek(${from + i / fps})`);
      const { data } = await page.send('Page.captureScreenshot', { format: 'jpeg', quality: 95, clip });
      if (!ffmpeg.stdin.write(Buffer.from(data, 'base64'))) await Promise.race([new Promise(r => ffmpeg.stdin.once('drain', r)), done]);
      if (i % fps === 0) process.stdout.write(`\r${(i / fps).toFixed(0)} / ${(total / fps).toFixed(0)} s`);
    }
    ffmpeg.stdin.end();
    await done;
    console.log(`\nWrote ${outFile}`);
    page.close();
  } finally {
    browser.kill();
    server.close();
    await new Promise(r => setTimeout(r, 500));
    rmSync(profile, { recursive: true, force: true });
  }
}

main().catch(e => { console.error(e); process.exit(1); });
