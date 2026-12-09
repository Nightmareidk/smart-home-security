// Starts everything the browser test needs, and controls a headless browser. Uses only Node (22 or newer),
// Chrome or Edge, and the backend's Python environment. See ../README.md.
//
// Everything is separate from your own setup: its own ports, new databases in a temporary folder outside
// OneDrive, a random token and a temporary browser profile. It only stops what it started.
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { createWriteStream, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const FRONTEND = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
export const BACKEND = path.join(FRONTEND, '..', 'backend');
const SIMULATOR = path.join(FRONTEND, '..', 'simulator', 'sim.py');
const WINDOWS = process.platform === 'win32';
const PYTHON = path.join(BACKEND, '.venv', ...(WINDOWS ? ['Scripts', 'python.exe'] : ['bin', 'python']));
const BROWSERS = [
  process.env.CHROME_PATH,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
];

// Never 8081: that is Expo's default, so another project may be using it.
// broker: without TLS (127.0.0.1 only). brokerTls: with TLS, which the server, boards and simulator use.
const PORT = { app: 18090, broker: 18883, brokerTls: 18884, browser: 19222, demo: 18000, empty: 18001, partial: 18002, ollama: 18434, groq: 18435 };
const APP_TITLE = 'Smart Home'; // the "name" in app.json
const SERVERS = ['demo', 'empty', 'partial'];

export const APP = `http://localhost:${PORT.app}`;
export const TOKEN = randomBytes(18).toString('base64url');
export const url = (server) => `http://localhost:${PORT[server]}`;
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const WORK = mkdtempSync(path.join(os.tmpdir(), 'jarvis-browser-test-'));
export const workFolder = WORK;
// The test broker: Mosquitto with passwords, topic rules and TLS, made by backend/tools/secure_broker.py. Its passwords
// are made for this run only, and are never printed or put on a command line.
const MQTT = path.join(WORK, 'mqtt');
const SECURE = path.join(BACKEND, 'tools', 'secure_broker.py');
export const MQTT_CA = path.join(MQTT, 'ca.crt');
export let LOGINS = {};
let MOSQUITTO = null;
const started = new Map();

function inUse(port) {
  return new Promise((resolve) => {
    const s = net.connect(port, 'localhost', () => {
      s.destroy();
      resolve(true);
    });
    s.on('error', () => resolve(false));
  });
}

function environment(extra) {
  const env = { ...process.env };
  for (const name of Object.keys(env)) if (name.startsWith('HOME_')) delete env[name];
  return { ...env, PYTHONDONTWRITEBYTECODE: '1', PYTHONUNBUFFERED: '1', ...extra };
}

function start(name, command, args, { env = {}, cwd = WORK } = {}) {
  const p = spawn(command, args, { cwd, env: environment(env), windowsHide: true });
  const log = createWriteStream(path.join(WORK, `${name}.log`), { flags: 'a' });
  p.stdout.pipe(log);
  p.stderr.pipe(log);
  started.set(name, p);
}

export function runPython(args) {
  const r = spawnSync(PYTHON, ['-B', ...args], { encoding: 'utf8', env: environment({}) });
  if (r.status !== 0) throw new Error(r.stderr || String(r.error));
  return r.stdout;
}

export async function stop(name) {
  const p = started.get(name);
  started.delete(name);
  if (!p || p.exitCode !== null) return;
  const done = new Promise((r) => p.once('exit', r));
  // Expo starts helper processes, which Windows would otherwise leave running.
  if (WINDOWS && name === 'expo') spawnSync('taskkill', ['/T', '/F', '/PID', String(p.pid)]);
  else p.kill();
  await Promise.race([done, sleep(5000)]);
}

/** The temporary database of one of the servers. */
export const database = (server) => path.join(WORK, `demo-${server}.db`);

/** `extra` changes settings, for example { HOME_READING_FRESH_SECONDS: '5' }. With mqtt: false, it does not wait for the broker.
 * cloud: true starts the same server through cloud_app.py, which sends the cloud model's questions to the pretend Groq. */
export async function startServer(name, extra = {}, { mqtt = true, cloud = false } = {}) {
  const [target, appDir] = cloud ? ['cloud_app:app', path.join(FRONTEND, 'tests', 'browser')] : ['app.main:app', BACKEND];
  start(`server-${name}`, PYTHON, ['-B', '-m', 'uvicorn', target, '--app-dir', appDir, '--no-access-log', '--host', '127.0.0.1', '--port', String(PORT[name])], {
    env: {
      HOME_API_TOKEN: TOKEN,
      HOME_DB_PATH: database(name),
      HOME_CORS_ORIGINS: JSON.stringify([APP]),
      HOME_MQTT_ENABLED: String(name === 'demo'),
      HOME_MQTT_HOST: '127.0.0.1', // in the broker's certificate ("localhost" first tries ::1 for 2 seconds on Windows)
      HOME_MQTT_PORT: String(PORT.brokerTls),
      HOME_MQTT_TLS: 'true',
      HOME_MQTT_CA_FILE: MQTT_CA,
      HOME_MQTT_USERNAME: 'home-server',
      HOME_MQTT_PASSWORD: LOGINS['home-server'] ?? '',
      HOME_RATE_LIMIT_PER_MINUTE: '5000',
      // Stage 2.5: never the laptop's real speech service (port 8765): an unused address, so the Talk check sees it missing
      HOME_SPEECH_URL: 'http://127.0.0.1:18766',
      ...extra,
    },
  });
  for (let i = 0; i < 60; i++) {
    try {
      const health = await (await fetch(`http://127.0.0.1:${PORT[name]}/api/health`)).json();
      if (health.ok && (name !== 'demo' || health.mqtt || !mqtt)) return;
    } catch {
      // not ready yet
    }
    await sleep(300);
  }
  throw new Error(`the ${name} server did not start`);
}

/** Makes the test broker's passwords, topic rules and certificates, once. */
function prepareBroker() {
  runPython([SECURE, 'setup', '--folder', MQTT, '--port', String(PORT.broker), '--tls-port', String(PORT.brokerTls), '--test']);
  MOSQUITTO = runPython([SECURE, 'where']).trim();
  LOGINS = JSON.parse(readFileSync(path.join(MQTT, 'logins.json'), 'utf8'));
}

export async function startBroker() {
  start('broker', MOSQUITTO, ['-c', path.join(MQTT, 'mosquitto.conf')]);
  for (let i = 0; i < 40 && !((await inUse(PORT.broker)) && (await inUse(PORT.brokerTls))); i++) await sleep(300);
}

/** A pretend Ollama on 127.0.0.1 (fake_ollama.py). The real model is measured by backend/tools/llm_eval.py instead. */
export const FAKE_OLLAMA = `http://127.0.0.1:${PORT.ollama}`;
export async function startFakeOllama() {
  start('fake-ollama', PYTHON, ['-B', path.join(FRONTEND, 'tests', 'browser', 'fake_ollama.py'), String(PORT.ollama)]);
  for (let i = 0; i < 40 && !(await inUse(PORT.ollama)); i++) await sleep(200);
}

/** A pretend Groq on 127.0.0.1 (fake_groq.py). Nothing in the browser checks ever contacts the real Groq. */
export const FAKE_GROQ = `http://127.0.0.1:${PORT.groq}`;
export async function startFakeGroq() {
  start('fake-groq', PYTHON, ['-B', path.join(FRONTEND, 'tests', 'browser', 'fake_groq.py'), String(PORT.groq)]);
  for (let i = 0; i < 40 && !(await inUse(PORT.groq)); i++) await sleep(200);
}

export function startSimulator() {
  start('simulator', PYTHON, ['-B', SIMULATOR, '--login', path.join(MQTT, 'simulator.json')]);
}

/** Makes something happen in the simulator, for example "fire". See simulator/sim.py. */
export function scenario(name) {
  runPython([SIMULATOR, 'scenario', name, '--login', path.join(MQTT, 'simulator.json')]);
}

/**
 * One MQTT client that logs in as `username` (or as nobody), with TLS, and tries what the plan says (see probe.py).
 * The password goes in on stdin. Returns what the broker answered and what arrived.
 */
export function probe({ username, password, ...plan }) {
  const r = spawnSync(PYTHON, ['-B', path.join(FRONTEND, 'tests', 'browser', 'probe.py')], {
    input: JSON.stringify({ port: PORT.brokerTls, ca_file: MQTT_CA, username, password: password ?? LOGINS[username] ?? '', ...plan }),
    encoding: 'utf8',
    env: environment({}),
  });
  if (r.status !== 0) throw new Error(r.stderr || String(r.error));
  return JSON.parse(r.stdout);
}

/** Pretend boards (see boards.py). `commands` has every command the server has sent. Stop the simulator first. */
export async function startBoards() {
  const login = { TEST_MQTT_USERNAME: 'test-boards', TEST_MQTT_PASSWORD: LOGINS['test-boards'], TEST_MQTT_CA_FILE: MQTT_CA };
  const p = spawn(PYTHON, ['-B', path.join(FRONTEND, 'tests', 'browser', 'boards.py'), String(PORT.brokerTls)], { cwd: WORK, env: environment(login), windowsHide: true });
  started.set('boards', p);
  p.stderr.pipe(createWriteStream(path.join(WORK, 'boards.log'), { flags: 'a' }));
  const waiting = new Map();
  const boards = {
    commands: [],
    connected: 0,
    send: (topic, payload, retain = false) =>
      new Promise((resolve) => {
        const id = waiting.size + Math.random();
        waiting.set(id, resolve);
        p.stdin.write(`${JSON.stringify({ id, topic, payload, retain })}\n`);
      }),
  };
  createInterface({ input: p.stdout }).on('line', (line) => {
    const message = JSON.parse(line);
    if (message.connected) boards.connected += 1;
    else if (message.command) boards.commands.push(message.command);
    else waiting.get(message.done)?.();
  });
  for (let i = 0; i < 150 && !boards.connected; i++) await sleep(200);
  if (!boards.connected) throw new Error('the pretend boards did not connect');
  return boards;
}

async function startApp() {
  start('expo', process.execPath, [path.join(FRONTEND, 'node_modules', 'expo', 'bin', 'cli'), 'start', '--port', String(PORT.app), '--localhost'], {
    cwd: FRONTEND,
    env: { CI: '1', EXPO_NO_TELEMETRY: '1', EXPO_OFFLINE: '1', BROWSER: 'none' },
  });
  let page = '';
  for (let i = 0; i < 120 && !page; i++) {
    try {
      const r = await fetch(APP);
      if (r.ok) page = await r.text();
    } catch {
      // not ready yet
    }
    if (!page) await sleep(500);
  }
  const title = /<title[^>]*>([^<]*)/.exec(page)?.[1];
  if (title !== APP_TITLE) throw new Error(`${APP} is not the JARVIS app (its title is "${title}")`);
  console.log(`Checked: ${APP} is the JARVIS app ("${title}")`);
}

export async function startEverything() {
  if (/onedrive/i.test(WORK)) throw new Error('The temporary folder is in OneDrive, which can damage databases.');
  if (!existsSync(PYTHON)) throw new Error(`Set up the backend first: there is no ${PYTHON}`);
  for (const [name, port] of Object.entries(PORT)) {
    if (await inUse(port)) throw new Error(`Port ${port} (${name}) is already in use. Nothing was stopped.`);
  }

  // demo: 8 days of fake history with gaps. empty: nothing. partial: temperature and plant 3 only.
  runPython([path.join(BACKEND, 'tools', 'seed_history.py'), '--db', path.join(WORK, 'demo-demo.db'), '--with-gaps']);
  const partial = path.join(WORK, 'partial.py');
  writeFileSync(
    partial,
    `import sqlite3, sys, time
sys.path.insert(0, sys.argv[1])
from app.db import SCHEMA
now = time.time()
con = sqlite3.connect(sys.argv[2])
con.executescript(SCHEMA)
con.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", [
    (now - 600, "temp_c", 21.0), (now - 300, "temp_c", 23.5),
    (now - 900, "soil_3", 30.0), (now - 840, "soil_3", 0.0),
])
con.commit()
con.close()
`,
  );
  runPython([partial, BACKEND, path.join(WORK, 'demo-partial.db')]);

  prepareBroker();
  await startBroker();
  for (const name of SERVERS) await startServer(name);
  startSimulator();
  await startApp();
}

export async function stopEverything() {
  for (const name of [...started.keys()].reverse()) await stop(name);
  // The browser can need a while to close if the computer is low on memory.
  let busy = [];
  for (const end = Date.now() + 30_000; ; ) {
    await sleep(1000);
    busy = [];
    for (const port of Object.values(PORT)) if (await inUse(port)) busy.push(port);
    if (!busy.length || Date.now() > end) break;
  }
  console.log(busy.length ? `WARNING: ports still in use: ${busy.join(', ')}` : 'All test ports are free again.');
  try {
    rmSync(WORK, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 });
  } catch {
    console.log(`Could not delete the temporary folder ${WORK}`);
  }
}

/** The Android code, built the way Expo Go would ask for it. This does not run it. */
export async function buildAndroid() {
  const manifest = await (await fetch(APP, { headers: { 'expo-platform': 'android', accept: 'application/json' } })).json();
  const bundle = new URL(manifest.launchAsset.url);
  bundle.host = new URL(APP).host;
  const r = await fetch(bundle);
  return { status: r.status, platform: bundle.searchParams.get('platform'), code: await r.text() };
}

// ---- the browser -------------------------------------------------------------------------

const VISIBLE = `(e) => e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && !e.closest('[aria-hidden="true"], [inert]')`;
const ROLES = {
  button: 'button, [role="button"]',
  radio: '[role="radio"]',
  tab: '[role="tab"], a[href]',
  switch: 'input[type="checkbox"], [role="switch"]',
  input: 'input:not([type="checkbox"]), textarea',
};

export class Page {
  problems = []; // console warnings and errors, and crashes
  requests = []; // every request for analytics
  lastBody = null; // the newest real or made-up analytics answer
  /** Given a request, can return { delay } and/or { status, body or raw } to replace the real answer. */
  handler = null;
  /** The same for alerts and the alarm. { wait: promise } holds the answer. With { lost: true } the real server gets the request, but its answer is lost. */
  safetyHandler = null;
  safetyRequests = []; // every request for alerts and the alarm
  frames = []; // every live message, and when it arrived

  #id = 0;
  #waiting = new Map();
  #answers = new Set();

  static async open() {
    const browser = BROWSERS.find((b) => b && existsSync(b));
    if (!browser) throw new Error('Chrome or Edge was not found. Set CHROME_PATH to its full path.');
    start('browser', browser, [
      '--headless=new', `--remote-debugging-port=${PORT.browser}`, `--user-data-dir=${path.join(WORK, 'profile')}`,
      '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', // Stage 2.4: a pretend microphone (a tone), never a real one
      '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-background-networking', '--disable-sync', 'about:blank',
    ]);
    let target;
    for (let i = 0; i < 50 && !target; i++) {
      try {
        target = (await (await fetch(`http://127.0.0.1:${PORT.browser}/json`)).json()).find((t) => t.type === 'page');
      } catch {
        // not ready yet
      }
      if (!target) await sleep(200);
    }
    const page = new Page();
    page.ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((r) => (page.ws.onopen = r));
    page.ws.onmessage = (m) => page.#receive(JSON.parse(m.data));
    for (const domain of ['Page', 'Runtime', 'Network']) await page.send(`${domain}.enable`);
    await page.size(390, 844);
    await page.send('Fetch.enable', { patterns: ['analytics', 'alerts', 'alarm'].map((name) => ({ urlPattern: `*/api/${name}*` })) });
    return page;
  }

  send(method, params = {}) {
    const id = ++this.#id;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => this.#waiting.set(id, { resolve, reject, method }));
  }

  async #receive({ id, method, params: p, result, error }) {
    if (id) {
      const w = this.#waiting.get(id);
      this.#waiting.delete(id);
      if (error) w.reject(new Error(`${w.method}: ${error.message}`));
      else w.resolve(result);
    } else if (method === 'Runtime.exceptionThrown') {
      this.problems.push(`crash: ${p.exceptionDetails.exception?.description ?? p.exceptionDetails.text}`.slice(0, 300));
    } else if (method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(p.type)) {
      this.problems.push(`${p.type}: ${p.args.map((a) => a.value ?? a.description ?? '').join(' ')}`.slice(0, 300));
    } else if (method === 'Network.responseReceived' && p.response.url.includes('/api/analytics?') && p.type !== 'Preflight') {
      this.#answers.add(p.requestId);
    } else if (method === 'Network.loadingFinished' && this.#answers.has(p.requestId)) {
      try {
        this.lastBody = JSON.parse((await this.send('Network.getResponseBody', { requestId: p.requestId })).body);
      } catch {
        // not JSON, or the page has moved on
      }
    } else if (method === 'Network.webSocketFrameReceived') {
      this.frames.push({ at: Date.now(), data: p.response.payloadData });
    } else if (method === 'Fetch.requestPaused') {
      await this.#answer(p);
    }
  }

  async #answer({ requestId, request }) {
    if (request.method === 'OPTIONS') {
      this.send('Fetch.continueRequest', { requestId }).catch(() => {});
      return;
    }
    const { pathname, searchParams } = new URL(request.url);
    const analytics = pathname === '/api/analytics';
    const entry = { url: request.url, method: request.method, pathname, range: searchParams.get('range'), auth: request.headers.Authorization };
    (analytics ? this.requests : this.safetyRequests).push(entry);
    const plan = (analytics ? this.handler : this.safetyHandler)?.(entry) ?? {};
    if (plan.delay) await sleep(plan.delay);
    await plan.wait;
    if (plan.lost) {
      await fetch(request.url, { method: request.method, headers: request.headers, body: request.postData });
      this.send('Fetch.failRequest', { requestId, errorReason: 'ConnectionReset' }).catch(() => {});
      return;
    }
    const sent = plan.status
      ? this.send('Fetch.fulfillRequest', {
          requestId,
          responseCode: plan.status,
          responseHeaders: [
            { name: 'Access-Control-Allow-Origin', value: APP },
            { name: 'Content-Type', value: 'application/json' },
          ],
          body: Buffer.from(plan.raw ?? JSON.stringify(plan.body)).toString('base64'),
        })
      : this.send('Fetch.continueRequest', { requestId });
    sent.then(() => (entry.done = true)).catch(() => (entry.cancelled = true));
  }

  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  }

  size(width, height) {
    return this.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  }

  timeZone(id) {
    return this.send('Emulation.setTimezoneOverride', { timezoneId: id });
  }

  path() {
    return this.eval('location.pathname');
  }

  async goto(pathname) {
    // Marks the old page, so it is never mistaken for the new one, even when both have the same address.
    await this.eval('window.__oldPage = true');
    await this.send('Page.navigate', { url: APP + pathname });
    await this.until(`!window.__oldPage && document.readyState === 'complete' && !!document.querySelector('#root')?.innerText.trim()`, 90_000, `${pathname} to open`);
  }

  /** The text someone could see, with " | " between separate pieces. */
  // Stage 2.5: the whole page, as a person sees it (a dialog such as Conversations is drawn outside #root).
  text() {
    return this.eval(`(() => {
      const visible = ${VISIBLE}, walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), out = [];
      while (walk.nextNode()) { const n = walk.currentNode; if (n.textContent.trim() && visible(n.parentElement)) out.push(n.textContent.trim()); }
      return out.join(' | ');
    })()`);
  }

  async #fail(message) {
    throw new Error(`${message}\n   path: ${await this.path()}\n   text: ${(await this.text()).slice(0, 600)}`);
  }

  async until(expression, timeout = 10_000, what = expression) {
    for (const end = Date.now() + timeout; Date.now() < end; await sleep(50)) {
      try {
        if (await this.eval(expression)) return;
      } catch {
        // the page is changing
      }
    }
    await this.#fail(`timed out waiting for ${what}`);
  }

  async untilText(wanted, timeout = 10_000) {
    for (const end = Date.now() + timeout; Date.now() < end; await sleep(50)) {
      try {
        const text = await this.text();
        if (wanted instanceof RegExp ? wanted.test(text) : text.includes(wanted)) return text;
      } catch {
        // the page is changing
      }
    }
    return this.#fail(`timed out waiting for the text ${wanted}`);
  }

  /** Finds something visible by role and name, scrolls to it, and checks that nothing covers it. */
  find(role, name) {
    return this.eval(`(async () => {
      const name = ${JSON.stringify(name)}, visible = ${VISIBLE};
      const label = (e) => (e.getAttribute('aria-label') || e.placeholder || e.innerText || '').trim();
      for (const e of document.querySelectorAll(${JSON.stringify(ROLES[role])})) {
        if (!visible(e) || (label(e) !== name && !(${role === 'tab'} && label(e).split('\\n').pop() === name))) continue;
        e.scrollIntoView({ block: 'center' });
        await new Promise((r) => setTimeout(r, 60));
        const b = e.getBoundingClientRect(), x = b.x + b.width / 2, y = b.y + b.height / 2, top = document.elementFromPoint(x, y);
        if (top && (e.contains(top) || top.contains(e))) return { x, y, disabled: e.getAttribute('aria-disabled') === 'true' || e.disabled === true };
      }
      return null;
    })()`);
  }

  async press({ x, y }) {
    for (const type of ['mousePressed', 'mouseReleased']) await this.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
  }

  /** Turns touch on or off. This is a browser's version of touch, not a real phone. */
  touch(on) {
    return this.send('Emulation.setTouchEmulationEnabled', on ? { enabled: true, maxTouchPoints: 1 } : { enabled: false });
  }

  async tap({ x, y }) {
    await this.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
    await sleep(60);
    await this.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  }

  /** Moves one finger from one place to another. */
  async drag(from, to) {
    await this.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] });
    for (let i = 1; i <= 10; i++) {
      const at = (a, b) => a + ((b - a) * i) / 10;
      await this.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: at(from.x, to.x), y: at(from.y, to.y) }] });
      await sleep(20);
    }
    await this.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await sleep(500);
  }

  async key(key) {
    const windowsVirtualKeyCode = { Enter: 13, Tab: 9 }[key];
    const text = key === 'Enter' ? '\r' : undefined;
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', key, code: key, windowsVirtualKeyCode, text });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', key, code: key, windowsVirtualKeyCode });
  }

  async click(role, name) {
    let found = null;
    for (const end = Date.now() + 8000; !found && Date.now() < end; ) {
      found = await this.find(role, name);
      if (!found) await sleep(100);
    }
    if (!found) await this.#fail(`there is no visible ${role} called "${name}"`);
    await this.press(found);
  }

  async type(label, value) {
    await this.click('input', label);
    await this.eval('document.activeElement.select?.()');
    await this.send('Input.insertText', { text: value });
  }

  /** Saves the server address and token, as the Settings screen does in a browser. */
  configure(serverUrl, token = TOKEN) {
    return this.eval(`localStorage.setItem('home.server_url', ${JSON.stringify(serverUrl)}); localStorage.setItem('home.api_token', ${JSON.stringify(token)})`);
  }

  /** Saves a picture of the visible page, if the SHOTS environment variable names a folder. */
  async shot(name, { fullPage = false } = {}) {
    if (!process.env.SHOTS) return;
    mkdirSync(process.env.SHOTS, { recursive: true });
    const size = await this.eval('({ w: innerWidth, h: innerHeight })');
    if (fullPage) {
      // The app scrolls inside the page, so the window is made tall enough to show everything.
      const height = await this.eval(`Math.max(...[...document.querySelectorAll('#root *')].filter(${VISIBLE}).map((e) => e.scrollHeight))`);
      await this.size(size.w, Math.ceil(height));
      await sleep(500);
    }
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    writeFileSync(path.join(process.env.SHOTS, `${name}.png`), Buffer.from(data, 'base64'));
    if (fullPage) await this.size(size.w, size.h);
  }
}
