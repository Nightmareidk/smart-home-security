// Each climate sensor on its own, what is saved from it, and the mold timer, in the real app. Run by safety.mjs, which
// shares its pretend house. To run only these:  $env:ONLY = '^C'
//
// The readings are made up, and the times are much shorter than the real ones. Nothing here tests a real sensor, or
// if mold really grows.
import { database, scenario, sleep, startBroker, startSimulator, stop } from './harness.mjs';

const ENV = 'home/env/bathroom';
const HOLD = 8; // seconds of damp, warm air for a warning
const MOLD = { HOME_MOLD_HOLD_SECONDS: String(HOLD) };
const DAMP = { temp_c: 25, humidity: 80 };

export async function climateChecks(ctx) {
  const { page, check, assert, words, server, until, see, promises, restart, online, send, reconnected, open, tab, problemsOnPage, LIMIT } = ctx;
  const { openAnalytics, waitForAnswer, compareChart, compareStats } = ctx;

  const say = async (text) => (await server('/api/jarvis', { text })).body.reply;
  const environment = async () => JSON.parse(page.frames.at(-1).data).live?.environment;
  const moldAlerts = async () => (await server('/api/alerts?limit=200')).body.filter((a) => a.type === 'mold_risk').map((a) => a.severity).reverse();
  const pause = (seconds) => sleep(seconds * 1000);

  // Sends a climate message every second, and the other sensors too, so there are always unrelated messages.
  let timer = null;
  const climate = (body) => {
    clearInterval(timer);
    timer = null;
    if (!body) return;
    const all = () => {
      if (Object.keys(body).length) send(ENV, body);
      send('home/sensor/fire', { flame: false, gas_level: 8 });
      send('home/plant/soil', { plants: [{ id: 1, moisture_pct: 48 }] });
    };
    all();
    timer = setInterval(all, 1000);
  };
  const begin = async (settings) => {
    climate(null);
    await restart({ settings });
    await online();
  };
  /** Waits for a mold alert, and returns how many seconds it took. */
  const untilWarning = async (count = 1) => {
    const began = Date.now();
    await until('a mold warning', async () => (await moldAlerts()).filter((s) => s === 'warning').length === count, 25_000);
    return (Date.now() - began) / 1000;
  };

  // ---- each reading on its own -------------------------------------------------------------------------------

  await check('C10 the temperature can be live while the humidity is outdated, in the app and in JARVIS', async () => {
    await begin();
    await open();
    await send(ENV, { temp_c: 24, humidity: 52, iaq: 80 });
    await see(/24\.0 °C Humidity 52 %/);
    climate({ temp_c: 25.3 });
    await pause(LIMIT + 2);
    await page.shot('home-humidity-outdated-phone', { fullPage: true });
    const home = await see(/Temperature 25\.3 °C Live reading · Updated (just now|\d seconds? ago) Humidity 52 % Outdated reading · Last known value from \d+ seconds ago/);
    assert(/Air quality 80 \/ 100 \(higher is better\) Outdated reading/.test(home), home);
    assert(home.includes('Mold risk cannot be checked now') && !promises(home), home);
    assert(/^The temperature is 25\.3°C\. It was last updated (just now|\d seconds? ago)\.$/.test(await say('What is the temperature?')), await say('What is the temperature?'));
    assert(/^The last recorded humidity was 52%, but this reading is outdated\./.test(await say('What is the humidity?')), await say('What is the humidity?'));
    const room = await say('How is the room environment?');
    assert(/^The temperature is 25\.3°C\..*The last recorded humidity was 52%, but this reading is outdated\..* I cannot fully assess the room environment without a current humidity reading\.$/.test(room), room);
    await tab('Jarvis');
    await page.type('Message to Jarvis', 'How is the room environment?');
    await page.click('button', 'Send');
    await see(/The temperature is 25\.3°C\..*I cannot fully assess the room environment/);
    await page.shot('jarvis-humidity-outdated-phone');
  });

  await check('C11 the humidity can be live while the temperature is outdated or was never sent', async () => {
    await begin();
    await open();
    climate({ humidity: 65 });
    const first = await see(/Temperature Unavailable Sensor unavailable · No reading received Humidity 65 % Live reading/);
    assert(!/\b0\.0\b|\b0 °C/.test(first) && first.includes('Mold risk cannot be checked now'), first);
    assert((await say('what is the temperature')) === 'I have not received a temperature reading yet.', await say('what is the temperature'));
    await page.shot('home-temperature-missing-phone', { fullPage: true });
    await send(ENV, { temp_c: 0 }); // a real zero
    await see(/Temperature 0\.0 °C .*Humidity 65 %/);
    await see(/Temperature 0\.0 °C Outdated reading · Last known value .*Humidity 65 % Live reading/, 12_000);
  });

  await check('C12 readings that arrive separately share one label while they are all live', async () => {
    await begin();
    await open();
    const parts = [{ temp_c: 24.1 }, { humidity: 52 }, { iaq: 80 }];
    let i = 0;
    const each = setInterval(() => send(ENV, parts[i++ % 3]), 700);
    try {
      await see(/24\.1 °C.*Humidity 52 %.*Air quality 80/);
      for (let n = 0; n < 10; n++) {
        const card = /Bathroom climate .*?Soil moisture/.exec(await words())[0];
        assert((card.match(/Live reading/g) ?? []).length === 1 && !/Outdated|Mold risk/.test(card), card);
        await sleep(500);
      }
      await page.shot('home-all-live-phone', { fullPage: true });
    } finally {
      clearInterval(each);
    }
  });

  await check('C13 an invalid reading does not hide the others, and stays invalid until a valid one arrives', async () => {
    await begin();
    await open();
    await send(ENV, { temp_c: 24, humidity: 52, iaq: 80 });
    await send(ENV, { temp_c: 26.4, humidity: 'wet', iaq: 81 });
    await pause(2);
    await page.shot('home-humidity-invalid-phone', { fullPage: true });
    const label = /Temperature 26\.\d °C Live reading .*Humidity 52 % The newest reading was not valid · Last known value from .*Air quality 8\d \/ 100/;
    await see(label);
    await send(ENV, { temp_c: 26.5, iaq: 82 }); // the humidity is left out, so it is still not known
    await see(/26\.5 °C/);
    assert(label.test(await words()), await words());
    await send(ENV, { humidity: 53 });
    const after = await see(/Humidity 53 %/);
    assert(!after.includes('not valid'), after);
  });

  await check('C14 a stored reading, a restart and a lost broker never make one reading look live because of another', async () => {
    await begin();
    await send(ENV, { temp_c: 19, humidity: 33 }, true);
    await restart({ broker: false }); // now the server only has what the broker stored
    await open();
    await see(/19\.0 °C Humidity 33 % Last known value · Time unknown/);
    climate({ temp_c: 21 });
    const mixed = await see(/21\.0 °C Live reading .*Humidity 33 % Last known value · Time unknown/);
    assert(mixed.includes('Mold risk cannot be checked now'), mixed);
    climate(null);
    await stop('broker');
    const lost = await see(/21\.0 °C Connection lost · Last known value from .*Humidity 33 % Connection lost · Last known value /, 20_000);
    assert(!lost.includes('Live reading'), lost);
    await pause(LIMIT + 1);
    const connected = reconnected();
    await startBroker();
    await until('the boards', connected, 40_000);
    climate({ humidity: 40 });
    await see(/21\.0 °C Outdated reading .*Humidity 40 % Live reading/, 40_000);
  });

  // ---- history ------------------------------------------------------------------------------------------------------

  await check('C20 the temperature keeps its history while the humidity has a gap, and nothing is made up', async () => {
    climate(null);
    const name = `climate-${Date.now()}`; // a new database, so every saved reading is from this check
    // Every reading must be saved, so one that is lost would be noticed. The normal interval is tested in test_climate.py.
    await restart({ settings: { HOME_DB_PATH: database(name), HOME_READING_STORE_INTERVAL: '0' } });
    const sent = { temp_c: [], humidity: [] };
    const minute = () => Math.floor(Date.now() / 60_000);
    let n = 0;
    const run = async (more, withHumidity) => {
      while (more()) {
        const body = { temp_c: 20 + (n % 30) / 10, ...(withHumidity ? { humidity: 40 + (n % 20) } : {}) };
        n += 1;
        await send(ENV, body);
        for (const [key, value] of Object.entries(body)) sent[key].push(value);
        await sleep(1050);
      }
    };
    await sleep(Math.max(0, 60_000 - (Date.now() % 60_000) - 8000)); // start near the end of a minute
    const first = minute();
    await run(() => minute() === first, true);
    await run(() => minute() < first + 2, false); // one whole minute
    const end = Date.now() + 6000;
    await run(() => Date.now() < end, true);

    const { body } = await server('/api/analytics?range=1h');
    const [temperature, humidity] = body.series;
    const minutes = (s) => s.points.map((p) => p.ts / 60 - first);
    assert(minutes(temperature).join() === '0,1,2', `temperature: ${minutes(temperature)}`);
    assert(minutes(humidity).join() === '0,2', `humidity: ${minutes(humidity)}, so the gap is not a gap`);
    for (const { metric, stats } of [temperature, humidity]) {
      const values = sent[metric];
      const average = values.reduce((sum, v) => sum + v, 0) / values.length;
      assert(stats.count === values.length && stats.min === Math.min(...values) && stats.max === Math.max(...values), `${metric}: ${JSON.stringify(stats)} from ${values}`);
      assert(Math.abs(stats.avg - average) < 1e-6, `${metric}: the average is ${stats.avg}, not ${average}`);
    }
    console.log(`      saved ${sent.temp_c.length} temperatures and ${sent.humidity.length} humidities, with no humidity for a whole minute`);

    await openAnalytics('demo', { mode: 'Detailed' });
    page.lastBody = null;
    await page.click('radio', '1 hour');
    const shown = await waitForAnswer('1h');
    compareStats(await page.text(), shown);
    await compareChart(shown, 'temp_c');
    const chart = await compareChart(shown, 'humidity');
    assert(chart.runs + chart.dots >= 2, 'the humidity chart should be in separate pieces');
    await page.shot('analytics-humidity-gap-phone', { fullPage: true });
  });

  // ---- mold ----------------------------------------------------------------------------------------------------------

  await check('C30 new damp, warm readings for long enough raise one warning, and only new ones end it', async () => {
    await begin(MOLD);
    await open();
    climate(DAMP);
    await see(/25\.0 °C Humidity 80 % Live reading/);
    assert(/^Conditions are building, but there is no mold alert yet\./.test(await say('is there a mold risk')), await say('is there a mold risk'));
    const took = await untilWarning();
    assert(took > HOLD - 3 && took < HOLD + 4, `the warning took ${took} s, but ${HOLD} s is needed`);
    await see(/Mold risk The air has been damp and warm for a while\./);
    assert((await say('is there a mold risk')).startsWith('Yes, there is a mold risk.'), await say('is there a mold risk'));
    await page.shot('home-mold-risk-phone', { fullPage: true });
    await pause(HOLD + 2);
    assert((await moldAlerts()).join() === 'warning', `alerts: ${await moldAlerts()}`);

    climate({ temp_c: 25 }); // the humidity stops
    const unknown = await see(/Last known mold risk There was a mold warning, but there is no current humidity reading\. The app cannot tell if the risk has ended\./, 15_000);
    assert(!/Mold risk The air has been/.test(unknown), unknown);
    const reply = await say('is there a mold risk');
    assert(/^I cannot confirm the mold risk right now\..*There is 1 open mold warning\. I cannot tell if the risk has ended\.$/.test(reply), reply);
    await page.shot('home-mold-unknown-phone', { fullPage: true });
    await pause(HOLD + 2);
    assert((await moldAlerts()).join() === 'warning', `losing the humidity must not change the alerts: ${await moldAlerts()}`);

    climate(DAMP);
    await see(/Mold risk The air is damp and warm, and an earlier mold warning has not ended\. Some readings were missing, so the time is being measured again\./);
    await page.shot('home-mold-after-gap-phone', { fullPage: true });
    climate({ temp_c: 24, humidity: 50 });
    await until('the end', async () => (await moldAlerts()).join() === 'warning,info');
    await until('the card to close', async () => !/mold warning|Mold risk The air/.test(await words()));
    assert((await server('/api/alerts?open=true')).body.filter((a) => a.type === 'mold_risk').length === 2, 'the alerts must stay open until someone sees them');
  });

  await check('C31 one old damp reading never raises a warning, whatever else arrives', async () => {
    await begin(MOLD);
    await open();
    await send(ENV, DAMP);
    climate({}); // only the other sensors
    await see(/25\.0 °C Humidity 80 %/);
    await pause(HOLD + 4);
    await page.shot('home-mold-old-reading-phone', { fullPage: true });
    assert((await moldAlerts()).length === 0, `an old reading raised: ${await moldAlerts()}`);
    climate({ temp_c: 25 }); // and with only a new temperature
    await pause(HOLD + 4);
    assert((await moldAlerts()).length === 0, `a new temperature with an old humidity raised: ${await moldAlerts()}`);
    await see(/Humidity 80 % Outdated reading.*Mold risk cannot be checked now/);
  });

  for (const [name, gap] of [
    ['C32 a gap in the humidity', () => climate({ temp_c: 25 })],
    ['C33 a gap in both readings, with no messages at all', () => climate(null)],
    ['C34 one invalid humidity', null],
  ]) {
    await check(`${name} starts the time again`, async () => {
      await begin(MOLD);
      climate(DAMP);
      await pause(HOLD - 3);
      assert((await moldAlerts()).length === 0, 'the warning was too early');
      if (gap) {
        gap();
        await pause(LIMIT + 2);
      } else {
        climate(null);
        await send(ENV, { temp_c: 25, humidity: 'broken' });
      }
      assert((await moldAlerts()).length === 0, `there was a warning in the gap: ${await moldAlerts()}`);
      climate(DAMP);
      const took = await untilWarning();
      assert(took >= HOLD - 0.5, `the warning came ${took} s after the gap, but ${HOLD} s is needed`);
      console.log(`      warning ${took.toFixed(1)} s after the gap (${HOLD} s is needed)`);
    });
  }

  await check('C35 losing the broker starts the time again', async () => {
    await begin(MOLD);
    await open();
    climate(DAMP);
    await see(/25\.0 °C Humidity 80 % Live reading/);
    await pause(HOLD - 4);
    climate(null);
    await stop('broker');
    await see('House not connected', 20_000);
    assert((await environment())?.mold.status === 'unknown', 'the mold risk is known without a broker');
    await pause(HOLD);
    assert((await moldAlerts()).length === 0, `alerts: ${await moldAlerts()}`);
    const connected = reconnected();
    await startBroker();
    await until('the boards', connected, 40_000);
    await see(/Home Connected/, 40_000);
    climate(DAMP);
    const took = await untilWarning();
    assert(took >= HOLD - 0.5, `the warning came after ${took} s`);
  });

  await check('C40 the real simulator: damp air, a warning, no readings, and dry air again', async () => {
    await begin(MOLD);
    await stop('boards'); // the simulator uses its own
    await open();
    startSimulator();
    await see(/Humidity 5\d % Live reading/, 20_000);
    assert((await say('is there a mold risk')).startsWith('No mold risk right now.'), await say('is there a mold risk'));
    scenario('mold');
    await see(/Mold risk The air has been damp and warm for a while\./, 60_000);
    assert((await moldAlerts()).join() === 'warning', `alerts: ${await moldAlerts()}`);
    await stop('simulator');
    const gone = await see(/Last known mold risk There was a mold warning, but there are no current temperature and humidity readings\./, 60_000);
    assert(!gone.includes('Live reading') && !promises(gone), gone);
    assert((await moldAlerts()).join() === 'warning', `alerts: ${await moldAlerts()}`);
    startSimulator(); // it starts with dry air
    await until('the end of the risk', async () => (await moldAlerts()).join() === 'warning,info', 30_000);
    await see(/Humidity 5\d % Live reading/);
    await stop('simulator');
  });

  // ---- screen sizes --------------------------------------------------------------------------------------------------

  await check('C50 the longest labels fit at 320, 360, 390, 768 and 1280 px', async () => {
    await begin(MOLD);
    climate({ temp_c: 25, humidity: 100, iaq: 100 });
    await untilWarning();
    climate(null);
    await send(ENV, { temp_c: 25, humidity: 'broken' });
    climate({ temp_c: 25 });
    await pause(LIMIT + 1);
    const problems = [];
    try {
      for (const width of [320, 360, 390, 768, 1280]) {
        await page.size(width, 800);
        await open();
        await see(/Last known mold risk.*Live reading.*Humidity 100 % The newest reading was not valid.*Air quality 100 \/ 100 \(higher is better\) Outdated reading/);
        problems.push(...(await problemsOnPage()).map((p) => `${width}px: ${p}`));
        if ([320, 1280].includes(width)) await page.shot(`size-${width}-climate`, { fullPage: true });
      }
    } finally {
      await page.size(390, 844);
    }
    assert(problems.length === 0, problems.slice(0, 8).join('\n   '));
  });

  climate(null);
}
