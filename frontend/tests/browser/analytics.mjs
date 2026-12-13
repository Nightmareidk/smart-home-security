// Tests the real app in a headless browser, one check at a time. Run with:  npm run test:browser
// To run only some checks, set ONLY to a pattern, for example:  $env:ONLY = '^4'
import { overviewChecks } from './overview.mjs';
import { safetyChecks } from './safety.mjs';
import { buildAndroid, Page, sleep, startEverything, startServer, stop, stopEverything, TOKEN, url } from './harness.mjs';

const only = process.env.ONLY ? new RegExp(process.env.ONLY) : null;
const repeat = Number(process.env.REPEAT ?? 1);
const results = [];
let page;

async function check(name, fn) {
  if (only && !only.test(name)) return;
  const began = Date.now();
  try {
    for (let i = 0; i < repeat; i++) {
      page.safetyHandler = null; // each repeat starts with the real server
      await fn();
    }
    results.push(true);
    console.log(`PASS  ${name} (${((Date.now() - began) / 1000).toFixed(1)}s)`);
  } catch (e) {
    results.push(false);
    console.log(`FAIL  ${name}\n   ${e.message.slice(0, 1200)}`);
    await page.shot(`FAILED-${name.split(' ')[0]}`).catch(() => {});
  }
  page.handler = null;
  page.safetyHandler = null;
}

function assert(ok, message) {
  if (!ok) throw new Error(message);
}

// ---- helpers --------------------------------------------------------------------------------

const LABEL = { '1h': '1 hour', '24h': '24 hours', '7d': '7 days' };
const BUCKET = { '1h': 60, '24h': 900, '7d': 7200 };
const LENGTH = { '1h': 3600, '24h': 86_400, '7d': 604_800 };
const INFO = {
  temp_c: { title: 'Temperature', unit: '°C', axis: '°C' },
  humidity: { title: 'Humidity', unit: '%', axis: '%' },
  iaq: { title: 'Air quality', unit: '/ 100', axis: 'Score out of 100', hint: ' A score from 0 (bad) to 100 (good). Higher is better.' },
};
const info = (metric) => INFO[metric] ?? { title: `Soil moisture: plant ${metric.slice(5)}`, unit: '%', axis: '%' };
/** Joins the pieces with spaces. */
const flat = (text) => text.replaceAll(' | ', ' ');

/** Times are worked out here with Intl, not with the app's own code. */
function format(ts, options, timeZone) {
  return new Intl.DateTimeFormat('en-GB', { ...options, timeZone, hour12: false }).format(new Date(ts * 1000));
}
const when = (ts, zone) => format(ts, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }, zone);

const point = (ts, avg, min = avg, max = avg) => ({ ts, min, max, avg, count: 1 });

/** A made-up answer. The points of each metric are given as { metric: points }. */
function answer(range, metrics, end = Math.floor(Date.now() / 1000)) {
  const series = Object.entries({ temp_c: [], humidity: [], iaq: [], ...metrics }).map(([metric, points]) => ({
    metric,
    points,
    stats: points.length
      ? {
          min: Math.min(...points.map((p) => p.min)),
          max: Math.max(...points.map((p) => p.max)),
          avg: points.reduce((sum, p) => sum + p.avg, 0) / points.length,
          count: points.length,
          first_ts: points[0].ts,
          last_ts: points.at(-1).ts,
        }
      : null,
  }));
  return { status: 200, body: { range, start: end - LENGTH[range], end, bucket_seconds: BUCKET[range], series } };
}

/** A made-up answer whose temperature shows which request it belongs to, in the numbers and in the chart. */
function marked(range, temperature) {
  const end = Math.floor(Date.now() / 1000);
  const last = Math.floor(end / BUCKET[range]) * BUCKET[range];
  return answer(range, { temp_c: [point(last - BUCKET[range], temperature), point(last, temperature)] }, end);
}

/** Every statistic the server sent must be on the screen, in order, with its unit, count and time. */
function compareStats(text, body, zone) {
  const t = flat(text);
  const period = `${when(body.start, zone)} to ${when(body.end, zone)}`;
  assert(t.includes(period), `the period "${period}" is missing from: ${t.slice(0, 300)}`);
  let from = 0;
  for (const { metric, stats } of body.series) {
    const { title, unit, hint = '' } = info(metric);
    const v = (n) => `${n.toFixed(1)} ${unit}`;
    const wanted = stats
      ? `${title}${hint} Min ${v(stats.min)} Average ${v(stats.avg)} Max ${v(stats.max)} ${stats.count.toLocaleString('en-US')} reading${stats.count === 1 ? '' : 's'} · Last: ${when(stats.last_ts, zone)}`
      : `${title}${hint} No readings in this period.`;
    const at = t.indexOf(wanted, from);
    assert(at >= 0, `missing or out of order: "${wanted}"\n   in: ${t.slice(from, from + 500)}`);
    from = at + wanted.length;
  }
}

/** Reads a chart from the page: its paths, grid lines, labels and sizes. */
function readChart(title) {
  return page.eval(`(() => {
    const chart = [...document.querySelectorAll('[role="img"]')].find((e) => e.getAttribute('aria-label')?.startsWith(${JSON.stringify(`${title} chart,`)}) && e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'));
    if (!chart) return null;
    const svg = chart.querySelector('svg'), box = svg.getBoundingClientRect(), n = (e, a) => Number(e.getAttribute(a));
    const path = (e) => e.getAttribute('d').match(/-?[\\d.]+/g).map(Number).reduce((out, v, i) => (i % 2 ? out.at(-1).push(v) : out.push([v]), out), []);
    const paths = [...svg.querySelectorAll('path')];
    const grid = [...svg.querySelectorAll('line')].map((e) => ({ x1: n(e, 'x1'), x2: n(e, 'x2'), y1: n(e, 'y1'), y2: n(e, 'y2') }));
    const texts = [...chart.querySelectorAll('*')].filter((e) => !svg.contains(e) && e.childElementCount === 0 && e.textContent.trim()).map((e) => {
      const range = document.createRange(); range.selectNodeContents(e);
      const b = range.getBoundingClientRect();
      return { text: e.textContent, left: b.left - box.left, right: b.right - box.left, x: (b.left + b.right) / 2 - box.left, y: (b.top + b.bottom) / 2 - box.top, top: b.top - box.top, bottom: b.bottom - box.top, screenLeft: b.left, screenRight: b.right };
    });
    return {
      label: chart.getAttribute('aria-label'), width: box.width, height: box.height, attributes: [n(svg, 'width'), n(svg, 'height')],
      lines: paths.filter((e) => e.getAttribute('fill') === 'none').map(path),
      bands: paths.filter((e) => e.getAttribute('fill') !== 'none').map(path),
      moves: paths.map((e) => e.getAttribute('d').match(/M/g).length),
      dots: [...svg.querySelectorAll('circle')].map((e) => [n(e, 'cx'), n(e, 'cy')]),
      across: grid.filter((g) => g.y1 === g.y2).map((g) => g.y1), down: grid.filter((g) => g.x1 === g.x2).map((g) => g.x1), texts,
      opacity: paths.filter((e) => e.getAttribute('fill') !== 'none').map((e) => e.getAttribute('fill-opacity')),
    };
  })()`);
}

const near = (a, b, within, what) => assert(Math.abs(a - b) <= within, `${what}: expected ${b}, but it is ${a}`);

/**
 * Checks everything a chart draws against the server's answer, without using the app's own calculations.
 * The value axis is worked out from the labels and grid lines on the page, so wrong labels would fail too.
 */
async function compareChart(body, metric, zone) {
  const { title, axis } = info(metric);
  const { points } = body.series.find((s) => s.metric === metric);
  const c = await readChart(title);
  if (points.length === 0) {
    assert(c === null, `${title}: there is a chart with no data`);
    return null;
  }
  assert(c, `${title}: there is no chart`);
  assert(c.texts.some((t) => t.text === axis), `${title}: the unit "${axis}" is missing`);
  for (const key of ['Average', 'Min to max']) assert(c.texts.some((t) => t.text === key), `${title}: "${key}" is missing`);

  // The value axis: each label must be beside its grid line, and they must be evenly spaced.
  const values = c.texts.filter((t) => /^-?\d+(\.\d)?$/.test(t.text) && t.right <= 0).sort((a, b) => b.y - a.y);
  const across = [...c.across].sort((a, b) => b - a);
  assert(values.length === across.length && values.length >= 3, `${title}: ${values.length} value labels for ${across.length} lines`);
  values.forEach((t, i) => near(t.y, across[i], 1.5, `${title}: position of value label ${t.text}`));
  const [low, high] = [Number(values[0].text), Number(values.at(-1).text)];
  const [bottom, top] = [across[0], across.at(-1)];
  const valueAt = (y) => low + ((bottom - y) / (bottom - top)) * (high - low);
  values.forEach((t, i) => near(valueAt(across[i]), Number(t.text), 0.02, `${title}: value label ${t.text}`));
  if (metric === 'temp_c') {
    const [min, max] = [Math.min(...points.map((p) => p.min)), Math.max(...points.map((p) => p.max))];
    assert(low < min && high > max, `${title}: the scale ${low} to ${high} has no space around ${min} to ${max}`);
  } else {
    assert(values.map((t) => t.text).join() === '0,25,50,75,100', `${title}: scale is ${values.map((t) => t.text)}`);
  }

  // The time axis: every label must say the local time of its line.
  const edge = c.height - bottom; // the empty space inside the plot, which is the same on every side
  const timeAt = (x) => body.start + ((x - edge) / (c.width - 2 * edge)) * (body.end - body.start);
  const xOf = (ts) => edge + ((ts - body.start) / (body.end - body.start)) * (c.width - 2 * edge);
  const times = c.texts.filter((t) => t.top > bottom).sort((a, b) => a.x - b.x);
  const down = [...c.down].sort((a, b) => a - b);
  assert(times.length === down.length && times.length >= 2, `${title}: ${times.length} time labels for ${down.length} lines`);
  times.forEach((t, i) => {
    near(t.x, down[i], 1.5, `${title}: position of time label ${t.text}`);
    const ts = Math.round(timeAt(down[i]) / 60) * 60;
    const date = format(ts, { day: 'numeric', month: 'short' }, zone);
    const clock = format(ts, { hour: '2-digit', minute: '2-digit' }, zone).replace('24:', '00:');
    const wantsDate = body.range === '7d' || (body.range === '24h' && clock === '00:00');
    assert(body.range !== '7d' || clock === '00:00', `${title}: a 7-day label is at ${clock}, not midnight`);
    assert(t.text === (wantsDate ? date : clock), `${title}: label "${t.text}" is at ${date}, ${clock}`);
    if (i > 0) assert(t.left > times[i - 1].right + 2, `${title}: labels "${times[i - 1].text}" and "${t.text}" touch`);
  });

  // Every point: first split them into runs here, then compare with what was drawn.
  const runs = [];
  for (const p of points) {
    const run = runs.at(-1);
    if (run && run.at(-1).ts + body.bucket_seconds === p.ts) run.push(p);
    else runs.push([p]);
  }
  const long = runs.filter((r) => r.length > 1);
  const single = runs.filter((r) => r.length === 1);
  assert(c.moves.every((n) => n === 1), `${title}: one path jumps over a gap`);
  assert(c.lines.length === long.length && c.dots.length === single.length && c.bands.length === runs.length,
    `${title}: drew ${c.lines.length} lines, ${c.dots.length} dots and ${c.bands.length} bands for ${long.length} runs and ${single.length} single points`);
  assert(c.opacity.every((o) => o === '0.3'), `${title}: band opacity ${c.opacity}`);

  const within = (0.011 / (bottom - top)) * (high - low) + 1e-6; // positions are rounded to 0.01 px
  const middle = (p) => (Math.max(p.ts, body.start) + Math.min(p.ts + body.bucket_seconds, body.end)) / 2;
  const compare = ([x, y], ts, value, what) => {
    near(x, xOf(ts), 0.011, `${title}: time of ${what} for bucket ${p0(ts)}`);
    near(valueAt(y), value, within, `${title}: ${what} for bucket ${p0(ts)}`);
  };
  const p0 = (ts) => when(ts, zone);
  let checked = 0;
  const bands = [...c.bands];
  for (const run of runs) {
    const band = bands.shift();
    assert(band.length === (run.length === 1 ? 4 : run.length * 2), `${title}: a band has ${band.length} corners for ${run.length} points`);
    if (run.length === 1) {
      const [p] = run;
      compare(c.dots[single.indexOf(run)], middle(p), p.avg, 'average (dot)');
      near((band[0][0] + band[1][0]) / 2, xOf(middle(p)), 0.02, `${title}: middle of a single band`);
      near(band[1][0] - band[0][0], Math.max(4, xOf(Math.min(p.ts + body.bucket_seconds, body.end)) - xOf(Math.max(p.ts, body.start))), 0.03, `${title}: width of a single band`);
      for (const corner of [0, 1]) near(valueAt(band[corner][1]), p.max, within, `${title}: max of a single point`);
      for (const corner of [2, 3]) near(valueAt(band[corner][1]), p.min, within, `${title}: min of a single point`);
    } else {
      const line = c.lines[long.indexOf(run)];
      assert(line.length === run.length, `${title}: a line has ${line.length} of ${run.length} points`);
      run.forEach((p, i) => {
        compare(line[i], middle(p), p.avg, 'average');
        compare(band[i], middle(p), p.max, 'max');
        compare(band[band.length - 1 - i], middle(p), p.min, 'min');
      });
    }
    checked += run.length * 3;
  }
  for (const [x, y] of [...c.lines.flat(), ...c.bands.flat(), ...c.dots]) {
    assert(x >= 0 && x <= c.width && y >= 0 && y <= c.height, `${title}: something is drawn outside the plot at ${x}, ${y}`);
  }
  return { checked, runs: long.length, dots: single.length, times: times.map((t) => t.text), values: values.map((t) => t.text), chart: c };
}

const MODES = ['Overview', 'Detailed'];

/** The sentence a card should have, worked out here from the server's answer and not with the app's code. */
function expectedSentence(body, { metric, stats, points }, zone) {
  const { subject, each, end } = {
    temp_c: { subject: 'Temperature', each: '°C', end: '' },
    humidity: { subject: 'Humidity', each: '%', end: '' },
    iaq: { subject: 'The score', each: '', end: ' out of 100' },
  }[metric] ?? { subject: 'Soil moisture', each: '%', end: '' };
  const v = (n) => `${n.toFixed(1)}${each}`;
  if (stats.count === 1) return `There is only one saved reading: ${v(stats.avg)}${end}.`;
  if (stats.min === stats.max) return `${subject} was ${v(stats.min)}${end} in every saved reading.`;
  if (v(stats.min) === v(stats.max)) return `${subject} stayed close to ${v(stats.avg)}${end} in the saved readings.`;
  if (metric === 'temp_c' || metric === 'iaq' || points.length === 1) return `${subject} ranged from ${v(stats.min)} to ${v(stats.max)}${end} during this period.`;

  const time = (ts) => format(ts, { hour: '2-digit', minute: '2-digit' }, zone).replace('24:', '00:');
  const day = (ts) => format(ts, { day: 'numeric', month: 'short' }, zone);
  const days = {};
  const during = (key) => {
    const at = points.filter((p) => p[key] === stats[key]).map((p) => p.ts);
    if (at.some((ts, i) => i > 0 && ts - at[i - 1] !== body.bucket_seconds)) return null;
    const [from, to] = [Math.max(at[0], body.start), Math.min(at.at(-1) + body.bucket_seconds, body.end)];
    if (day(from) === day(to) && time(from) !== time(to)) days[key] = { day: day(from), text: `between ${time(from)} and ${time(to)}` };
    if (when(from, zone) === when(to, zone)) return `around ${time(from)} on ${day(from)}`;
    return day(from) === day(to) ? `between ${time(from)} and ${time(to)} on ${day(from)}` : `between ${time(from)} on ${day(from)} and ${time(to)} on ${day(to)}`;
  };
  const [high, low] = [during('max'), during('min')];
  if (!high && !low) return `${subject} ranged from ${v(stats.min)} to ${v(stats.max)}${end} during this period.`;
  if (high === low) return `${subject} had its highest and lowest readings ${high}.`;
  if (days.max && days.min && days.max.day === days.min.day) return `${subject} was highest ${days.max.text} and lowest ${days.min.text} on ${days.max.day}.`;
  return `${subject} ${high ? `was highest ${high}` : 'reached its highest level at different times'}. It ${low ? `was lowest ${low}` : 'reached its lowest level at different times'}.`;
}

/** Checks every Overview card against the server: its name, average, sentence, highest and lowest, and gap message. */
async function compareOverview(body, zone) {
  const t = flat(await page.text());
  const period = `${when(body.start, zone)} to ${when(body.end, zone)}`;
  assert(t.includes(period), `the period "${period}" is missing from: ${t.slice(0, 300)}`);
  const name = { '1h': '1-hour', '24h': '24-hour', '7d': '7-day' }[body.range];
  let from = 0;
  for (const s of body.series) {
    const { unit } = info(s.metric);
    const plant = s.metric.startsWith('soil_');
    const title = plant ? `Plant ${s.metric.slice(5)}` : info(s.metric).title;
    const find = (wanted) => {
      const at = t.indexOf(wanted, from);
      assert(at >= 0, `${title}: missing or out of order: "${wanted}"\n   in: ${t.slice(from, from + 600)}`);
      from = at + wanted.length;
    };
    if (!s.stats) {
      find(`${title} No readings in this period.`);
      continue;
    }
    find(`${title} ${plant ? 'Soil moisture, ' : ''}${name} average ${s.stats.avg.toFixed(1)} ${unit}`);
    if (plant || s.metric === 'humidity') find(`Lowest ${s.stats.min.toFixed(1)} ${unit} Highest ${s.stats.max.toFixed(1)} ${unit}`);
    find(expectedSentence(body, s, zone));
  }
  return t;
}

/** Opens Analytics at its address. Most checks use Detailed, because it shows every number. */
async function openAnalytics(server, { token, mode = 'Detailed' } = {}) {
  await page.configure(url(server), token);
  page.lastBody = null;
  page.requests.length = 0;
  await page.goto('/analytics');
  await setMode(mode);
}

async function setMode(mode) {
  await page.click('tab', mode);
  await page.until(`document.querySelector('[role="tab"][aria-label="${mode}"]')?.getAttribute('aria-selected') === 'true'`, 5000, `${mode} to be selected`);
  // Each mode has its own charts, and they are only drawn once they have been measured.
  await page.until(
    `[...document.querySelectorAll('[role="img"][aria-label*=" chart, "]')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]')).every((e) => e.querySelector('svg'))`,
    5000,
    `the ${mode} charts to be drawn`,
  );
}

async function waitForAnswer(range) {
  for (let i = 0; i < 200 && page.lastBody?.range !== range; i++) await sleep(50);
  assert(page.lastBody?.range === range, `no ${range} answer arrived`);
  const body = page.lastBody;
  await page.untilText(when(body.end));
  if (body.series.some((s) => s.points.length)) await page.until(`!!document.querySelector('[role="img"] svg')`, 5000, 'a chart');
  return body;
}

/** Waits for a new request to this server. Older requests must be cleared first, so none of them is used by mistake. */
async function waitForRequest(server) {
  const find = () => page.requests.find((r) => r.url.startsWith(url(server)));
  for (let i = 0; i < 100 && !find(); i++) await sleep(50);
  assert(find(), `no request was sent to the ${server} server`);
  return find();
}

const selected = () =>
  page.eval(`[...document.querySelectorAll('[role="radio"]')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]')).map((e) => e.getAttribute('aria-label') + '=' + e.getAttribute('aria-checked')).join(', ')`);

async function showMadeUp(range, metrics, end, mode = 'Detailed') {
  const made = answer(range, metrics, end);
  page.handler = ({ range: asked }) => (asked === range ? made : marked(asked, 20));
  await openAnalytics('demo', { mode });
  if (range !== '24h') {
    page.lastBody = null;
    await page.click('radio', LABEL[range]);
  }
  return waitForAnswer(range);
}

// ---- the checks ---------------------------------------------------------------------------------

async function statisticsChecks() {
  await check('01 Home > Analytics: 24 hours is selected first, and the numbers match the server', async () => {
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Connected', 20_000);
    page.lastBody = null;
    await page.click('button', 'Analytics');
    const body = await waitForAnswer('24h');
    assert((await page.path()) === '/analytics', 'wrong path');
    await setMode('Detailed');
    compareStats(await page.text(), body);
    assert((await selected()) === '1 hour=false, 24 hours=true, 7 days=false', await selected());
    assert(page.requests.at(-1).auth === `Bearer ${TOKEN}`, 'the saved token was not used');
    assert(!page.requests.at(-1).url.includes(TOKEN), 'the token is in the address');
  });

  for (const range of ['1h', '24h', '7d']) {
    await check(`02 ${range}: every statistic matches the server`, async () => {
      await openAnalytics('demo');
      if (range !== '24h') {
        await waitForAnswer('24h');
        page.lastBody = null;
        await page.click('radio', LABEL[range]);
      }
      const body = await waitForAnswer(range);
      compareStats(await page.text(), body);
      assert(Math.round(body.end - body.start) === LENGTH[range], 'wrong period');
      assert((await selected()).includes(`${LABEL[range]}=true`) && (await selected()).split('true').length === 2, await selected());
    });
  }

  await check('03 selecting the current range again does not send another request', async () => {
    await openAnalytics('demo');
    await waitForAnswer('24h');
    const before = page.requests.length;
    await page.click('radio', '24 hours');
    await sleep(700);
    assert(page.requests.length === before, `${page.requests.length - before} extra request(s)`);
  });
}

async function loadingChecks() {
  await check('04 first load: a loading message, with no numbers or charts', async () => {
    page.handler = () => ({ delay: 1500, ...marked('24h', 24.4) });
    await openAnalytics('demo');
    const t = flat(await page.untilText('Loading readings'));
    assert(!/\d+\.\d/.test(t), `numbers while loading: ${t}`);
    assert(!(await page.eval(`document.querySelector('[role="img"]')`)), 'a chart while loading');
    assert((await page.find('button', 'Loading…'))?.disabled, 'the button should be disabled');
    await page.untilText('24.4');
  });

  for (const mode of MODES) await check(`05 ${mode}, refresh: numbers and charts stay, one request is sent, then both are updated`, async () => {
    page.handler = () => marked('24h', 24.4);
    await openAnalytics('demo', { mode });
    await page.untilText('24.4');
    page.handler = () => ({ delay: 1500, ...marked('24h', 25.5) });
    const before = page.requests.length;
    await page.click('button', 'Refresh');
    await page.untilText('Updating');
    assert((await page.text()).includes('24.4'), 'the old numbers were hidden');
    assert((await readChart('Temperature')).label.includes('24.4'), 'the old chart was hidden');
    assert((await page.find('button', 'Updating…'))?.disabled, 'the button should be disabled');
    for (let i = 0; i < 3; i++) await page.click('button', 'Updating…');
    await page.untilText('25.5');
    await page.until(`!!document.querySelector('[role="img"][aria-label*="25.5"]')`);
    assert(page.requests.length === before + 1, `${page.requests.length - before} requests for one refresh`);
    const label = (await readChart('Temperature')).label;
    assert(!(await page.text()).includes('24.4') && !label.includes('24.4'), `old numbers are still there: ${label}`);
  });
}

async function oldAnswerChecks() {
  for (const mode of MODES) await check(`06 ${mode}, rapid changes: no number or chart ever appears under the wrong range`, async () => {
    let count24 = 0;
    page.handler = ({ range }) => {
      if (range === '1h') return { delay: 2500, ...marked('1h', 11.1) };
      if (range === '7d') return { delay: 1500, ...marked('7d', 77.7) };
      return count24++ ? { delay: 700, ...marked('24h', 24.9) } : marked('24h', 24.4);
    };
    await openAnalytics('demo', { mode });
    await page.untilText('24.4');
    // Looks at the text and chart descriptions after every change to the page, not just now and then.
    await page.eval(`(() => {
      const allowed = { '1 hour': ['11.1'], '24 hours': ['24.4', '24.9'], '7 days': ['77.7'] };
      window.__wrong = []; window.__seen = new Set();
      const look = () => {
        const on = document.querySelector('[role="radio"][aria-checked="true"]')?.getAttribute('aria-label');
        const charts = [...document.querySelectorAll('[role="img"]')].map((e) => e.getAttribute('aria-label')).join(' ');
        const text = document.querySelector('#root').textContent;
        for (const v of ['11.1', '24.4', '24.9', '77.7']) for (const [kind, all] of [['text', text], ['chart', charts]]) if (all.includes(v)) {
          window.__seen.add(on + ': ' + v + ' in ' + kind);
          if (!allowed[on]?.includes(v)) window.__wrong.push(on + ' showed ' + v + ' in ' + kind);
        }
      };
      window.__watch = new MutationObserver(look);
      window.__watch.observe(document.querySelector('#root'), { subtree: true, childList: true, characterData: true, attributes: true });
      look();
    })()`);
    for (const label of ['1 hour', '7 days', '24 hours']) await page.click('radio', label);
    await page.untilText('24.9');
    await sleep(3200); // both slower answers have arrived by now
    assert(page.requests.length === 4 && page.requests.every((r) => r.done), JSON.stringify(page.requests.map((r) => [r.range, !!r.done])));
    const t = await page.text();
    assert(t.includes('24.9') && !t.includes('11.1') && !t.includes('77.7'), t.slice(0, 400));
    // Now wait for a new range, to show that the watching above does notice changes.
    await page.click('radio', '7 days');
    await page.untilText('Loading readings');
    await page.untilText('77.7');
    await page.until(`!!document.querySelector('[role="img"][aria-label*="77.7"]')`);
    const { wrong, seen } = await page.eval(`(window.__watch.disconnect(), { wrong: window.__wrong, seen: [...window.__seen] })`);
    assert(wrong.length === 0, `wrong numbers: ${JSON.stringify(wrong)}`);
    for (const s of ['24 hours: 24.9 in text', '24 hours: 24.9 in chart', '7 days: 77.7 in text', '7 days: 77.7 in chart']) {
      assert(seen.includes(s), `the watcher did not notice "${s}", only ${JSON.stringify(seen)}`);
    }
  });

  await check('07 a late error from an old range is ignored', async () => {
    page.handler = ({ range }) => (range === '1h' ? { delay: 1500, status: 500, body: { detail: 'late problem' } } : marked(range, 77.7));
    await openAnalytics('demo');
    await page.untilText('77.7');
    await page.click('radio', '1 hour');
    await page.click('radio', '7 days');
    await page.untilText('77.7');
    await sleep(2000);
    const t = await page.text();
    assert(t.includes('77.7') && !t.includes('late problem') && !t.includes('Could not'), t.slice(0, 400));
  });

  for (const mode of MODES) await check(`08 ${mode}, changing the server hides the old numbers and charts while the new server loads`, async () => {
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Connected', 20_000);
    page.lastBody = null;
    await page.click('button', 'Analytics');
    await waitForAnswer('24h');
    await setMode(mode);
    page.handler = () => ({ status: 401, body: { detail: 'Not authorised' } });
    await page.click('button', 'Refresh');
    await page.untilText('did not accept the access token');
    page.handler = (r) => (r.url.startsWith(url('empty')) ? { delay: 5000 } : {});
    await page.click('button', 'Open settings');
    await page.untilText('Where the house server runs');
    await page.type('Server address', url('empty'));
    page.requests.length = 0;
    await page.click('button', 'Save');
    const slow = await waitForRequest('empty');
    await page.untilText('Quick controls');
    await page.eval('history.back()');
    await page.until(`location.pathname === '/analytics'`);
    const waiting = flat(await page.untilText('Saved sensor readings'));
    assert(!slow.done, 'the new server answered too early for this check to mean anything');
    assert(waiting.includes('Loading readings') && !/\d+\.\d/.test(waiting) && !waiting.includes('did not accept'), `left over: ${waiting}`);
    assert((await readChart('Temperature')) === null, 'a chart from the old server is still there');
    const t = flat(await page.untilText('No readings in this period'));
    assert(!/\d+\.\d/.test(t) && !t.includes('Could not'), t);
  });

  await check('09 a slow answer from the old server never appears after changing servers', async () => {
    page.handler = (r) => (r.url.startsWith(url('demo')) ? { delay: 5000, ...marked('24h', 66.6) } : {});
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Connected', 20_000);
    page.requests.length = 0;
    await page.click('button', 'Analytics');
    await page.untilText('Loading readings');
    const slow = await waitForRequest('demo');
    await page.click('button', 'Close');
    await page.click('button', 'Settings');
    await page.type('Server address', url('empty'));
    await page.click('button', 'Save');
    await page.untilText('Quick controls');
    await page.click('button', 'Analytics');
    await page.untilText('No readings in this period');
    assert(!slow.done, 'the slow answer came too early for this check to mean anything');
    while (!slow.done && !slow.cancelled) await sleep(200);
    await sleep(800);
    const t = await page.text();
    assert(t.includes('No readings in this period') && !t.includes('66.6'), t.slice(0, 300));
  });
}

async function missingDataChecks() {
  await check('10 empty database: one clear message in every range, with no zeros or charts', async () => {
    await openAnalytics('empty');
    for (const range of ['24h', '1h', '7d']) {
      if (range !== '24h') {
        page.lastBody = null;
        await page.click('radio', LABEL[range]);
      }
      const body = await waitForAnswer(range);
      assert(body.series.every((s) => s.stats === null), 'the server should have no data');
      for (const mode of MODES) {
        await setMode(mode);
        const t = flat(await page.untilText('No readings in this period'));
        assert(!/\d+\.\d|NaN|undefined|null|\b0 readings/.test(t) && t.split('No readings in this period').length === 2, `${mode}: ${t}`);
        // Charts are images with a name. Expo's own development message also has a drawing, but not like this.
        const found = await page.eval(`[...document.querySelectorAll('[role="img"], [aria-label^="Look at one time"]')].map((e) => e.outerHTML.slice(0, 160))`);
        assert(found.length === 0, `${mode}, ${range}: there is a chart: ${found[0]}`);
      }
    }
    await setMode('Overview');
    await page.shot('10-empty');
  });

  await check('11 partly filled database: charts only where there is data, and a real 0 is kept', async () => {
    await openAnalytics('partial');
    for (const range of ['24h', '1h', '7d']) {
      if (range !== '24h') {
        page.lastBody = null;
        await page.click('radio', LABEL[range]);
      }
      const body = await waitForAnswer(range);
      compareStats(await page.text(), body);
      for (const { metric } of body.series) await compareChart(body, metric);
      const t = flat(await page.text());
      assert(t.includes('Soil moisture: plant 3 Min 0.0 % Average 15.0 % Max 30.0 % 2 readings'), t);
      assert(t.includes('Humidity No readings in this period.'), t);
      if (range === '1h') await page.shot('11-partly-filled', { fullPage: true });
    }
  });

  await check('12 no plants: says so, and one reading is not called "1 readings"', async () => {
    const end = Math.floor(Date.now() / 1000);
    await showMadeUp('24h', { temp_c: [point(Math.floor(end / 900) * 900 - 900, 20.5)] }, end);
    const t = flat(await page.untilText('20.5'));
    assert(t.includes('Soil moisture No plant readings in this period.') && t.includes('1 reading ·'), t);
  });

  await check("13 plants stay in the server's number order, each with its own chart", async () => {
    const end = Math.floor(Date.now() / 1000);
    const at = Math.floor(end / 900) * 900 - 1800;
    const body = await showMadeUp('24h', { soil_0: [point(at, 5), point(at + 900, 6)], soil_2: [point(at, 20), point(at + 900, 21)], soil_10: [point(at, 90), point(at + 900, 91)] }, end);
    const t = flat(await page.text());
    const places = [0, 2, 10].map((p) => t.indexOf(`Soil moisture: plant ${p} Min`));
    assert(places.every((x, i) => x >= 0 && (i === 0 || x > places[i - 1])), t);
    for (const plant of [0, 2, 10]) await compareChart(body, `soil_${plant}`);
  });
}

async function errorChecks() {
  await check('14 wrong token: a clear error, with no numbers; correcting it in Settings works', async () => {
    await openAnalytics('demo', { token: 'wrong-token' });
    const t = flat(await page.untilText('did not accept the access token'));
    assert(t.includes('Could not load') && !/\d+\.\d/.test(t), t);
    const before = page.requests.length;
    await page.click('button', 'Try again');
    await sleep(800);
    assert(page.requests.length === before + 1 && (await page.text()).includes('did not accept'), 'Try again should ask once more');
    await page.click('button', 'Open settings');
    await page.type('Access token', TOKEN);
    page.lastBody = null;
    const asked = page.requests.length;
    await page.click('button', 'Save');
    await page.untilText('Quick controls');
    // The first Analytics page is still open behind Home, and asks again with the new token. Its answer could have one
    // reading less than the next one, so it must not be used for the new page.
    for (let i = 0; i < 200 && !page.lastBody; i++) await sleep(50);
    assert(page.requests.length === asked + 1 && page.lastBody, 'the first Analytics page should ask again with the new token');
    page.lastBody = null;
    await page.click('button', 'Analytics');
    const body = await waitForAnswer('24h');
    await setMode('Detailed');
    compareStats(await page.text(), body);
  });

  for (const mode of MODES) await check(`15 ${mode}, server stops: old numbers and charts are kept and marked; other ranges show only the error; retry works`, async () => {
    await openAnalytics('demo', { mode });
    const before = await waitForAnswer('24h');
    await stop('server-demo');
    try {
      await page.click('button', 'Refresh');
      let t = flat(await page.untilText('Could not update', 15_000));
      assert(t.includes('Could not reach the server') && t.includes(`out of date. They were loaded at ${when(before.end)}`), t);
      if (mode === 'Detailed') {
        compareStats(await page.text(), before);
        for (const { metric } of before.series) await compareChart(before, metric);
      } else {
        await compareOverview(before);
      }
      await page.shot(`15-server-stopped-${mode.toLowerCase()}`);
      await page.click('radio', '1 hour');
      t = flat(await page.untilText('Could not load', 15_000));
      assert(!/\d+\.\d/.test(t) && !t.includes('out of date'), `numbers from another range: ${t}`);
      assert((await readChart('Temperature')) === null, 'a chart from another range');
    } finally {
      await startServer('demo'); // always, so a failure here cannot break the later checks
    }
    page.lastBody = null;
    await page.click('button', 'Try again');
    const body = await waitForAnswer('1h');
    if (mode === 'Detailed') compareStats(await page.text(), body);
    else await compareOverview(body);
    assert(!(await page.untilText('Connected', 25_000)).includes('Could not'), 'the error is still there');
  });

  for (const [name, plan, message] of [
    ['too many requests (429)', { status: 429, body: {} }, 'Too many requests. Wait a moment.'],
    ['server error (500)', { status: 500, body: {} }, 'The server answered with an error (500).'],
    ['an older server without analytics (404)', { status: 404, body: { detail: 'Not Found' } }, 'This server does not have analytics yet.'],
    ['an answer that is not JSON', { status: 200, raw: '<html>not json' }, 'Could not reach the server.'],
  ]) {
    await check(`16 ${name}: a clear message, and Try again works`, async () => {
      page.handler = () => plan;
      await openAnalytics('demo');
      const t = flat(await page.untilText(message));
      assert(t.includes('Could not load') && !/\d+\.\d/.test(t), t);
      page.handler = () => marked('24h', 23.3);
      await page.click('button', 'Try again');
      assert(!(await page.untilText('23.3')).includes('Could not'), 'the error is still there');
    });
  }

  await check('17 no answer for 8 seconds: says it took too long, and the late answer is ignored', async () => {
    page.handler = () => ({ delay: 10_000, ...marked('24h', 24.4) });
    await openAnalytics('demo');
    await page.untilText('The server took too long to answer.', 12_000);
    page.handler = () => marked('24h', 23.3);
    await page.click('button', 'Try again');
    await page.untilText('23.3');
    await sleep(2500);
    const t = await page.text();
    assert(t.includes('23.3') && !t.includes('24.4'), 'the late answer replaced the new one');
  });
}

async function navigationChecks() {
  await check('18 opened directly: loads, and Close goes to Home', async () => {
    await openAnalytics('demo');
    await waitForAnswer('24h');
    await page.click('button', 'Close');
    await page.untilText('Quick controls');
    assert((await page.path()) === '/', await page.path());
  });

  await check('19 opened from Home: Close, browser Back, and reload then Close all return to Home', async () => {
    await page.configure(url('demo'));
    for (const way of ['close', 'back', 'reload']) {
      await page.goto('/');
      await page.untilText('Quick controls');
      await page.click('button', 'Analytics');
      await page.untilText('Saved sensor readings');
      if (way === 'reload') {
        await page.goto('/analytics');
        await page.untilText('Saved sensor readings');
      }
      if (way === 'back') await page.eval('history.back()');
      else await page.click('button', 'Close');
      await page.untilText('Quick controls');
      assert((await page.path()) === '/', `${way}: ${await page.path()}`);
    }
  });

  await check('20 opened directly with no server saved: goes to Settings', async () => {
    await page.eval('localStorage.clear()');
    await page.goto('/analytics');
    await page.untilText('Where the house server runs');
    assert((await page.path()) === '/settings', await page.path());
  });

  await check('22 Close and Refresh never move while data loads, arrives, fails or is missing', async () => {
    const places = {};
    const place = async (state, refresh) => {
      const find = (n) => `[...document.querySelectorAll('[role="button"]')].find((e) => e.getAttribute('aria-label') === ${JSON.stringify(n)} && e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'))`;
      places[state] = await page.eval(`(document.querySelectorAll('#root *').forEach((e) => { if (e.scrollTop) e.scrollTop = 0; }), JSON.stringify([${find('Close')}, ${find(refresh)}].map((e) => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].map(Math.round); })))`);
    };
    page.handler = () => ({ delay: 2500 });
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Quick controls');
    await page.click('button', 'Analytics');
    await page.untilText('Loading readings');
    await place('loading', 'Loading…');
    const close = await page.find('button', 'Close');
    await page.untilText('Plant 2');
    await page.until(`!!document.querySelector('[role="img"] svg')`);
    await place('loaded', 'Refresh');
    // Press where Close was while loading, as someone would if the data arrived just before their tap.
    await page.press(close);
    await page.untilText('Quick controls', 3000);
    page.handler = () => ({ status: 500, body: {} });
    await page.click('button', 'Analytics');
    await page.untilText('Could not load');
    await place('error', 'Refresh');
    page.handler = null;
    await openAnalytics('empty');
    await page.untilText('No readings in this period');
    await place('empty', 'Refresh');
    assert(new Set(Object.values(places)).size === 1, `moved: ${JSON.stringify(places)}`);
  });
}

async function existingScreenChecks() {
  await check('30 all five tabs and the Home buttons are still there', async () => {
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Connected', 20_000);
    const tabs = await page.eval(`[...document.querySelectorAll('[role="tab"]')].filter((e) => e.checkVisibility()).map((e) => e.innerText.trim().split('\\n').pop()).join()`);
    assert(tabs === 'Home,Security,Plants,Jarvis,Alerts', tabs);
    for (const name of ['Analytics', 'Lab results', 'Settings']) assert(await page.find('button', name), `there is no ${name} button`);
  });

  const onHome = async () => {
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Connected', 20_000);
  };
  const isOn = (name) => `document.querySelector('input[aria-label="${name}"]').checked`;

  await check('31 Home: the Fan switch works through MQTT and the simulator', async () => {
    await onHome();
    const before = await page.eval(isOn('Fan'));
    await page.click('switch', 'Fan');
    await page.until(`${isOn('Fan')} === ${!before}`, 8000, 'the fan to change');
    await page.click('switch', 'Fan');
    await page.until(`${isOn('Fan')} === ${before}`, 8000, 'the fan to change back');
  });

  await check('32 Security: arm and disarm', async () => {
    await onHome();
    await page.click('tab', 'Security');
    await page.untilText('Door activity');
    await page.click('switch', 'Armed');
    await page.until(isOn('Armed'), 8000, 'the system to be armed');
    await page.click('switch', 'Armed');
    await page.until(`!${isOn('Armed')}`, 8000, 'the system to be disarmed');
  });

  await check('33 Plants: soil is shown, and Water now starts the pump', async () => {
    await onHome();
    await page.click('tab', 'Plants');
    await page.untilText(/Plant \| 1 \| \d+ \| %.*Plant \| 2 \| \d+ \| %/);
    await page.untilText('Water now', 15_000); // the pump may still be running if this check is repeated
    await page.click('button', 'Water now');
    await page.untilText('Watering…');
  });

  await check('34 Jarvis: answers a question', async () => {
    await onHome();
    await page.click('tab', 'Jarvis');
    await page.click('button', 'Is there a mold risk?');
    await page.untilText(/No mold risk right now|there is a mold risk|Conditions are building/);
  });

  await check('35 Alerts: opens', async () => {
    await onHome();
    await page.click('tab', 'Alerts');
    await page.until(`location.pathname === '/alerts'`);
    await page.untilText(/There are no open critical alerts\. This does not prove that the house is safe\.|open critical alert/);
    await page.untilText('Other recent alerts');
  });

  await check('36 Lab results: save a result and see it', async () => {
    await onHome();
    await page.click('button', 'Lab results');
    await page.type('For example: Aspergillus ITS region', 'Browser test');
    await page.click('button', 'Save result');
    await page.untilText(/Browser test.*just now/);
    await page.click('button', 'Close');
    await page.untilText('Quick controls');
  });

  await check('38 R14: every button, tab, choice and text box on every screen is at least 48 x 48 px', async () => {
    // Measured as drawn, so padding and text count. Big areas such as a chart or the space beside a panel are fine.
    // The on/off switches are NOT fixed (React Native's Switch: 40 x 20 px in a browser; its size on Android must be
    // checked on the phone). They are listed on every run instead of being hidden.
    const measure = `(() => {
      const visible = [...document.querySelectorAll('#root *, [role="dialog"] *')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'));
      const targets = visible.filter((e) => e.matches('[role="button"], [role="tab"], [role="radio"], [role="switch"], [role="checkbox"], input, textarea'));
      return [...new Set(targets)].map((e) => { const b = e.getBoundingClientRect(); return { role: e.getAttribute('role'), name: e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.textContent.trim().slice(0, 30), w: Math.round(b.width), h: Math.round(b.height) }; })
        .filter((b) => b.w > 0 && b.h > 0 && (b.h < 47.5 || b.w < 47.5));
    })()`;
    const small = [];
    try {
      for (const width of [320, 390, 1280]) {
        await page.size(width, 844);
        await onHome();
        for (const [screen, open] of [['Home', null], ['Security', 'Door activity'], ['Plants', 'Water now'], ['Jarvis', 'Message to Jarvis'], ['Alerts', null]]) {
          if (open !== null || screen === 'Alerts') {
            await page.click('tab', screen);
            if (open) await page.untilText(open === 'Message to Jarvis' ? 'Jarvis' : open, 15_000);
            await sleep(500);
          }
          small.push(...(await page.eval(measure)).map((b) => ({ width, screen, ...b })));
        }
        await page.click('tab', 'Jarvis');
        await page.untilText('Message to Jarvis', 15_000).catch(() => {});
        await page.click('button', 'Conversation history');
        await page.untilText('+ New conversation');
        await sleep(500);
        small.push(...(await page.eval(measure)).map((b) => ({ width, screen: 'Conversations', ...b })));
        for (const [pathname, text] of [['/lab', 'Lab result'], ['/settings', 'Test connection'], ['/analytics', 'Analytics']]) {
          await page.goto(pathname);
          await page.untilText(text, 15_000);
          await sleep(500);
          small.push(...(await page.eval(measure)).map((b) => ({ width, screen: pathname, ...b })));
        }
      }
    } finally {
      await page.size(390, 844);
    }
    const list = (items) => [...new Set(items.map((b) => `${b.screen}: "${b.name}" ${b.w}x${b.h}`))];
    const switches = list(small.filter((b) => b.role === 'switch'));
    if (switches.length) console.log(`      NOTE R14: on/off switches not changed (${switches.length}): ${switches.join('; ')}`);
    const each = list(small.filter((b) => b.role !== 'switch'));
    assert(each.length === 0, `too small to tap easily (${each.length}): ${each.join('; ')}`);
  });

  await check('37 Settings: Test connection works', async () => {
    await onHome();
    await page.click('button', 'Settings');
    await page.click('button', 'Test connection');
    await page.untilText('Connected. The house is reachable.');
    await page.click('button', 'Close');
    await page.untilText('Quick controls');
  });
}

async function chartChecks() {
  for (const range of ['1h', '24h', '7d']) {
    await check(`40 ${range}: every point of every chart matches the server, and gaps stay empty`, async () => {
      await openAnalytics('demo');
      if (range !== '24h') {
        await waitForAnswer('24h');
        page.lastBody = null;
        await page.click('radio', LABEL[range]);
      }
      const body = await waitForAnswer(range);
      assert(body.series.length === 5, `expected 5 metrics, got ${body.series.length}`);
      let checked = 0;
      let first;
      for (const { metric } of body.series) {
        const r = await compareChart(body, metric);
        assert(r.runs >= 2, `${metric}: the demo data has a gap, but the line does not break`);
        checked += r.checked;
        first ??= r;
      }
      const t = flat(await page.text());
      // Only completely empty buckets can be counted, so the note must not sound exact.
      assert(/No readings for at least .+ in total, where the chart is empty\./.test(t), `the note about gaps is missing: ${t.slice(0, 600)}`);
      const covers = { '1h': '1 min', '24h': '15 min', '7d': '2 h' }[range];
      assert(t.includes(`Each chart point covers up to ${covers}. Short gaps may not show.`), `the note about points is missing: ${t.slice(0, 300)}`);
      console.log(`      ${checked} values matched; lines per chart: ${first.runs}; time labels: ${first.times.join(' ')}; °C labels: ${first.values.join(' ')}`);
      await page.shot(`40-detailed-${range}`, { fullPage: true });
      if (range === '24h') await page.shot('40-detailed-phone');
    });
  }

  // T0 is a whole number of 2-hour buckets, so it is also a whole number of smaller ones.
  const T0 = Math.floor(Date.now() / 1000 / 7200) * 7200;
  const every = (from, to, step, value) => {
    const out = [];
    for (let ts = from; ts <= to; ts += step) out.push(point(ts, ...[value(ts)].flat()));
    return out;
  };

  await check('41 real zeros are drawn on the 0 line, and 100 on the 100 line', async () => {
    const body = await showMadeUp('24h', { humidity: every(T0 - 18_000, T0 - 900, 900, (ts) => ((ts / 900) % 2 ? [0, 0, 100] : [100, 0, 100])), soil_1: every(T0 - 18_000, T0 - 900, 900, () => 0) }, T0);
    const { chart } = await compareChart(body, 'soil_1');
    const zero = Math.max(...chart.across);
    assert(chart.lines[0].every(([, y]) => Math.abs(y - zero) < 0.02), 'the zeros are not on the 0 line');
    await compareChart(body, 'humidity');
    await page.shot('41-zeros', { fullPage: true });
  });

  await check('42 single points are dots with their own range, next to lines and long gaps', async () => {
    const body = await showMadeUp('7d', {
      temp_c: [point(T0 - 500_400, 22, 20, 25)],
      humidity: [point(T0 - 597_600, 40, 30, 50), ...every(T0 - 360_000, T0 - 324_000, 7200, () => [60, 50, 70]), point(T0 - 7200, 80, 75, 85)],
      iaq: [point(T0, 50, 40, 60)],
    }, T0);
    const temperature = await compareChart(body, 'temp_c');
    const humidity = await compareChart(body, 'humidity');
    const air = await compareChart(body, 'iaq');
    assert(temperature.dots === 1 && temperature.runs === 0, 'temperature should be one dot');
    assert(humidity.dots === 2 && humidity.runs === 1, 'humidity should be two dots and one line');
    assert(air.dots === 1, 'a bucket that starts exactly at the end should be a dot');
    assert(temperature.chart.label.includes('One point: average 22.0, min 20.0, max 25.0'), temperature.chart.label);
    await page.shot('42-single-points', { fullPage: true });
  });

  await check('43 constant values are a flat line with space around them', async () => {
    const body = await showMadeUp('24h', { temp_c: every(T0 - 72_000, T0 - 900, 900, () => 24), iaq: every(T0 - 72_000, T0 - 900, 900, () => 85) }, T0);
    const { chart, values } = await compareChart(body, 'temp_c');
    assert(new Set(chart.lines[0].map(([, y]) => y)).size === 1, 'the line is not flat');
    assert(values.join() === '23.5,24.0,24.5', values.join());
    assert(chart.label.includes('The average stays at 24.0'), chart.label);
    await compareChart(body, 'iaq');
  });

  await check('44 partial first and last buckets stay inside the chart, at the middle of the part that counts', async () => {
    for (const [range, offset] of [['1h', 25], ['24h', 500], ['7d', 3000]]) {
      const bucket = BUCKET[range];
      const end = T0 - 7200 + offset;
      const first = Math.floor((end - LENGTH[range]) / bucket) * bucket;
      const last = Math.floor(end / bucket) * bucket;
      assert(first < end - LENGTH[range] && last + bucket > end, 'both buckets should be partial');
      const body = await showMadeUp(range, { humidity: every(first, last, bucket, (ts) => [50 + ((ts / bucket) % 20), 30, 90]) }, end);
      const r = await compareChart(body, 'humidity');
      assert(r.runs === 1 && r.dots === 0, 'there should be one unbroken line');
      assert(!(await page.text()).includes('No readings for'), 'partial buckets were called a gap');
    }
  });

  await check('45 temperatures below zero, and very wide ranges', async () => {
    let body = await showMadeUp('24h', { temp_c: every(T0 - 9000, T0 - 900, 900, (ts) => [-8, -10, -5 - ((ts / 900) % 2)]) }, T0);
    const cold = await compareChart(body, 'temp_c');
    assert(Number(cold.values.at(-1)) < 0, `the scale should stay below zero: ${cold.values}`);
    body = await showMadeUp('24h', { temp_c: every(T0 - 9000, T0 - 900, 900, () => [20, -40, 85]) }, T0);
    await compareChart(body, 'temp_c');
  });

  await check('46 time labels use the device time zone, including half-hour offsets and clock changes', async () => {
    // New York's clocks go back at 06:00 UTC on 1 November 2026, inside both periods below.
    const clocksChange = Date.parse('2026-11-01T06:00:00Z') / 1000;
    const notes = [];
    try {
      for (const zone of ['Europe/Istanbul', 'Asia/Kolkata', 'America/New_York']) {
        await page.timeZone(zone);
        for (const [range, end] of [['1h', clocksChange + 1500], ['24h', clocksChange + 50_000], ['7d', clocksChange + 250_000]]) {
          const bucket = BUCKET[range];
          const whole = Math.floor(end / bucket) * bucket;
          const made = answer(range, { humidity: every(whole - bucket * 20, whole, bucket, (ts) => 40 + ((ts / bucket) % 30)) }, end);
          page.handler = ({ range: asked }) => (asked === range ? made : marked(asked, 20));
          await openAnalytics('demo');
          await page.untilText('Humidity');
          await page.click('radio', LABEL[range]);
          await page.untilText(when(end, zone));
          await page.until(`!!document.querySelector('[role="img"] svg')`);
          const r = await compareChart(made.body, 'humidity', zone);
          compareStats(await page.text(), made.body, zone);
          if (range !== '7d') notes.push(`${zone} ${range}: ${r.times.join(' ')}`);
        }
      }
    } finally {
      await page.timeZone('');
    }
    console.log(`      ${notes.join('\n      ')}`);
  });

  await check('47 charts fit and can be read at 320, 360, 390, 768 and 1280 px', async () => {
    try {
      for (const width of [320, 360, 390, 768, 1280]) {
        await page.size(width, 844);
        for (const range of ['1h', '24h', '7d']) {
          const end = T0 + 4000;
          const bucket = BUCKET[range];
          const last = Math.floor(end / bucket) * bucket;
          const points = every(last - LENGTH[range] + bucket, last, bucket, (ts) => [50 + ((ts / bucket) % 40), 0, 100]);
          const body = await showMadeUp(range, { temp_c: points.map((p) => ({ ...p, min: -40, max: 85 })), humidity: points, iaq: points, soil_99: points }, end);
          for (const { metric } of body.series) {
            const { chart, times } = await compareChart(body, metric); // also checks that time labels do not touch
            const outside = chart.texts.filter((t) => t.screenLeft < 0 || t.screenRight > width);
            assert(outside.length === 0, `${width} px, ${range}: off the screen: ${JSON.stringify(outside.map((t) => t.text))}`);
            assert(chart.width >= 200 && chart.width <= width, `${width} px: the plot is ${chart.width} px wide`);
            assert(chart.attributes[0] === chart.width && chart.attributes[1] === chart.height, `${width} px: the drawing is stretched`);
            assert(times.length >= 3 || width < 360, `${width} px, ${range}: only ${times.length} time labels`);
          }
        }
        const scroll = await page.eval('document.scrollingElement.scrollWidth');
        assert(scroll <= width, `${width} px: the page is ${scroll} px wide`);
        const wrapped = await page.eval(`[...document.querySelectorAll('#root *')].filter((e) => e.checkVisibility() && /^-?\\d+\\.\\d/.test(e.textContent) && /(°C|%|\\/ 100)$/.test(e.textContent) && e.firstChild?.nodeType === 3 && e.getBoundingClientRect().height > 34).map((e) => e.textContent)`);
        assert(wrapped.length === 0 || width < 360, `${width} px: numbers wrap: ${wrapped}`);
        if (width === 320) await page.shot(`47-detailed-width-${width}`);
      }
    } finally {
      await page.size(390, 844);
    }
  });

  await check('48 each chart has a summary for screen readers, and it matches the server', async () => {
    await openAnalytics('demo');
    const body = await waitForAnswer('24h');
    for (const { metric, points } of body.series) {
      const { title, axis } = info(metric);
      const { label } = await readChart(title);
      const middle = (p) => when((Math.max(p.ts, body.start) + Math.min(p.ts + body.bucket_seconds, body.end)) / 2);
      const low = points.reduce((a, b) => (b.avg < a.avg ? b : a));
      const high = points.reduce((a, b) => (b.avg > a.avg ? b : a));
      const wanted =
        `${title} chart, ${axis}, from ${when(body.start)} to ${when(body.end)}. ` +
        `The average starts at ${points[0].avg.toFixed(1)} around ${middle(points[0])} and ends at ${points.at(-1).avg.toFixed(1)} around ${middle(points.at(-1))}. ` +
        `It is lowest, ${low.avg.toFixed(1)}, around ${middle(low)}, and highest, ${high.avg.toFixed(1)}, around ${middle(high)}.`;
      assert(label === wanted, `${title}:\n   is:     ${label}\n   wanted: ${wanted}`);
    }
  });

  await check('49 the note under a chart gives the correct total time with no readings', async () => {
    // 00:00 to 06:00 is missing before the first point, 2 h 30 min in the middle, and 1 h at the end.
    const end = T0;
    const start = end - 86_400;
    await showMadeUp('24h', { humidity: [...every(start + 21_600, start + 43_200 - 900, 900, () => 50), ...every(start + 52_200, end - 3600 - 900, 900, () => 60)] }, end);
    const t = flat(await page.text());
    assert(t.includes('No readings for at least 9 h 30 min in total, where the chart is empty.'), t.slice(-400));
    await page.shot('49-long-gaps', { fullPage: true });

    // With no empty bucket there is no total, but short gaps could still be hidden.
    await showMadeUp('24h', { humidity: every(start, end - 900, 900, () => 50) }, end);
    const full = flat(await page.text());
    assert(!full.includes('No readings for') && full.includes('Short gaps may not show.'), full.slice(0, 400));
  });

  await check('50 sixteen plants and every other metric can all be shown', async () => {
    const plants = Object.fromEntries(Array.from({ length: 16 }, (_, i) => [`soil_${i + 1}`, every(T0 - 85_500, T0 - 900, 900, (ts) => (ts / 900) % 100)]));
    const more = every(T0 - 85_500, T0 - 900, 900, (ts) => 20 + ((ts / 900) % 5));
    const body = await showMadeUp('24h', { temp_c: more, humidity: more, iaq: more, ...plants }, T0);
    await page.until(`document.querySelectorAll('[role="img"] svg').length === 19`, 5000, '19 charts');
    for (const { metric } of body.series) await compareChart(body, metric);
  });
}

async function androidCheck() {
  await check('60 the Android version builds with the charts in it (this does not run it on a phone)', async () => {
    const { status, platform, code } = await buildAndroid();
    assert(status === 200 && platform === 'android', `${platform} ${status}: ${code.slice(0, 500)}`);
    for (const part of ['Saved sensor readings', '/api/analytics?range=', 'Short gaps may not show.', 'Look at one time', 'About this data', '/api/alerts/critical?limit=', '/api/alarm/silence', 'Yes, silence the alarm', 'Last known value', 'RNSVGPath', 'RNSVGSvgViewAndroid']) {
      assert(code.includes(part), `missing from the Android build: ${part}`);
    }
    console.log(`      JavaScript for Android: ${(code.length / 1e6).toFixed(1)} MB`);
  });
}

try {
  await startEverything();
  page = await Page.open();
  await page.goto('/');
  await statisticsChecks();
  await loadingChecks();
  await oldAnswerChecks();
  await missingDataChecks();
  await errorChecks();
  await navigationChecks();
  await existingScreenChecks();
  await chartChecks();
  await overviewChecks({
    page, check, assert, flat, format, when, info, point, answer, marked, readChart, compareChart, compareStats, openAnalytics, setMode,
    showMadeUp, waitForAnswer, waitForRequest, near, LABEL, BUCKET, LENGTH, MODES, compareOverview,
  });
  await androidCheck();
  // Last, because these stop the simulator and restart the broker and the demo server.
  if (!only || /[SCRMLGINHT]/.test(process.env.ONLY)) await safetyChecks({ page, check, assert, flat, openAnalytics, waitForAnswer, compareChart, compareStats });
  const problems = [...new Set(page.problems)];
  console.log(problems.length ? `Browser warnings and errors:\n   ${problems.join('\n   ')}` : 'No browser warnings or errors.');
  await page.send('Browser.close').catch(() => {});
} catch (e) {
  results.push(false);
  console.log(`COULD NOT RUN: ${e.stack}`);
} finally {
  await stopEverything();
}
const passed = results.filter(Boolean).length;
console.log(`RESULT: ${passed} passed, ${results.length - passed} failed`);
process.exit(passed === results.length && passed > 0 ? 0 : 1);
