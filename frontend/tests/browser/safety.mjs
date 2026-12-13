// How old information is, critical alerts, and silencing the alarm, in the real app. Run by analytics.mjs.
// To run only these:  $env:ONLY = '^S'
//
// The server, broker and database are real. The boards are pretend ones, so that they send exactly what each check
// needs. Nothing here tests a real alarm. climate.mjs uses the same pretend house.
import { climateChecks } from './climate.mjs';
import { cloudChecks } from './cloud.mjs';
import { llmChecks } from './llm.mjs';
import { modeChecks } from './modes.mjs';
import { mqttChecks } from './mqtt.mjs';
import { nluChecks } from './nlu.mjs';
import { historyChecks } from './history.mjs';
import { memoryChecks } from './memory.mjs';
import { reliabilityChecks } from './reliability.mjs';
import { database, runPython, scenario, sleep, startBoards, startBroker, startServer, startSimulator, stop, TOKEN, url } from './harness.mjs';

const LIMIT = 6; // seconds. A short server setting, so the checks do not take long.
const SETTINGS = { HOME_READING_FRESH_SECONDS: String(LIMIT) };
const [ENV, SOIL, FIRE, DOOR, BUZZER] = ['home/env/bathroom', 'home/plant/soil', 'home/sensor/fire', 'home/door/state', 'home/actuator/buzzer/state'];
const BUZZER_COMMAND = 'home/actuator/buzzer/command';
const GREEN = 'rgb(61, 220, 151)';
const CLEAR = { flame: false, gas_level: 8 };
// Words that would promise safety. The two exceptions say that it is not proved.
const PROMISE = /all quiet|all clear|everything is (ok|fine|safe)|(house|you) (is|are) safe|no fire\b|no gas leak/i;
const promises = (text) => PROMISE.test(text.replaceAll('does not prove that the house is safe', ''));

export async function safetyChecks(ctx) {
  const { page, check, assert, flat } = ctx;
  const words = async () => flat(await page.text());
  const server = async (path, body) => {
    const r = await fetch(url('demo') + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    return { status: r.status, body: await r.json() };
  };
  const until = async (what, test, timeout = 15_000) => {
    for (const end = Date.now() + timeout; Date.now() < end; await sleep(100)) if (await test()) return;
    throw new Error(`timed out waiting for ${what}\n   text: ${(await words()).slice(0, 500)}`);
  };
  /** Waits until the visible text matches, and returns it as one line. */
  const see = async (wanted, timeout) => {
    let text = '';
    await until(String(wanted), async () => {
      text = await words();
      return wanted instanceof RegExp ? wanted.test(text) : text.includes(wanted);
    }, timeout);
    return text;
  };
  /** The colour of some visible text. */
  const colorOf = (text) =>
    page.eval(`(() => {
      const e = [...document.querySelectorAll('#root *')].find((e) => e.childElementCount === 0 && e.textContent.trim() === ${JSON.stringify(text)} && e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'));
      return e ? getComputedStyle(e).color : null;
    })()`);

  // ---- the pretend house ---------------------------------------------------------------------------------
  await stop('simulator');
  await stop('server-demo');
  await stop('broker');
  let boards;

  /** A new broker (so nothing is stored), a new server, and no alerts. */
  /** clean: false keeps the alerts and the saved settings, like a real restart. whileStopped runs while no server is running. */
  const restart = async ({ broker = true, settings = {}, clean = true, whileStopped, waitForMqtt = true, cloud = false } = {}) => {
    beat(null);
    await stop('server-demo');
    await whileStopped?.();
    if (broker) {
      await stop('boards');
      await stop('broker');
      await startBroker();
      boards = await startBoards();
    }
    if (clean) {
      runPython(['-c', 'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("DELETE FROM alerts"); c.execute("DELETE FROM settings"); c.commit()', database('demo')]);
    }
    await startServer('demo', { ...SETTINGS, ...settings }, { mqtt: waitForMqtt, cloud });
  };
  const addAlerts = (rows) =>
    runPython([
      '-c',
      `import json, sqlite3, sys, time
c = sqlite3.connect(sys.argv[1])
c.executemany("INSERT INTO alerts (ts, type, severity, message) VALUES (?, ?, ?, ?)", [(time.time() - 7200, *row) for row in json.loads(sys.argv[2])])
c.commit()`,
      database('demo'),
      JSON.stringify(rows),
    ]);
  const several = (n, severity, type, name) => Array.from({ length: n }, (_, i) => [type, severity, `${name} ${i + 1}`]);

  // Sends readings every second, like a real board.
  let timer = null;
  function beat(fire, others = true) {
    clearInterval(timer);
    timer = null;
    if (!fire) return;
    const send = () => {
      boards.send(FIRE, fire);
      if (others) {
        boards.send(ENV, { temp_c: 24.1, humidity: 52, iaq: 80 });
        boards.send(SOIL, { plants: [{ id: 1, moisture_pct: 48 }, { id: 2, moisture_pct: 60 }] });
      }
    };
    send();
    timer = setInterval(send, 1000);
  }
  const online = async (...names) => {
    for (const name of names.length ? names : ['plant', 'door', 'cam']) await boards.send(`home/node/${name}/status`, { online: true }, true);
  };
  /** Everything is online and reporting, and the alarm is reported as on. There can already be critical alerts. */
  const normal = async () => {
    await online();
    await boards.send(DOOR, { locked: true }, true);
    await boards.send(BUZZER, { on: true }, true);
    beat(CLEAR);
    await until('a working house', async () => (await server('/api/alarm')).body.reasons.every((r) => r.code === 'critical_alert'));
  };
  const open = async (path = '/') => {
    await page.configure(url('demo'));
    await page.goto(path);
  };
  /** Text that goes off the screen, small buttons, and a page that scrolls sideways. */
  const problemsOnPage = () =>
    page.eval(`(() => {
      const visible = (e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'), out = [];
      for (const e of document.querySelectorAll('#root *')) {
        if (!visible(e)) continue;
        const b = e.getBoundingClientRect();
        if (e.childElementCount === 0 && e.textContent.trim() && (b.left < -0.5 || b.right > innerWidth + 0.5)) out.push('outside: ' + e.textContent);
        if (e.getAttribute('role') === 'button' && b.height < 47.5) out.push('small button: ' + e.textContent + ' ' + b.height);
      }
      if (document.documentElement.scrollWidth > innerWidth) out.push('the page scrolls sideways');
      return out;
    })()`);
  /** Opens a tab without loading the page again. */
  const tab = (name) => page.click('tab', name);

  // ---- how old readings are ---------------------------------------------------------------------------------

  await check('S10 with no boards, sensors are unavailable and nothing is made up', async () => {
    await restart();
    await open();
    await see('Connected');
    await see('Fire and gas cannot be checked now');
    const home = await words();
    assert(/Temperature Unavailable Humidity Unavailable Sensor unavailable · No reading received/.test(home), home);
    assert(/Flame sensor Unavailable Gas level \(alert at 60\) Unavailable/.test(home), home);
    assert(/Soil moisture Sensor unavailable · No reading received/.test(home), home);
    assert(!/\b0 ?%|\b0 \/ 100|0\.0|No flame detected|Live reading/.test(home) && !promises(home), home);
    for (const pill of ['Connected', 'Door: unknown']) assert((await colorOf(pill)) !== GREEN, `${pill} is green`);
    await page.shot('home-no-data-phone', { fullPage: true });
  });

  await check('S11 a live reading counts up, and becomes outdated without any new message', async () => {
    await restart();
    await online();
    await boards.send(DOOR, { locked: true }, true);
    await open();
    await see('Connected');
    // Just after a regular message, so the next one is later than the limit.
    const before = page.frames.length;
    await until('a regular message', () => page.frames.length > before, 12_000);
    await boards.send(ENV, { temp_c: 24.1, humidity: 52 });
    await boards.send(FIRE, CLEAR);
    await boards.send(SOIL, { plants: [{ id: 1, moisture_pct: 48 }] });
    await see(/24\.1 °C.*52 %.*Live reading · Updated (just now|1 second ago)/);
    await sleep(300);
    const frames = page.frames.length;
    const began = Date.now();
    await see('Live reading · Updated 3 seconds ago', 5000);
    assert(!(await words()).includes('Outdated'), 'it was outdated too early');
    await see(/24\.1 °C.*52 %.*Outdated reading · Last known value from 6 seconds ago/, 8000);
    const took = (Date.now() - began) / 1000;
    // The three readings can arrive up to a second apart on a slow computer, and each one has its own age.
    const home = await see(/^(?!.*Live reading)/, 2000);
    assert(page.frames.length === frames, `${page.frames.length - frames} live messages arrived, so this did not test the app's own clock`);
    assert(took > 4 && took < 8, `it took ${took} s with a limit of ${LIMIT} s`);
    assert(home.includes('Fire and gas cannot be checked now') && /Plant 1 48 %/.test(home), home);
    assert(home.includes('Last known: no flame') && !home.includes('No flame detected'), 'an old reading sounds current');
    assert((await colorOf('Connected')) !== GREEN, 'Connected is green above outdated readings');
    assert(home.includes('Door: locked') && (await colorOf('Door: locked')) === GREEN, 'the door only reports changes, so it is not outdated');
    console.log(`      outdated after about ${took.toFixed(1)} s (limit ${LIMIT} s, set on the server), with no live message`);
    await page.shot('home-outdated-phone', { fullPage: true });
    await tab('Plants');
    await see(/Plant 1 48 %.*Outdated reading/);
    await page.shot('plants-outdated-phone', { fullPage: true });
    // A new page gets the same answer from the server.
    await open();
    await see('Outdated reading');
    assert(!(await words()).includes('Live reading'), 'reloading the page made it look live');
    beat(CLEAR);
    await see(/Live reading.*Live reading/);
    await page.shot('home-normal-phone', { fullPage: true });
  });

  await check('S12 invalid, missing and stored readings each have their own label', async () => {
    await restart();
    await online();
    await open();
    await boards.send(ENV, { temp_c: 21, humidity: 40 });
    await boards.send(ENV, { temp_c: 21, humidity: 900 });
    await see(/Humidity 40 % The newest reading was not valid/);
    await boards.send(FIRE, { gas_level: 0 });
    const home = await see(/Flame sensor Unavailable Sensor unavailable · No reading received Gas level \(alert at 60\) 0 \/ 100 Live reading/);
    assert(home.includes('Fire cannot be checked now') && !home.includes('No flame detected'), home);

    await restart();
    await boards.send(ENV, { temp_c: 19, humidity: 33 }, true);
    await boards.send(FIRE, CLEAR, true);
    await boards.send(DOOR, { locked: true }, true);
    await restart({ broker: false }); // now the server only has what the broker stored
    await open();
    const stored = await see(/19\.0 °C Humidity 33 % Last known value · Time unknown/);
    assert(stored.includes('Fire and gas cannot be checked now') && stored.includes('Door last known: locked'), stored);
    assert((await colorOf('Door last known: locked')) !== GREEN, 'a stored door state is green');
    assert(!stored.includes('Live reading') && !promises(stored), stored);
  });

  await check('S13 danger stays visible when it is old, when the broker is lost and when the server stops', async () => {
    await restart();
    await normal();
    await open();
    await see('No danger in the latest readings. This does not prove that the house is safe.');
    beat(null);
    await boards.send(FIRE, { flame: true, gas_level: 85 });
    const now = await see(/Danger: flame detected and high gas level.*leave and call emergency services.*Flame detected.*85 \/ 100/);
    assert(/1 open critical alert.*See critical alerts.*Danger: flame/.test(now), 'the critical alert should come first');
    assert((await colorOf('Connected')) !== GREEN, 'Connected is green above a danger');
    await page.shot('home-danger-phone', { fullPage: true });
    const old = await see(/Last known danger: flame detected and high gas level.*Treat it as a real danger.*Last known: flame.*Outdated reading/, 12_000);
    assert(!/[^n] danger: flame/i.test(old.replaceAll('Last known danger', '')), old);
    await page.shot('home-last-known-danger-phone', { fullPage: true });

    await stop('broker');
    await see(/House not connected.*The server cannot reach the house.*Last known danger: flame detected/, 20_000);
    await page.shot('home-mqtt-down-phone', { fullPage: true });
    await page.size(1280, 800);
    await page.shot('home-mqtt-down-desktop', { fullPage: true });
    await page.size(390, 844);

    await stop('server-demo');
    await see(/Offline, retrying.*The app cannot reach the server.*open critical alert.*Last known danger: flame detected.*Connection lost · Last known value/, 20_000);
    assert(!promises(await words()) && !(await words()).includes('Live reading'), await words());
    await page.shot('home-server-stopped-phone', { fullPage: true });
  });

  await check('S14 the broker and the server come back, and nothing looks live until there is something new', async () => {
    await restart();
    await normal();
    await server('/api/armed', { armed: true });
    await open();
    await see(/Connected.*Armed.*Door: locked/);
    assert((await colorOf('Armed')) === GREEN, 'armed should be green while everything is connected');
    beat(null);
    await stop('broker');
    await see(/House not connected.*Connection lost · Last known value.*Armed, but the house is not connected.*Door last known: locked/, 20_000);
    for (const pill of ['Armed, but the house is not connected', 'Door last known: locked']) assert((await colorOf(pill)) !== GREEN, `${pill} is green`);
    await sleep((LIMIT + 1) * 1000); // a reading that is still new enough would rightly be live again
    await startBroker(); // a new broker has nothing stored
    await see(/Home Connected.*Door last known: locked.*cannot be confirmed now/, 40_000);
    assert(!(await words()).includes('Live reading'), 'an old reading looks live after reconnecting');
    await until('the boards', () => boards.connected > 1);
    await boards.send(DOOR, { locked: true }, true);
    beat(CLEAR);
    await see(/Live reading.*Door: locked/);

    beat(null);
    await stop('server-demo');
    await see('Offline, retrying', 20_000);
    await startServer('demo', SETTINGS);
    const after = await see(/Home Connected.*Fire and gas cannot be checked now.*Temperature Unavailable/, 40_000);
    assert(after.includes('Door last known: locked') && !after.includes('Live reading'), after);
  });

  /** Changes live messages before the app sees them. The code can use `m`, the message, and returns true to drop it. */
  const changeMessages = async (code) => {
    const { identifier } = await page.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `(() => {
        const Real = window.WebSocket, change = (m) => { ${code} };
        window.WebSocket = class extends Real {
          set onmessage(f) {
            super.onmessage = (event) => {
              let m; try { m = JSON.parse(event.data); } catch { return f(event); }
              if (!change(m)) f({ data: JSON.stringify(m) });
            };
          }
        };
      })()`,
    });
    return () => page.send('Page.removeScriptToEvaluateOnNewDocument', { identifier });
  };

  await check('S15 if the messages stop, the connection is lost even though it still looks open', async () => {
    await restart();
    await normal();
    const undo = await changeMessages(`if (m.live) m.live.heartbeat_seconds = 1; return window.__silent === true;`);
    try {
      await open();
      await see(/Home Connected.*Live reading/);
      await page.eval('window.__silent = true');
      const text = await see(/Connection lost The app cannot reach the server.*Connection lost · Last known value/, 8000);
      assert(/Offline, retrying|Connecting/.test(text), text);
      await page.eval('window.__silent = false');
      await see(/Home Connected.*Live reading/, 20_000);
    } finally {
      await undo();
    }
  });

  await check('S16 an older server never looks live, safe or complete', async () => {
    await restart();
    await normal();
    addAlerts([['intrusion', 'critical', 'Recent intruder']]);
    const undo = await changeMessages('delete m.live; return false;');
    page.safetyHandler = ({ pathname }) => (['/api/alerts/critical', '/api/alarm'].includes(pathname) ? { status: 404, body: { detail: 'Not Found' } } : {});
    try {
      await open();
      const text = await see(/Update the server This server cannot say how old its information is.*Last known value · Time unknown/);
      assert(text.includes('Fire and gas cannot be checked now') && !text.includes('Live reading') && !promises(text), text);
      await see(/At least 1 open critical alert.*Recent intruder.*cannot list every critical alert/);
      for (const pill of ['Connected', 'Door last known: locked']) assert((await colorOf(pill)) !== GREEN, `${pill} is green`);
      await tab('Security');
      boards.commands.length = 0;
      await page.click('button', 'Silence alarm');
      await see('The command was not sent This server cannot check if it is safe.');
      assert(boards.commands.length === 0, JSON.stringify(boards.commands));
    } finally {
      await undo();
    }
  });

  // ---- critical alerts -------------------------------------------------------------------------------------------

  await check('S20 no critical alerts is never called safe, and a failure is never called none', async () => {
    await restart();
    await normal();
    page.safetyHandler = ({ pathname }) => (pathname.startsWith('/api/alerts') ? { delay: 1500 } : {});
    await open('/alerts');
    const loading = await see('Checking for critical alerts…');
    assert(!/no open critical|no other/.test(loading), loading);
    await see('There are no open critical alerts. This does not prove that the house is safe.');
    await see('There are no other recent alerts.');
    assert(!promises(await words()), await words());

    page.safetyHandler = ({ pathname }) => (pathname.startsWith('/api/alerts') ? { status: 500, body: {} } : {});
    await open('/alerts');
    const failed = await see(/Critical alerts could not be checked The server answered with an error \(500\).*Try again.*The recent alerts could not be loaded/);
    assert(!/no open critical|no other/.test(failed), failed);
    await page.shot('alerts-failed-phone');
    await tab('Home');
    await see('Critical alerts could not be checked');
    await tab('Alerts');
    page.safetyHandler = null;
    await page.click('button', 'Try again');
    await see('There are no open critical alerts.');

    // After it has loaded, losing the connection must not leave "there are none" on the screen.
    beat(null);
    await stop('server-demo');
    const lost = await see(/The app cannot check for new critical alerts now/, 20_000);
    assert(!/no open critical|no other/.test(lost) && lost.includes('The app cannot reach the server'), lost);
    await page.shot('alerts-server-stopped-phone');
    await open('/alerts'); // and opening the app without a server ends in an error, not in loading for ever
    const never = await see('Critical alerts could not be checked', 20_000);
    assert(!/Checking for critical|no open critical/.test(never), never);
  });

  await check('S21 an old critical alert stays visible behind 120 newer warnings, and is shown once', async () => {
    await restart();
    addAlerts([['intrusion', 'critical', 'Old unresolved intruder alert'], ...several(120, 'warning', 'plant_dry', 'Test warning')]);
    await normal();
    await open();
    await see(/1 open critical alert Intruder : Old unresolved intruder alert \( 2 h ago \)/);
    await page.shot('home-critical-phone', { fullPage: true });
    await page.click('button', 'See critical alerts');
    const text = await see(/1 open critical alert Got it means that you have seen an alert\. It does not mean that the danger is over\..*Old unresolved intruder alert.*Other recent alerts.*Test warning 120/);
    assert(text.split('Old unresolved intruder alert').length === 2, 'it is shown more than once');
    assert((text.match(/Test warning \d+/g) ?? []).length === 50, 'the recent list should be the same as before');
    await page.shot('alerts-phone');
    await page.size(1280, 800);
    await page.shot('alerts-desktop');
    await page.size(390, 844);
  });

  const critical = () => page.eval(`[...document.querySelectorAll('#root *')].filter((e) => e.childElementCount === 0 && /^Critical \\d+$/.test(e.textContent) && e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]')).map((e) => e.textContent)`);

  await check('S22 every one of 117 critical alerts can be reached, with the right count and no duplicates', async () => {
    await restart();
    addAlerts([...several(117, 'critical', 'fire', 'Critical'), ...several(60, 'warning', 'plant_dry', 'Test warning')]);
    await open('/alerts');
    await see('117 open critical alerts');
    assert((await critical()).length === 50, `${(await critical()).length} shown first`);
    await page.click('button', 'Show 50 more critical alerts (67 left)');
    await until('100 alerts', async () => (await critical()).length === 100);
    await page.click('button', 'Show 17 more critical alerts (17 left)');
    await until('117 alerts', async () => (await critical()).length === 117);
    const shown = await critical();
    assert(new Set(shown).size === 117 && shown[0] === 'Critical 117' && shown.at(-1) === 'Critical 1', 'some are missing, repeated or out of order');
    assert(!/more critical alerts/.test(await words()), 'there is nothing more to show');
  });

  await check('S23 acknowledging, here or in another open app, updates the list and the count', async () => {
    await restart();
    addAlerts([...several(12, 'critical', 'fire', 'Critical'), ['plant_dry', 'warning', 'Test warning']]);
    await normal();
    page.safetyRequests.length = 0; // earlier checks can leave requests that never finish
    await open('/alerts');
    await see('12 open critical alerts');
    // The app loads the alerts when it opens, and again when it connects. Wait for both, however slow the computer is.
    await until('the start to finish', async () => {
      const before = page.safetyRequests.length;
      await sleep(1500);
      return page.safetyRequests.length === before && page.safetyRequests.every((r) => r.done || r.cancelled);
    });
    page.safetyRequests.length = 0;
    await page.click('button', 'Got it');
    const text = await see(/11 open critical alerts.*Other recent alerts.*Critical 12/);
    assert(text.split('Critical 12').length === 2, 'the seen alert should be shown once, with the other alerts');
    await sleep(1500);
    const made = page.safetyRequests.map((r) => `${r.method} ${r.pathname}`);
    assert(made.length === 1 && made[0].startsWith('POST'), `one press made these requests: ${made.join(', ')}`);
    const all = (await server('/api/alerts/critical')).body;
    assert(all.total === 11, `the server has ${all.total}`);
    await server(`/api/alerts/${all.alerts[4].id}/ack`, {}); // another open app
    await see('10 open critical alerts');
    assert(!(await critical()).slice(0, 10).includes(all.alerts[4].message), 'the alert that was seen elsewhere is still open here');
    assert((await server('/api/alarm')).body.reasons.map((r) => r.code).join() === 'critical_alert', 'seeing some alerts must not allow silencing');

    page.safetyHandler = ({ method }) => (method === 'POST' ? { status: 500, body: {} } : {});
    await page.click('button', 'Got it');
    await see(/10 open critical alerts.*This was not saved, so the alert is still open/);
  });

  await check('S24 a new critical alert appears straight away, even during a slow request or after a failed one', async () => {
    await restart();
    await normal();
    await server('/api/armed', { armed: true });
    // The first answer is from before the alert, and only arrives after it.
    let release;
    const wait = new Promise((resolve) => (release = resolve));
    let first = true;
    page.safetyHandler = ({ pathname }) => {
      if (pathname !== '/api/alerts/critical' || !first) return {};
      first = false;
      return { wait, status: 200, body: { total: 0, alerts: [], next_before: null } };
    };
    await open('/alerts');
    await see('Checking for critical alerts…');
    await see('Other recent alerts');
    await until('the live connection', () => page.frames.some((f) => f.at > Date.now() - 2000));
    await boards.send('home/camera/event', { type: 'person', confidence: 0.9 });
    await see(/At least 1 open critical alert.*Possible intruder/);
    release();
    await until('the old answer', async () => !(await words()).includes('At least'));
    await sleep(1000);
    const text = await see(/1 open critical alert.*Possible intruder/);
    assert(text.split('Possible intruder').length === 2, `shown more than once: ${text}`);
    await tab('Home');
    await see(/1 open critical alert Intruder : Possible intruder/);
  });

  // ---- silencing the alarm -------------------------------------------------------------------------------------------

  const security = async () => {
    await open('/security');
    await see(/Alarm Last reported as on/);
    boards.commands.length = 0;
    page.safetyRequests.length = 0;
  };
  const buzzer = () => boards.commands.filter(([topic]) => topic === BUZZER_COMMAND);
  // S06: a live danger sounds the alarm by itself ({"action": "on", "seconds": 600}), and the boards keep sending the danger,
  // so that command can come at any time. Every other buzzer command (an "off", or a short "on" that would stop it) must
  // only ever come from a silence that was allowed.
  const notTheAlarm = () => buzzer().filter(([, p]) => !(p.action === 'on' && p.seconds === 600));
  const posts = () => page.safetyRequests.filter((r) => r.method === 'POST');
  const refusals = async (reason) => {
    await page.click('button', 'Silence alarm');
    const text = await see(/Not silenced\. It is not safe yet\. No command was sent, because:/);
    assert(reason.test(text), `${reason} is missing: ${text.slice(0, 700)}`);
    assert(posts().length === 0 && !text.includes('Yes, silence the alarm'), 'it should stop before asking for confirmation');
    await page.click('button', 'Close message');
  };
  /** The same request without the app, JARVIS, and the other requests that would stop the buzzer. */
  const directly = async () => {
    const silence = await server('/api/alarm/silence', { confirm: true });
    const off = await server('/api/actuators/buzzer', { action: 'off' });
    const timed = await server('/api/actuators/buzzer', { action: 'on', seconds: 0.1 });
    const jarvis = await server('/api/jarvis', { text: 'silence the alarm' });
    assert(silence.status === 409 && off.status === 403 && timed.status === 403, `${silence.status} ${off.status} ${timed.status}`);
    assert(jarvis.body.ok === false && jarvis.body.reply === `I have not done anything. ${silence.body.detail}`, jarvis.body.reply);
    await sleep(500);
    assert(notTheAlarm().length === 0, `sent: ${JSON.stringify(notTheAlarm())}`);
  };

  await check('S30 silencing is refused for every reason, in the app, directly and by JARVIS, and nothing is sent', async () => {
    await restart();
    await normal();
    await security();
    await page.shot('security-phone', { fullPage: true });

    beat({ flame: true, gas_level: 8 });
    await until('the flame', async () => (await server('/api/alarm')).body.reasons.length === 2);
    await page.click('button', 'Silence alarm');
    await see(/The last flame or gas reading shows danger\..*There is an open critical alert\./);
    await page.shot('security-refused-phone', { fullPage: true });
    await page.click('button', 'See critical alerts');
    await see(/1 open critical alert.*Got it/);
    for (const a of (await server('/api/alerts/critical')).body.alerts) await server(`/api/alerts/${a.id}/ack`, {});
    await tab('Security');
    await page.click('button', 'Close message');
    await refusals(/The last flame or gas reading shows danger/); // the alert was seen, but the danger is still there
    await directly();

    beat({ flame: false, gas_level: 75 });
    await until('the gas', async () => (await server('/api/state')).body.fire.gas_level === 75);
    await refusals(/The last flame or gas reading shows danger/);
    await directly();

    beat(null); // the danger gets old
    await sleep((LIMIT + 1) * 1000);
    for (const a of (await server('/api/alerts/critical')).body.alerts) await server(`/api/alerts/${a.id}/ack`, {});
    await refusals(/The last flame or gas reading shows danger.*no reliable new reading from the flame and gas sensors/);
    await directly();

    beat({ gas_level: 8 }); // only one sensor
    await until('the gas', async () => (await server('/api/state')).body.fire.gas_level === 8);
    await refusals(/no reliable new reading from the flame sensor\./);
    await directly();

    beat(CLEAR);
    await until('a safe house', async () => (await server('/api/alarm')).body.can_silence);
    await boards.send('home/node/door/status', { online: false }, true);
    await until('the board', async () => !(await server('/api/alarm')).body.can_silence);
    await refusals(/The door board is not confirmed as connected/);
    await directly();
    await online('door');

    addAlerts([['intrusion', 'critical', 'Hidden intruder'], ...several(120, 'warning', 'plant_dry', 'Test warning')]);
    await refusals(/There is an open critical alert/);
    await directly();
  });

  await check('S31 silencing needs a confirmation, and can be cancelled', async () => {
    await restart();
    await normal();
    await security();
    await page.click('button', 'Silence alarm');
    const text = await see('Silence the alarm? Only do this after you have checked the house. It does not put out a fire or stop a gas leak');
    assert(text.includes('Yes, silence the alarm Cancel'), text);
    await page.shot('security-confirm-phone', { fullPage: true });
    await page.click('button', 'Cancel');
    await until('the question to close', async () => !(await words()).includes('Yes, silence the alarm'));
    await sleep(500);
    assert(posts().length === 0 && buzzer().length === 0, 'cancelling sent something');
  });

  await check('S32 many quick presses send one command, and it is not called silent until the board reports', async () => {
    await restart();
    await normal();
    await security();
    const pressQuickly = async (name) => {
      const place = await page.find('button', name);
      await page.eval(`(() => { const e = document.elementFromPoint(${place.x}, ${place.y}).closest('[role="button"]'); for (let i = 0; i < 6; i++) e.click(); })()`);
    };
    await pressQuickly('Silence alarm');
    await see('Yes, silence the alarm');
    assert(page.safetyRequests.filter((r) => r.pathname === '/api/alarm').length === 1, 'the check was made more than once');
    page.safetyHandler = ({ method }) => (method === 'POST' ? { delay: 600 } : {});
    await pressQuickly('Yes, silence the alarm');
    await see('Sending…');
    const sent = await see(/Last reported as on .* A command to turn it off was sent .*, but it is not confirmed yet\..*Command sent This does not mean that the alarm has stopped/);
    assert(!/alarm (is|was) (silent|silenced|off)|has stopped\. (?!Its)/i.test(sent), sent);
    await page.shot('security-sent-phone', { fullPage: true });
    await sleep(1000);
    assert(posts().length === 1 && JSON.stringify(buzzer()) === JSON.stringify([[BUZZER_COMMAND, { action: 'off' }]]), `${posts().length} requests, ${JSON.stringify(buzzer())}`);
    await boards.send(BUZZER, { on: false }, true);
    const reported = await see(/Alarm Last reported as off (just now|\d seconds? ago)\. Silence alarm/);
    assert(!reported.includes('not confirmed yet'), reported);
    await page.shot('security-reported-off-phone', { fullPage: true });
  });

  await check('S33 danger after the question appears is still refused', async () => {
    await restart();
    await normal();
    await security();
    await page.click('button', 'Silence alarm');
    await see('Yes, silence the alarm');
    beat({ flame: true, gas_level: 8 });
    await until('the flame', async () => !(await server('/api/alarm')).body.can_silence);
    await page.click('button', 'Yes, silence the alarm');
    await see(/Not silenced\. It is not safe yet\..*The last flame or gas reading shows danger/);
    await sleep(500);
    assert(posts().length === 1 && notTheAlarm().length === 0, `${posts().length} requests, ${JSON.stringify(notTheAlarm())}`);
  });

  await check('S34 a failed delivery and a lost answer are not called the same thing, and nothing is tried again', async () => {
    await restart();
    await normal();
    await security();
    page.safetyHandler = ({ method }) => (method === 'POST' ? { status: 503, body: { detail: 'Could not reach the house. Is the broker running?' } } : {});
    await page.click('button', 'Silence alarm');
    await page.click('button', 'Yes, silence the alarm');
    await see('The command was not sent Could not reach the house.');
    await page.click('button', 'Close message');

    page.safetyHandler = ({ method }) => (method === 'POST' ? { lost: true } : {});
    page.safetyRequests.length = 0;
    await page.click('button', 'Silence alarm');
    await page.click('button', 'Yes, silence the alarm');
    const text = await see('The command may or may not have been sent');
    assert(text.includes('Check the alarm yourself. The app does not try again by itself.'), text);
    await sleep(2000);
    assert(posts().length === 1 && buzzer().length === 1, `${posts().length} requests, ${JSON.stringify(buzzer())}`);
    await page.shot('security-unsure-phone', { fullPage: true });
  });

  await check('S35 without the broker or the server, the app says so and sends nothing', async () => {
    await restart();
    await normal();
    await security();
    beat(null);
    await stop('broker');
    await see(/Alarm Last reported as on .*, but this cannot be confirmed now/, 20_000);
    await refusals(/The server has lost its connection to the house\./);
    assert((await server('/api/alarm/silence', { confirm: true })).status === 409, 'the direct request was not refused');
    await stop('server-demo');
    await see('Connection lost. You cannot silence the alarm from the app now.', 20_000);
    assert((await page.find('button', 'Silence alarm')).disabled, 'the button can still be pressed');
  });

  await check('S36 a request without the token, or without a confirmation, is refused', async () => {
    await restart();
    await normal();
    boards.commands.length = 0;
    for (const headers of [{}, { Authorization: 'Bearer wrong' }]) {
      const r = await fetch(`${url('demo')}/api/alarm/silence`, { method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: '{"confirm": true}' });
      assert(r.status === 401, `${r.status}`);
    }
    for (const body of [{}, { confirm: false }, { confirm: true, force: true }]) assert((await server('/api/alarm/silence', body)).status === 422, JSON.stringify(body));
    await sleep(500);
    assert(buzzer().length === 0, JSON.stringify(buzzer()));
  });

  await check('S37 JARVIS still follows the same commands, and can silence the alarm when it is safe', async () => {
    await restart();
    await normal();
    boards.commands.length = 0;
    const say = async (text) => (await server('/api/jarvis', { text })).body;
    for (const text of ["don't disarm the security", 'unlock the door', 'never turn on the heater']) assert((await say(text)).ok === false, text);
    assert(boards.commands.length === 0, JSON.stringify(boards.commands));
    assert((await say('turn on the fan')).ok && (await say('lock the door')).ok && (await say('silence the alarm')).ok, 'an allowed command was refused');
    await until('three commands', () => boards.commands.length === 3);
    assert(JSON.stringify(boards.commands.map(([topic]) => topic)) === JSON.stringify(['home/actuator/fan/command', 'home/door/command', BUZZER_COMMAND]), JSON.stringify(boards.commands));
  });

  // ---- other servers and screen sizes -----------------------------------------------------------------------------------

  await check('S40 after changing server, nothing from the old one is shown', async () => {
    await restart();
    addAlerts([['intrusion', 'critical', 'Alert from the first server']]);
    await normal();
    await open('/security');
    await page.click('button', 'Silence alarm');
    await see('There is an open critical alert.');
    await tab('Home');
    await see(/Alert from the first server.*24\.1 °C/);
    // The late answer from the first server must be ignored.
    page.safetyHandler = ({ url: asked }) => (asked.startsWith(url('demo')) ? { delay: 4000 } : {});
    await page.click('button', 'Settings');
    await page.type('Server address', url('empty'));
    await page.click('button', 'Save');
    const text = await see(/House not connected.*Temperature Unavailable/, 20_000);
    assert(!text.includes('Alert from the first server') && !text.includes('24.1'), text);
    await sleep(4500);
    assert(!(await words()).includes('Alert from the first server'), 'a late answer from the first server was shown');
    await tab('Security');
    const other = await see('The alarm has not reported its state.');
    assert(!other.includes('Not silenced'), other);
  });

  await check('S50 every size from a small phone to a desktop: nothing overflows, and buttons are easy to press', async () => {
    await restart();
    addAlerts([['door_failed_attempts', 'critical', '3 failed door attempts in a minute (last: fingerprint).'], ['intrusion', 'critical', 'Possible intruder: unknown person while the system is armed.']]);
    await normal();
    beat(null);
    await boards.send(FIRE, { flame: true, gas_level: 99.5 });
    await boards.send('home/node/door/status', { online: false }, true);
    await sleep((LIMIT + 1) * 1000);
    const problems = [];
    try {
      for (const width of [320, 360, 390, 768, 1280]) {
        await page.size(width, 800);
        for (const [path, ready] of [['/', /Last known danger: flame detected and high gas level/], ['/alerts', /3 open critical alerts/], ['/security', /Alarm Last reported/], ['/plants', /Plant 1/]]) {
          await open(path);
          await see(ready);
          if (path === '/security') {
            await page.click('button', 'Silence alarm');
            await see('Not silenced.');
          }
          problems.push(...(await problemsOnPage()).map((p) => `${width}px ${path}: ${p}`));
          if ([320, 1280].includes(width)) await page.shot(`size-${width}-${path.slice(1) || 'home'}`, { fullPage: true });
        }
      }
    } finally {
      await page.size(390, 844);
    }
    assert(problems.length === 0, problems.slice(0, 8).join('\n   '));
  });

  await check('S60 the real simulator: normal, fire, refused, recovered, silenced, and then disconnected', async () => {
    await restart();
    await open();
    await see('Fire and gas cannot be checked now'); // the app starts before the simulator
    startSimulator();
    await see(/Live reading.*No danger in the latest readings.*Plant 1.*Door: locked/, 20_000);
    await server('/api/actuators/buzzer', { action: 'on' }); // turning the alarm on is always allowed
    await tab('Security');
    await see(/Alarm Last reported as on/);

    boards.commands.length = 0;
    scenario('fire');
    await until('the flame', async () => (await server('/api/state')).body.fire.flame === true);
    await tab('Home');
    await see(/open critical alert.*Danger: flame detected and high gas level/);
    await tab('Security');
    await refusals(/The last flame or gas reading shows danger\..*open critical alert/);
    await directly();

    scenario('normal'); // this also turns the simulated buzzer off
    await until('the flame to end', async () => (await server('/api/state')).body.fire.flame === false && (await server('/api/state')).body.fire.gas_level < 60);
    await server('/api/actuators/buzzer', { action: 'on' });
    await see(/Alarm Last reported as on/);
    boards.commands.length = 0;
    await refusals(/There (is an|are \d+) open critical alert/); // the danger is over, but nobody has seen the alert
    assert(!(await server('/api/alarm')).body.reasons.some((r) => r.code === 'danger'), 'the danger should be over');
    await directly();

    await tab('Alerts');
    while ((await server('/api/alerts/critical')).body.total) {
      const { total } = (await server('/api/alerts/critical')).body;
      await page.click('button', 'Got it'); // the critical alerts come first
      await until('the alert to be saved', async () => (await server('/api/alerts/critical')).body.total < total);
    }
    await see('There are no open critical alerts. This does not prove that the house is safe.');
    await tab('Security');
    page.safetyRequests.length = 0;
    await page.click('button', 'Silence alarm');
    await page.click('button', 'Yes, silence the alarm');
    await see(/Alarm Last reported as off.*Command sent This does not mean that the alarm has stopped/);
    assert(posts().length === 1 && buzzer().length === 1, `${posts().length} requests, ${JSON.stringify(buzzer())}`);

    await stop('simulator');
    await tab('Home');
    const gone = await see(/Fire and gas cannot be checked now.*Sensor board offline · Last known value.*Door last known: locked/, 60_000);
    assert(!gone.includes('Live reading') && !promises(gone), gone);
    boards.commands.length = 0;
    await tab('Security');
    await page.click('button', 'Close message');
    page.safetyRequests.length = 0; // the command that was allowed above
    await refusals(/no reliable new reading.*The plant board and the door board are not confirmed as connected/);
    await directly();
  });

  beat(null);
  await climateChecks({
    ...ctx, words, server, until, see, promises, restart, online, open, tab, problemsOnPage, LIMIT,
    send: (...message) => boards.send(...message),
    /** Returns a function that says if the boards have connected again since now. */
    reconnected: () => {
      const before = boards.connected;
      return () => boards.connected > before;
    },
  });
  await reliabilityChecks({
    ...ctx, words, server, until, see, promises, restart, normal, beat, open, tab, problemsOnPage,
    send: (...message) => boards.send(...message),
    commands: () => boards.commands,
  });
  await mqttChecks({
    ...ctx, words, server, until, see, restart, normal, beat, open, tab,
    send: (...message) => boards.send(...message),
    commands: () => boards.commands,
  });
  await llmChecks({
    ...ctx, words, server, until, see, restart, normal, beat, open, tab,
    commands: () => boards.commands,
  });
  await cloudChecks({
    ...ctx, words, server, until, see, restart, normal, beat, open, tab,
    commands: () => boards.commands,
  });
  await modeChecks({
    ...ctx, words, server, until, see, restart, normal, beat, open, tab, problemsOnPage,
    commands: () => boards.commands,
  });
  await nluChecks({
    ...ctx, words, server, until, see, restart, normal, beat, open, tab, problemsOnPage,
    commands: () => boards.commands,
  });
  await historyChecks({ // Stage 2.3.6
    ...ctx, words, server, until, see, restart, normal, beat, open, tab, problemsOnPage,
    commands: () => boards.commands,
  });
  await memoryChecks({ // Stage 2.3.7
    ...ctx, words, server, until, see, restart, normal, beat, open, tab, problemsOnPage,
    commands: () => boards.commands,
  });
  beat(null);
}
