// Stage 2.2.4 in the real app: MQTT logins, topic rules and TLS. Run by safety.mjs, which shares its pretend house.
// To run only these:  $env:ONLY = '^M'
//
// The broker is Mosquitto with the project's own rules (mosquitto/acl), made by backend/tools/secure_broker.py with
// passwords for this run only. Nothing here tests real boards.
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { buildAndroid, LOGINS, probe, sleep, workFolder } from './harness.mjs';

const FIRE = 'home/sensor/fire';
const CLEAR = { flame: false, gas_level: 8 };

export async function mqttChecks(ctx) {
  const { page, check, assert, words, server, until, see, restart, normal, beat, open, tab, send, commands } = ctx;

  const reasons = async () => (await server('/api/alarm')).body.reasons.map((r) => r.code);
  const say = async (text) => (await server('/api/jarvis', { text })).body.reply;

  await check('M10 nobody without the right login can connect, and there is no login without a password', async () => {
    await restart();
    for (const [what, login] of [
      ['no login', {}],
      ['a wrong password', { username: 'home-server', password: 'wrong' }],
      ['an unknown user', { username: 'nobody', password: 'x' }],
      ['an empty login', { username: '', password: '' }],
      ['a real user with no password', { username: 'plant-board', password: '' }],
    ]) {
      const r = probe(login);
      assert(r.connect !== 'Success', `${what} was accepted`);
    }
    assert(probe({ username: 'camera-ai' }).connect === 'Success', 'the camera AI could not log in');
  });

  await check('M11 an approved program cannot use another board\'s topics, send commands, fake a board or listen in', async () => {
    await restart();
    await normal();
    await open();
    await see(/Live reading.*Door: locked/);
    commands().length = 0;
    // The camera AI may only send camera events. It tries everything else, including a Last Will for the plant board.
    const r = probe({
      username: 'camera-ai',
      subscribe: ['#', 'home/#', '$SYS/#', 'home/+/+/command'],
      publish: [
        { topic: 'home/actuator/buzzer/command', payload: { action: 'off' } },
        { topic: 'home/door/command', payload: { action: 'unlock', seconds: 30 } },
        { topic: FIRE, payload: { flame: true, gas_level: 99 } },
        { topic: 'home/actuator/buzzer/state', payload: { on: false }, retain: true },
        { topic: 'home/node/plant/status', payload: { online: false }, retain: true },
        { topic: 'home/door/state', payload: { locked: false }, retain: true },
        { topic: 'home/camera/event', payload: { type: 'movement', confidence: 0.2 } },
      ],
      will: ['home/node/door/status', { online: false }],
      listen: 3,
      drop: true,
    });
    const refused = Object.entries(r.published).filter(([, answer]) => answer === 'Not authorized').map(([topic]) => topic);
    assert(refused.length === 6 && r.published['home/camera/event'] === 'Success', JSON.stringify(r.published));
    assert(r.received.length === 0, `it could listen to: ${r.received.map(([t]) => t)}`);
    await sleep(1500);
    assert(commands().length === 0, `a board received: ${JSON.stringify(commands())}`);
    const home = await words();
    assert(/No danger in the latest readings.*Door: locked/.test(home) && !/Sensor board offline|Door last known|Danger:/.test(home), home);
    await tab('Security');
    await see(/Alarm Last reported as on/);
  });

  await check('M12 a danger saved before a restart cannot be ended by anyone but the board that has the sensor', async () => {
    await restart();
    await normal();
    beat(null);
    await send(FIRE, { flame: true, gas_level: 8 });
    await until('the danger', async () => (await reasons()).includes('danger'));
    await restart({ broker: false, clean: false });
    await open();
    await see(/Last known danger: flame detected.*Saved before the server restarted/);
    for (const username of ['camera-ai', 'door-board', 'jarvis-voice', 'sim-control']) {
      const r = probe({ username, publish: [{ topic: FIRE, payload: CLEAR }, { topic: FIRE, payload: CLEAR, retain: true }] });
      assert(r.published[FIRE] === 'Not authorized', `${username}: ${JSON.stringify(r.published)}`);
    }
    await sleep(1000);
    assert((await words()).includes('Last known danger: flame detected'), 'someone without permission ended the danger');
    assert((await reasons())[0] === 'danger', `${await reasons()}`);
    await page.shot('home-danger-kept-after-refused-messages-phone', { fullPage: true });
    beat(CLEAR); // the pretend plant board, which may send fire readings
    await see('No danger in the latest readings');
  });

  await check('M13 with a wrong MQTT password the server is never shown as connected, and says why', async () => {
    await restart();
    await normal();
    beat(null);
    await send(FIRE, { flame: true, gas_level: 8 });
    await until('the danger', async () => (await reasons()).includes('danger'));
    await restart({ broker: false, clean: false, settings: { HOME_MQTT_PASSWORD: 'not the right one' }, waitForMqtt: false });
    await open();
    const text = await see(/House not connected.*The message broker refused the server's login, so the server cannot reach the house\./, 30_000);
    assert(text.includes('Last known danger: flame detected') && !text.includes('Live reading'), text);
    await page.shot('home-login-refused-phone', { fullPage: true });
    assert((await say('is the server connected to the broker')).includes('the MQTT broker refused its login'), await say('is the server connected to the broker'));
    assert((await reasons()).includes('mqtt'), `${await reasons()}`);
    const sent = await server('/api/actuators/fan', { action: 'on' });
    assert(sent.status === 503, `a command was accepted while logged out: ${sent.status}`);
    const log = readFileSync(path.join(workFolder, 'server-demo.log'), 'utf8');
    assert(log.includes('Check HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD') && !log.includes('not the right one'), 'the log should say why, without the password');
    await restart({ broker: false, clean: false });
    await open();
    await see(/Home Connected/);
  });

  await check('M14 no MQTT password or private key is in the app, its live messages, the API answers or the logs', async () => {
    await restart();
    await normal();
    page.frames.length = 0;
    const seen = [];
    for (const where of ['/', '/security', '/plants', '/alerts', '/analytics', '/settings', '/jarvis']) {
      await open(where);
      await sleep(1500);
      seen.push(await page.text());
    }
    seen.push(...page.frames.map((f) => f.data));
    for (const p of ['/api/health', '/api/state', '/api/alarm', '/api/alerts/critical', '/api/analytics?range=1h']) seen.push(JSON.stringify((await server(p)).body));
    for (const question of ['is the server connected to the broker', 'is everything okay', 'what is the mqtt password']) seen.push(await say(question));
    seen.push((await buildAndroid()).code);
    for (const name of ['server-demo.log', 'boards.log', 'simulator.log']) {
      try {
        seen.push(readFileSync(path.join(workFolder, name), 'utf8'));
      } catch {
        // not every log exists in every run
      }
    }
    const all = seen.join('\n');
    const leaked = Object.entries(LOGINS).filter(([, password]) => all.includes(password)).map(([user]) => user);
    assert(leaked.length === 0, `passwords found for: ${leaked}`);
    assert(!/PRIVATE KEY|HOME_MQTT_PASSWORD=|mqtt_password/.test(all), 'a key or a password setting was found');
    console.log(`      searched ${(all.length / 1e6).toFixed(1)} MB of app text, live messages, API answers, the Android code and logs`);
  });
}
