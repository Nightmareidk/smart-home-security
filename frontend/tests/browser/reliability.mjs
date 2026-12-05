// Stage 2.2.3 in the real app: invalid flame and gas readings, danger that survives a restart, toggle, and soil.
// Run by safety.mjs, which shares its pretend house. To run only these:  $env:ONLY = '^R'
//
// The server, broker and database are real. The boards are pretend ones, and then the simulator. Nothing here tests a
// real alarm or real sensors.
import { scenario, sleep, startSimulator, stop } from './harness.mjs';

const FIRE = 'home/sensor/fire';
const SOIL = 'home/plant/soil';
const FAN = 'home/actuator/fan/state';
const CLEAR = { flame: false, gas_level: 8 };

export async function reliabilityChecks(ctx) {
  const { page, check, assert, words, server, until, see, promises, restart, normal, beat, open, tab, problemsOnPage, send, commands } = ctx;

  const reasons = async () => (await server('/api/alarm')).body.reasons.map((r) => r.code);
  const say = async (text) => (await server('/api/jarvis', { text })).body;
  const seeAll = async () => {
    for (const a of (await server('/api/alerts/critical')).body.alerts) await server(`/api/alerts/${a.id}/ack`, {});
  };
  /** Every way to stop the buzzer, and that none of them sent anything. */
  const refusedEverywhere = async () => {
    commands().length = 0;
    const silence = await server('/api/alarm/silence', { confirm: true });
    const off = await server('/api/actuators/buzzer', { action: 'off' });
    const toggled = await server('/api/actuators/buzzer', { action: 'toggle' });
    const timed = await server('/api/actuators/buzzer', { action: 'on', seconds: 0.1 });
    const jarvis = await say('silence the alarm');
    assert([silence.status, off.status, toggled.status, timed.status].join() === '409,403,403,403', `${silence.status} ${off.status} ${toggled.status} ${timed.status}`);
    assert(jarvis.ok === false, jarvis.reply);
    await sleep(500);
    assert(commands().length === 0, `sent: ${JSON.stringify(commands())}`);
  };

  // ---- an invalid flame or gas reading stays invalid -----------------------------------------------------------

  for (const [name, bad, other, label] of [
    ['flame', { flame: 'yes', gas_level: 8 }, { gas_level: 8 }, /Fire cannot be checked now .*Flame sensor Last known: no flame The newest reading was not valid/],
    ['gas', { flame: false, gas_level: 900 }, { flame: false }, /Gas cannot be checked now .*Gas level \(alert at 60\) 8 \/ 100 The newest reading was not valid/],
  ]) {
    await check(`R1${name === 'flame' ? 0 : 1} an invalid ${name} reading stays invalid while only the other sensor reports, and nothing can silence the alarm`, async () => {
      await restart();
      await normal();
      await open();
      await see('No danger in the latest readings');
      beat(null);
      await send(FIRE, bad);
      beat(other); // a message every second, without the broken sensor
      await sleep(4000);
      await page.shot(`home-invalid-${name}-phone`, { fullPage: true });
      const home = await see(label);
      assert(!home.includes('No danger in the latest readings') && !promises(home), home);
      assert((await reasons()).includes('sensors'), `${await reasons()}`);
      await refusedEverywhere();
      await tab('Security');
      await page.click('button', 'Silence alarm');
      await see(new RegExp(`no reliable new reading from the ${name} sensor`));
      beat(CLEAR);
      await until('a valid reading', async () => (await reasons()).length === 0);
      await tab('Home');
      await see('No danger in the latest readings');
    });
  }

  // ---- a danger survives a restart --------------------------------------------------------------------------------

  for (const [name, danger, title] of [
    ['flame', { flame: true, gas_level: 8 }, 'Last known danger: flame detected'],
    ['gas', { flame: false, gas_level: 85 }, 'Last known danger: high gas level'],
    ['both', { flame: true, gas_level: 85 }, 'Last known danger: flame detected and high gas level'],
  ]) {
    await check(`R2${['flame', 'gas', 'both'].indexOf(name)} a ${name} danger is kept after the server restarts, until a new live reading ends it`, async () => {
      await restart();
      await normal();
      beat(null);
      await send(FIRE, danger);
      await until('the danger', async () => (await reasons()).includes('danger'));
      await seeAll(); // seeing the alert does not end the danger
      // The same database. While no server runs, the broker stores a normal reading, which it sends to the new server as a
      // stored message. (A server that is running would get it as a new live reading, which would rightly end the danger.)
      const store = async () => {
        await send(FIRE, CLEAR, true);
        await send('home/env/bathroom', { temp_c: 19.5 }, true); // only to see that the stored messages arrived
      };
      await restart({ broker: false, clean: false, whileStopped: store });
      await open();
      await sleep(3000);
      await page.shot(`home-restored-${name}-phone`, { fullPage: true });
      const text = await see(new RegExp(`${title} Treat it as a real danger.*Saved before the server restarted`));
      assert(!text.includes('Live reading') || name !== 'both', text);
      assert((await reasons())[0] === 'danger', `${await reasons()}`);
      assert((await say('is there a fire')).reply.includes('before the server restarted'), (await say('is there a fire')).reply);
      await refusedEverywhere();

      await until('the stored messages', async () => (await server('/api/state')).body.env.temp_c === 19.5);
      await sleep(500);
      assert((await words()).includes(title), 'a stored message ended the danger');
      if (name === 'both') {
        await send(FIRE, { flame: false });
        await see(/Last known danger: high gas level Treat it as a real danger.*Saved before the server restarted/);
        assert(!/danger: flame/i.test(await words()), 'the flame danger should have ended');
        assert((await reasons()).includes('danger'), 'the gas danger ended too');
      }
      beat(CLEAR);
      await see('No danger in the latest readings');
      await until('nothing in the way', async () => (await reasons()).length === 0);
    });
  }

  // ---- toggle -------------------------------------------------------------------------------------------------------

  await check('R30 toggle only uses a confirmed state, and a sent command is not shown as done', async () => {
    await restart();
    await normal();
    await send(FAN, { on: false }, true); // stored by the broker, but this server gets it live
    await open();
    await see(/Quick controls Light State unknown Fan Humidifier/);
    const toggle = () => server('/api/actuators/fan', { action: 'toggle' });
    commands().length = 0;
    const [first, second] = [await toggle(), await toggle()];
    assert(first.status === 200 && first.body.action === 'on' && second.status === 403, `${first.status} ${second.status}`);
    assert(second.body.detail.includes('has not been confirmed yet'), second.body.detail);
    const jarvis = await say('toggle the fan');
    assert(!jarvis.ok && jarvis.reply.startsWith('I cannot toggle the fan because its current state is not confirmed'), jarvis.reply);
    await see(/Fan Command to turn it on sent · Not confirmed yet/);
    await page.shot('home-fan-command-sent-phone', { fullPage: true });
    assert((await server('/api/state')).body.actuators.fan === false, 'sending is not the same as done');
    await sleep(500);
    assert(JSON.stringify(commands()) === JSON.stringify([['home/actuator/fan/command', { action: 'on' }]]), JSON.stringify(commands()));

    await send(FAN, { on: true }, true); // the board answers
    await see(/Fan Humidifier/);
    assert(!(await words()).includes('Not confirmed'), await words());
    assert((await toggle()).body.action === 'off', 'a confirmed state can be toggled');

    await restart({ broker: false, clean: false }); // now the fan's state comes from the broker's store
    await open();
    await see(/Fan Last known: on · Not confirmed/);
    await page.shot('home-switch-not-confirmed-phone', { fullPage: true });
    const stored = await toggle();
    assert(stored.status === 403 && stored.body.detail.includes('stored by the broker'), JSON.stringify(stored.body));
    assert((await server('/api/actuators/fan', { action: 'off' })).status === 200, 'off must still work');
  });

  // ---- soil ---------------------------------------------------------------------------------------------------------

  await check('R40 an invalid plant stays invalid while another plant reports, and nothing new is saved for it', async () => {
    await restart();
    await normal();
    beat(CLEAR, false); // no soil from here on
    await send(SOIL, { plants: [{ id: 1, moisture_pct: 48 }, { id: 2, moisture_pct: 60 }] });
    const before = (await server('/api/readings/soil_1')).body;
    await send(SOIL, { plants: [{ id: 1, moisture_pct: 900 }, { id: 2, moisture_pct: 61 }] });
    await send(SOIL, { plants: [{ id: 1 }, { id: 2, moisture_pct: 62 }] });
    await open('/plants');
    await sleep(2000);
    await page.shot('plants-invalid-phone', { fullPage: true });
    await see(/Plant 1 48 % The newest reading was not valid · Last known value.*Plant 2 62 %/);
    await tab('Home');
    await see(/Plant 1 48 % The newest reading was not valid/);
    const reply = (await say('how are the plants')).reply;
    assert(reply.startsWith('The newest soil moisture reading for plant 1 was not valid.'), reply);
    assert(JSON.stringify((await server('/api/readings/soil_1')).body) === JSON.stringify(before), 'an old value was saved again');
    await send(SOIL, { plants: [{ id: 1, moisture_pct: 0 }] }); // a real zero
    await see(/Plant 1 0 % · dry/);
  });

  // ---- screen sizes, and the real simulator ------------------------------------------------------------------------

  await check('R50 the new labels fit at 320, 360, 390, 768 and 1280 px', async () => {
    await restart();
    await normal();
    beat(null);
    await send(FIRE, { flame: true, gas_level: 99.5 });
    await until('the danger', async () => (await reasons()).includes('danger'));
    await restart({ broker: false, clean: false });
    await open();
    await see(/Last known danger: flame detected and high gas level/); // both, saved together
    // Soil is only kept until a restart, so it is sent afterwards.
    await send(SOIL, { plants: [{ id: 1, moisture_pct: 41 }] });
    await send(SOIL, { plants: [{ id: 1, moisture_pct: 'wet' }] });
    const problems = [];
    try {
      for (const width of [320, 360, 390, 768, 1280]) {
        await page.size(width, 800);
        for (const [path, ready] of [['/', /Saved before the server restarted/], ['/plants', /Plant 1 41 % The newest reading was not valid/], ['/security', /Alarm/]]) {
          await open(path);
          await see(ready);
          problems.push(...(await problemsOnPage()).map((p) => `${width}px ${path}: ${p}`));
          if ([320, 1280].includes(width) && path === '/') await page.shot(`size-${width}-restored`, { fullPage: true });
        }
      }
    } finally {
      await page.size(390, 844);
    }
    assert(problems.length === 0, problems.slice(0, 8).join('\n   '));
  });

  await check('R60 the real simulator: a fire, the server restarts, and the danger is kept until new readings arrive', async () => {
    await restart();
    await stop('boards'); // the simulator has its own
    startSimulator();
    await until('the simulator', async () => (await server('/api/state')).body.fire.gas_level !== undefined, 30_000);
    scenario('fire');
    await until('the fire', async () => (await server('/api/state')).body.fire.flame === true, 30_000);
    await stop('simulator');
    await restart({ broker: false, clean: false });
    await open();
    await see(/Last known danger: flame detected and high gas level Treat it as a real danger.*Saved before the server restarted/, 30_000);
    assert((await reasons())[0] === 'danger', `${await reasons()}`);
    startSimulator(); // it starts with no fire
    await see('No danger in the latest readings', 60_000);
    assert(!(await reasons()).includes('danger'), `${await reasons()}`);
    await stop('simulator');
  });
}
