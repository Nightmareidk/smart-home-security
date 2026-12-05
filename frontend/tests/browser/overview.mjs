// The checks for Overview mode and for choosing a time on a chart. Run by analytics.mjs, which shares its helpers.
import { BACKEND, runPython, sleep, url } from './harness.mjs';

// Things the readings alone cannot prove, so the app must never say them.
const UNPROVEN = /mou?ld|damp|watered|watering|thirsty|needs water|too dry|excellent|healthy|unhealthy|dangerous|poor\b|unsafe/i;

export async function overviewChecks(ctx) {
  const { page, check, assert, flat, format, when, info, point, answer, marked, readChart, openAnalytics, setMode } = ctx;
  const { showMadeUp, waitForAnswer, near, LABEL, BUCKET, LENGTH, MODES, compareOverview, compareStats } = ctx;

  // A whole number of 2-hour buckets, so it is also a whole number of smaller ones.
  const T0 = Math.floor(Date.now() / 1000 / 7200) * 7200;
  const every = (from, to, step, value) => {
    const out = [];
    for (let ts = from; ts <= to; ts += step) out.push(point(ts, ...[value(ts)].flat()));
    return out;
  };
  const daily = (value) => every(T0 - 86_400, T0 - 900, 900, value);

  const chooseRange = async (range) => {
    page.lastBody = null;
    await page.click('radio', LABEL[range]);
    return waitForAnswer(range);
  };

  /** Where the tappable part of a chart is, after scrolling to it. */
  const chartArea = (title) =>
    page.eval(`(async () => {
      const e = [...document.querySelectorAll('[aria-label=${JSON.stringify(`Look at one time: ${title}`)}]')].find((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'));
      e.scrollIntoView({ block: 'center' });
      await new Promise((r) => setTimeout(r, 80));
      const b = e.getBoundingClientRect();
      return { left: b.left, top: b.top, width: b.width, height: b.height };
    })()`);

  // The plot has the same 5 px of empty space on each side that compareChart measures from the grid lines.
  const EDGE = 5;
  const bucketAt = (body, x, width) => {
    const ts = body.start + Math.min(Math.max((x - EDGE) / (width - 2 * EDGE), 0), 1) * (body.end - body.start);
    return Math.floor(ts / body.bucket_seconds) * body.bucket_seconds;
  };
  const middleOf = (body, ts, width) => {
    const middle = (Math.max(ts, body.start) + Math.min(ts + body.bucket_seconds, body.end)) / 2;
    return EDGE + ((middle - body.start) / (body.end - body.start)) * (width - 2 * EDGE);
  };

  async function clickChart(title, x) {
    const area = await chartArea(title);
    await page.press({ x: area.left + x, y: area.top + area.height / 3 });
    await page.until(`!!document.querySelector('[aria-label=${JSON.stringify(`Close details: ${title}`)}]')`, 3000, `details for ${title}`);
  }

  /** Reads the details that are open for a chart, and what the chart draws at the chosen time. */
  const readDetails = (title) =>
    page.eval(`(() => {
      const close = document.querySelector('[aria-label=${JSON.stringify(`Close details: ${title}`)}]');
      if (!close) return null;
      const live = close.parentElement.parentElement.querySelector('[aria-live="polite"]');
      const walk = document.createTreeWalker(live, NodeFilter.SHOW_TEXT), out = [];
      while (walk.nextNode()) if (walk.currentNode.textContent.trim()) out.push(walk.currentNode.textContent.trim());
      const svg = [...document.querySelectorAll('[role="img"]')].find((e) => e.getAttribute('aria-label')?.startsWith(${JSON.stringify(`${title} chart,`)}) && e.checkVisibility()).querySelector('svg');
      const n = (e, a) => Number(e.getAttribute(a));
      const full = [...svg.querySelectorAll('line')].filter((e) => e.getAttribute('stroke').toUpperCase() === '#E8F0EE');
      const button = (name) => document.querySelector('[aria-label="' + name + ': ${title}"]').getAttribute('aria-disabled') === 'true';
      return {
        text: out.join(' '), earlierOff: button('Earlier time'), laterOff: button('Later time'),
        lines: full.map((e) => ({ x: n(e, 'x1'), dashed: !!e.getAttribute('stroke-dasharray'), height: n(e, 'y2') - n(e, 'y1') })),
        dot: [...svg.querySelectorAll('circle')].filter((e) => e.getAttribute('stroke')).map((e) => [n(e, 'cx'), n(e, 'cy')]),
        grey: [...svg.querySelectorAll('rect')].length,
        width: n(svg, 'width'), height: n(svg, 'height'),
      };
    })()`);

  function span(from, to, zone) {
    const [a, b] = [when(from, zone), when(to, zone)];
    if (a === b) return a;
    return a.split(', ')[0] === b.split(', ')[0] ? `${a} to ${b.split(', ')[1]}` : `${a} to ${b}`;
  }

  /** Checks the open details, and the mark on the chart, against the server's answer for this exact bucket. */
  async function compareDetails(body, metric, ts) {
    const { title, unit } = info(metric);
    const { points } = body.series.find((s) => s.metric === metric);
    const p = points.find((q) => q.ts === ts);
    const d = await readDetails(title);
    const where = `${title}, bucket ${when(ts)}`;
    assert(d, `${where}: no details are open`);
    const time = span(Math.max(ts, body.start), Math.min(ts + body.bucket_seconds, body.end));
    assert(d.text.startsWith(`${time} `), `${where}: the time should be "${time}", but it says "${d.text}"`);
    assert(d.lines.length === 1 && d.lines[0].height === d.height, `${where}: expected one line down the whole chart`);
    near(d.lines[0].x, middleOf(body, ts, d.width), 0.02, `${where}: the line`);
    if (p) {
      const v = (n) => `${n.toFixed(1)} ${unit}`;
      const values = `Average ${v(p.avg)} Min ${v(p.min)} Max ${v(p.max)}`;
      const from = p.count === 1 ? 'From 1 saved reading.' : `From ${p.count.toLocaleString('en-US')} readings saved in this time. The average is not one exact measurement.`;
      assert(d.text === `${time} ${values} ${from}`, `${where}:\n   says:   ${d.text}\n   wanted: ${time} ${values} ${from}`);
      assert(!d.lines[0].dashed && d.grey === 0 && d.dot.length === 1, `${where}: wrong mark: ${JSON.stringify(d)}`);
      near(d.dot[0][0], d.lines[0].x, 0.001, `${where}: the dot is not on the line`);
      // The dot must be at the average. Work out the scale from the chart's own labels and grid lines.
      const c = await readChart(title);
      const labels = c.texts.filter((t) => t.right <= 0 && /^-?\d/.test(t.text)).sort((a, b) => b.y - a.y);
      const lines = [...c.across].sort((a, b) => b - a);
      const [low, high] = [parseFloat(labels[0].text), parseFloat(labels.at(-1).text)];
      near(low + ((lines[0] - d.dot[0][1]) / (lines[0] - lines.at(-1))) * (high - low), p.avg, 0.001 * (high - low), `${where}: height of the dot`);
    } else {
      assert(d.text.startsWith(`${time} No saved readings in this time.`), `${where}: ${d.text}`);
      assert(!/Average|Min|Max|\d\.\d/.test(d.text.slice(time.length)), `${where}: values are shown for a time with no readings: ${d.text}`);
      assert(d.lines[0].dashed && d.grey === 1 && d.dot.length === 0, `${where}: wrong mark for missing readings: ${JSON.stringify(d)}`);
    }
    return d;
  }

  /** Checks a simple chart: every point is drawn, nothing crosses a gap, and it has fewer labels than a detailed one. */
  async function compareSimpleChart(body, metric, zone) {
    const { title } = info(metric);
    const { points } = body.series.find((s) => s.metric === metric);
    const c = await readChart(title);
    if (points.length === 0) {
      assert(c === null, `${title}: there is a chart with no data`);
      return null;
    }
    assert(c, `${title}: there is no chart`);
    assert(!c.texts.some((t) => /Average|Min to max/.test(t.text)), `${title}: a simple chart should not have a key`);
    const each = { '°C': '°C', '%': '%', '/ 100': '' }[info(metric).unit];

    const values = c.texts.filter((t) => t.right <= 0 && /^-?\d/.test(t.text)).sort((a, b) => b.y - a.y);
    const across = [...c.across].sort((a, b) => b - a);
    assert(values.length === across.length && values.length >= 2 && values.length <= 3, `${title}: ${values.length} value labels, ${across.length} lines`);
    values.forEach((t, i) => {
      near(t.y, across[i], 1.5, `${title}: position of ${t.text}`);
      assert(/^-?\d+(\.\d)?/.exec(t.text)[0] + each === t.text, `${title}: "${t.text}" should end with "${each}"`);
    });
    if (metric !== 'temp_c') assert(values.map((t) => parseFloat(t.text)).join() === '0,50,100', `${title}: scale ${values.map((t) => t.text)}`);
    const [low, high] = [parseFloat(values[0].text), parseFloat(values.at(-1).text)];
    const [bottom, top] = [across[0], across.at(-1)];
    const valueAt = (y) => low + ((bottom - y) / (bottom - top)) * (high - low);
    near(c.height - bottom, EDGE, 0.01, `${title}: the empty space inside the plot`);
    if (metric === 'temp_c') assert(low < Math.min(...points.map((p) => p.min)) && high > Math.max(...points.map((p) => p.max)), `${title}: the scale is too small`);

    const times = c.texts.filter((t) => t.top > bottom).sort((a, b) => a.x - b.x);
    const marks = [...c.down].sort((a, b) => a - b);
    assert(times.length === marks.length && times.length >= 2 && times.length <= 7, `${title}: ${times.length} time labels`);
    times.forEach((t, i) => {
      near(t.x, marks[i], 1.5, `${title}: position of ${t.text}`);
      const ts = Math.round((body.start + ((marks[i] - EDGE) / (c.width - 2 * EDGE)) * (body.end - body.start)) / 60) * 60;
      const clock = format(ts, { hour: '2-digit', minute: '2-digit' }, zone).replace('24:', '00:');
      const date = format(ts, { day: 'numeric', month: 'short' }, zone);
      assert(t.text === (body.range === '7d' || (body.range === '24h' && clock === '00:00') ? date : clock), `${title}: "${t.text}" is at ${date}, ${clock}`);
      if (i > 0) assert(t.left > times[i - 1].right + 10, `${title}: "${times[i - 1].text}" and "${t.text}" are too close`);
    });

    const runs = [];
    for (const p of points) {
      if (runs.at(-1)?.at(-1).ts + body.bucket_seconds === p.ts) runs.at(-1).push(p);
      else runs.push([p]);
    }
    const long = runs.filter((r) => r.length > 1);
    const single = runs.filter((r) => r.length === 1);
    const shaded = metric === 'temp_c' ? 0 : long.length;
    assert(c.moves.every((n) => n === 1), `${title}: one path jumps over a gap`);
    assert(c.lines.length === long.length && c.dots.length === single.length && c.bands.length === shaded,
      `${title}: ${c.lines.length} lines, ${c.dots.length} dots, ${c.bands.length} shaded areas for ${long.length} runs and ${single.length} single points`);
    const within = (0.011 / (bottom - top)) * (high - low) + 1e-6;
    long.forEach((run, r) => {
      assert(c.lines[r].length === run.length, `${title}: a line has ${c.lines[r].length} of ${run.length} points`);
      run.forEach((p, i) => {
        near(c.lines[r][i][0], middleOf(body, p.ts, c.width), 0.011, `${title}: time of ${when(p.ts)}`);
        near(valueAt(c.lines[r][i][1]), p.avg, within, `${title}: average at ${when(p.ts)}`);
        if (shaded) assert(c.bands[r][i].join() === c.lines[r][i].join(), `${title}: the shading does not follow the line`);
      });
      if (shaded) {
        assert(c.bands[r].length === run.length + 2 && c.bands[r].slice(-2).every(([, y]) => Math.abs(y - bottom) < 0.011), `${title}: the shading does not end at zero`);
      }
    });
    single.forEach((run, i) => {
      near(c.dots[i][0], middleOf(body, run[0].ts, c.width), 0.011, `${title}: time of the dot`);
      near(valueAt(c.dots[i][1]), run[0].avg, within, `${title}: value of the dot`);
    });
    return { checked: points.length, gaps: runs.length - 1, values: values.length, times: times.length, chart: c };
  }

  // ---- the two modes -----------------------------------------------------------------------------

  await check('70 Overview is selected first, from Home and when opened directly', async () => {
    const tabs = () =>
      page.eval(`[...document.querySelectorAll('[role="tablist"][aria-label="Analytics view"] [role="tab"]')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]')).map((e) => e.getAttribute('aria-label') + '=' + e.getAttribute('aria-selected')).join()`);
    await page.configure(url('demo'));
    await page.goto('/');
    await page.untilText('Connected', 20_000);
    page.lastBody = null;
    await page.click('button', 'Analytics');
    await compareOverview(await waitForAnswer('24h'));
    assert((await tabs()) === 'Overview=true,Detailed=false', await tabs());
    page.lastBody = null;
    await page.goto('/analytics');
    await waitForAnswer('24h');
    assert((await tabs()) === 'Overview=true,Detailed=false', await tabs());
    await setMode('Detailed');
    assert((await tabs()) === 'Overview=false,Detailed=true', await tabs());
  });

  await check('71 switching modes sends no request, and both modes show the same answer, in every range', async () => {
    await openAnalytics('demo', { mode: 'Overview' });
    let body = await waitForAnswer('24h');
    for (const range of ['24h', '1h', '7d']) {
      if (range !== '24h') body = await chooseRange(range);
      const before = page.requests.length;
      for (let i = 0; i < 3; i++) {
        await setMode('Detailed');
        compareStats(await page.text(), body);
        await setMode('Overview');
        await compareOverview(body);
      }
      await sleep(500);
      assert(page.requests.length === before, `${range}: ${page.requests.length - before} extra request(s)`);
    }
    // The mode also stays the same when the range changes.
    await setMode('Detailed');
    const hour = await chooseRange('1h');
    compareStats(await page.text(), hour);
  });

  // ---- what Overview says ---------------------------------------------------------------------------

  for (const range of ['1h', '24h', '7d']) {
    await check(`72 Overview ${range}: every card, sentence and chart point matches the server`, async () => {
      await openAnalytics('demo', { mode: 'Overview' });
      let body = await waitForAnswer('24h');
      if (range !== '24h') body = await chooseRange(range);
      const t = await compareOverview(body);
      let checked = 0;
      for (const { metric } of body.series) {
        const r = await compareSimpleChart(body, metric);
        assert(r.gaps >= 1, `${metric}: the demo data has a gap, but the line does not break`);
        checked += r.checked;
      }
      assert(t.split('Some sensor readings are missing during this period.').length === 6, 'all five cards should say that readings are missing');
      assert(t.includes('Short gaps may not show.'), 'the warning about short gaps is missing');
      assert(!UNPROVEN.test(t), `an unproven claim: ${UNPROVEN.exec(t)?.[0]}`);
      console.log(`      ${checked} averages matched. Temperature: ${/Temperature ranged[^.]*\.\d[^.]*\.\d[^.]*\./.exec(t)?.[0]}`);
      console.log(`      Humidity: ${/Highest [\d.]+ % (Humidity .*?\.)(?= Some| Air)/.exec(t)?.[1]}`);
      await page.shot(`72-overview-${range}`, { fullPage: true });
      if (range === '24h') await page.shot('72-overview-phone');
    });
  }

  await check('73 Overview partly filled: only real data has numbers and charts, and a real 0 is kept', async () => {
    await openAnalytics('partial', { mode: 'Overview' });
    const body = await waitForAnswer('24h');
    const t = await compareOverview(body);
    for (const { metric } of body.series) await compareSimpleChart(body, metric);
    assert(t.includes('Humidity No readings in this period.') && t.includes('Lowest 0.0 %'), t);
    await page.shot('73-overview-partly-filled', { fullPage: true });
  });

  await check('74 Overview zeros, flat lines, single readings, tiny changes and lone dots are described correctly', async () => {
    const at = T0 - 43_200;
    const cases = [
      { humidity: daily(() => 0), soil_1: daily(() => 0), iaq: daily(() => 0), temp_c: daily(() => 0) },
      { humidity: daily(() => 60), temp_c: daily(() => 24), iaq: daily(() => 85), soil_1: daily(() => 100) },
      { humidity: [point(at, 55)], temp_c: [point(at, -3.5)], iaq: [point(at, 0)], soil_1: [point(at, 40)] },
      { humidity: daily((ts) => [50, 49.97, 50.04 - (ts % 1800 ? 0.02 : 0)]), temp_c: daily(() => [24, 23.96, 24.04]) },
      { humidity: [{ ...point(at, 50, 40, 60), count: 9 }], soil_1: [point(at, 20), point(at + 7200, 30), point(at + 18_000, 30)] },
    ];
    for (const metrics of cases) {
      const body = await showMadeUp('24h', metrics, T0, 'Overview');
      const t = await compareOverview(body);
      for (const { metric } of body.series) await compareSimpleChart(body, metric);
      assert(!UNPROVEN.test(t) && !/NaN|undefined|null|-0\.0/.test(t), t);
    }
  });

  await check('75 Overview works with no plants, one plant and sixteen plants', async () => {
    const soil = (n) => daily((ts) => [30 + ((ts / 900 + n) % 40), 20 + n, 90 - n]);
    for (const count of [0, 1, 16]) {
      const plants = Object.fromEntries(Array.from({ length: count }, (_, i) => [`soil_${i + 1}`, soil(i)]));
      const body = await showMadeUp('24h', { temp_c: daily((ts) => 20 + ((ts / 900) % 5)), ...plants }, T0, 'Overview');
      const t = await compareOverview(body);
      assert(t.includes('Plants No plant readings in this period.') === (count === 0), `${count} plants: ${t.slice(-300)}`);
      for (const { metric } of body.series) await compareSimpleChart(body, metric);
    }
  });

  await check('76 air quality: the bar shows the average, says which end is better, and gives no rating', async () => {
    for (const score of [0, 37.5, 100]) {
      await showMadeUp('24h', { iaq: daily(() => score) }, T0, 'Overview');
      const bar = await page.eval(`(() => {
        const e = [...document.querySelectorAll('[role="img"]')].find((e) => e.getAttribute('aria-label').startsWith('Average score'));
        const track = e.firstElementChild, fill = track.firstElementChild;
        return { label: e.getAttribute('aria-label'), part: fill.getBoundingClientRect().width / track.getBoundingClientRect().width };
      })()`);
      assert(bar.label === `Average score ${score.toFixed(1)} out of 100. Higher means better air quality.`, bar.label);
      near(bar.part, score / 100, 0.01, 'the filled part of the bar');
      const t = flat(await page.text());
      assert(t.includes('0 Higher means better air quality 100'), t);
      assert(!UNPROVEN.test(t), `a rating: ${UNPROVEN.exec(t)?.[0]}`);
    }
  });

  await check('77 simple charts have fewer labels and lines than detailed ones, but the same scale and points', async () => {
    const body = await showMadeUp('24h', { temp_c: daily((ts) => 20 + ((ts / 900) % 7)), humidity: daily((ts) => 40 + ((ts / 900) % 30)) }, T0, 'Overview');
    for (const metric of ['temp_c', 'humidity']) {
      await setMode('Overview');
      const simple = (await compareSimpleChart(body, metric)).chart;
      await setMode('Detailed');
      const detailed = (await ctx.compareChart(body, metric)).chart;
      const top = (c) => c.texts.filter((x) => x.right <= 0 && /^-?\d/.test(x.text)).map((x) => parseFloat(x.text)).sort((a, b) => a - b);
      assert(top(simple)[0] === top(detailed)[0] && top(simple).at(-1) === top(detailed).at(-1), `${metric}: the scales differ`);
      assert(simple.across.length < detailed.across.length && simple.down.length < detailed.down.length, `${metric}: the simple chart is not simpler`);
      assert(simple.height < detailed.height && simple.lines[0].length === detailed.lines[0].length, `${metric}: wrong size or points`);
    }
  });

  // ---- choosing a time ----------------------------------------------------------------------------------

  for (const mode of MODES) {
    await check(`80 ${mode}: clicking anywhere on a chart shows the exact bucket there, in every range`, async () => {
      await openAnalytics('demo', { mode });
      let body = await waitForAnswer('24h');
      const seen = { data: 0, missing: 0 };
      for (const range of ['24h', '1h', '7d']) {
        if (range !== '24h') body = await chooseRange(range);
        for (const { metric, points } of body.series) {
          const { title } = info(metric);
          const { width } = await chartArea(title);
          for (let i = 0; i <= 8; i++) {
            const x = Math.round((width * i) / 8) + (i === 0 ? 1 : i === 8 ? -1 : 0);
            await clickChart(title, x);
            const ts = bucketAt(body, x, width);
            await compareDetails(body, metric, ts);
            seen[points.some((p) => p.ts === ts) ? 'data' : 'missing']++;
          }
        }
      }
      console.log(`      ${seen.data} clicks on data and ${seen.missing} on missing time all matched`);
      assert(seen.data > 100, 'too few clicks were on data');
    });
  }

  await check('81 clicking a gap says nothing was saved, gives the whole gap, and never shows nearby values', async () => {
    const from = T0 - 60_300;
    const to = T0 - 30_600;
    const body = await showMadeUp('24h', { humidity: daily((ts) => [50 + ((ts / 900) % 9), 40, 70]).filter((p) => p.ts < from || p.ts >= to) }, T0, 'Overview');
    const { width } = await chartArea('Humidity');
    // Just inside each end of the gap, and in the middle.
    for (const ts of [from, (from + to) / 2 - (((from + to) / 2) % 900), to - 900]) {
      const x = Math.round(middleOf(body, ts, width));
      const bucket = bucketAt(body, x, width);
      assert(bucket >= from && bucket < to, 'this click should be in the gap');
      await clickChart('Humidity', x);
      const d = await compareDetails(body, 'humidity', bucket);
      assert(d.text.endsWith(`It is part of a longer gap: ${span(from, to)}.`), d.text);
    }
    await page.shot('81-chosen-gap-overview');
    await setMode('Detailed');
    await clickChart('Humidity', Math.round(middleOf(body, (from + to) / 2, (await chartArea('Humidity')).width)));
    await page.shot('81-chosen-gap-detailed');
  });

  await check('82 Earlier and Later visit every point, stop once at each gap, and turn off at the ends', async () => {
    const at = (i) => T0 - 86_400 + i * 900;
    const have = [2, 3, 4, 8, 40, 41];
    const body = await showMadeUp('24h', { temp_c: have.map((i) => point(at(i), 20 + i / 10, 19, 26)) }, T0, 'Overview');
    const { width } = await chartArea('Temperature');
    await clickChart('Temperature', Math.round(middleOf(body, at(2), width)));
    // A chart this narrow can round a click to the next bucket, so start from a known place.
    for (let i = 0; i < 12 && !(await readDetails('Temperature')).earlierOff; i++) await page.click('button', 'Earlier time: Temperature');
    const walk = async (name, off) => {
      const visited = [];
      for (let i = 0; i < 30; i++) {
        const d = await readDetails('Temperature');
        const near1 = (ts) => Math.abs(d.lines[0].x - middleOf(body, ts, d.width)) < 0.02;
        const found = Array.from({ length: 97 }, (_, n) => n).find((n) => near1(at(n)));
        await compareDetails(body, 'temp_c', at(found));
        visited.push(found);
        if (d[off]) return visited;
        await page.click('button', `${name}: Temperature`);
      }
      throw new Error(`did not reach the end: ${visited}`);
    };
    const later = await walk('Later time', 'laterOff');
    assert(later.join() === '1,2,3,4,5,8,9,40,41,42', `Later went to ${later}`);
    const earlier = await walk('Earlier time', 'earlierOff');
    assert(earlier.join() === '42,41,40,39,8,7,4,3,2,1', `Earlier went to ${earlier}`);
    await page.click('button', 'Close details: Temperature');
    await page.until(`!document.querySelector('[aria-label="Close details: Temperature"]')`);
    assert(!(await page.eval(`document.querySelector('svg circle[stroke]')`)), 'the mark is still on the chart');
  });

  await check('83 a lone dot can be clicked, and just past it says nothing was saved', async () => {
    const ts = T0 - 43_200;
    const body = await showMadeUp('24h', { temp_c: [{ ...point(ts, 22, 20, 25), count: 42 }] }, T0, 'Overview');
    const { width } = await chartArea('Temperature');
    const dot = middleOf(body, ts, width);
    for (const away of [-5, 0, 5]) {
      await clickChart('Temperature', Math.round(dot + away));
      await compareDetails(body, 'temp_c', ts);
    }
    const past = Math.round(dot + 14);
    await clickChart('Temperature', past);
    await compareDetails(body, 'temp_c', bucketAt(body, past, width));
  });

  await check('84 a partial bucket gives only the part of its time that is in the period', async () => {
    for (const [range, offset] of [['1h', 25], ['24h', 500], ['7d', 3000]]) {
      const end = T0 - 7200 + offset;
      const first = Math.floor((end - LENGTH[range]) / BUCKET[range]) * BUCKET[range];
      const last = Math.floor(end / BUCKET[range]) * BUCKET[range];
      const body = await showMadeUp(range, { humidity: every(first, last, BUCKET[range], () => [50, 40, 60]) }, end, 'Overview');
      const { width } = await chartArea('Humidity');
      await clickChart('Humidity', 0);
      await compareDetails(body, 'humidity', first);
      await clickChart('Humidity', width - 1);
      await compareDetails(body, 'humidity', last);
    }
  });

  for (const mode of MODES) {
    await check(`85 ${mode}: a chosen time is cleared by a new range, a refresh or new data, and is never shown with the wrong data`, async () => {
      let temperature = 24.4;
      page.handler = ({ range }) => marked(range, range === '7d' ? 77.7 : temperature);
      const open = () => page.eval(`document.querySelectorAll('[aria-label^="Close details"], svg circle[stroke], svg rect[fill-opacity]').length`);
      await openAnalytics('demo', { mode });
      await page.untilText('24.4');
      const choose = async () => {
        const { width } = await chartArea('Temperature');
        await clickChart('Temperature', width - 3);
        assert((await open()) > 0, 'nothing was chosen');
      };

      // Looks after every change to the page. Details for old data must never be open with any of these numbers.
      const watch = (...numbers) =>
        page.eval(`(() => {
          window.__wrong = []; window.__updates = 0;
          window.__watch = new MutationObserver(() => {
            window.__updates++;
            const text = document.querySelector('#root').textContent;
            if (document.querySelector('[aria-label^="Close details"], svg circle[stroke]')) for (const n of ${JSON.stringify(numbers)}) if (text.includes(n)) window.__wrong.push(n);
          });
          window.__watch.observe(document.querySelector('#root'), { subtree: true, childList: true, characterData: true, attributes: true });
        })()`);
      const stopWatching = async (when) => {
        const r = await page.eval('(window.__watch.disconnect(), { wrong: window.__wrong, updates: window.__updates })');
        assert(r.updates > 0 && r.wrong.length === 0, `${when}: details were open with new data: ${JSON.stringify(r)}`);
      };

      await choose();
      temperature = 25.5;
      await watch('25.5');
      await page.click('button', 'Refresh');
      await page.untilText('25.5');
      await stopWatching('refresh');
      assert((await open()) === 0, 'still chosen after a refresh');

      await choose();
      temperature = 26.6;
      await watch('77.7', '26.6');
      await page.click('radio', '7 days');
      await page.untilText('77.7');
      assert((await open()) === 0, 'still chosen after changing the range');
      await page.click('radio', '24 hours');
      await page.untilText('26.6');
      await stopWatching('new range');
      assert((await open()) === 0, 'an old choice came back');

      await choose();
      await setMode(mode === 'Overview' ? 'Detailed' : 'Overview');
      assert((await open()) === 0, 'still chosen in the other mode');
    });
  }

  await check('86 a chosen time stays when a refresh fails, because the data has not changed', async () => {
    page.handler = () => marked('24h', 24.4);
    await openAnalytics('demo', { mode: 'Overview' });
    await page.untilText('24.4');
    await clickChart('Temperature', (await chartArea('Temperature')).width - 3);
    const before = (await readDetails('Temperature')).text;
    page.handler = () => ({ status: 500, body: {} });
    await page.click('button', 'Refresh');
    await page.untilText('Could not update');
    assert((await readDetails('Temperature'))?.text === before, 'the details changed or closed');
  });

  await check('87 choosing a time on one chart does not change the others', async () => {
    await showMadeUp('24h', { temp_c: daily(() => 20), humidity: daily(() => 50) }, T0, 'Detailed');
    await clickChart('Temperature', 100);
    assert((await readDetails('Humidity')) === null, 'Humidity also opened');
    await clickChart('Humidity', 200);
    assert((await readDetails('Temperature')) !== null, 'Temperature closed');
  });

  await check('88 touch: a tap chooses a time, but dragging on a chart scrolls the page and chooses nothing', async () => {
    const body = await showMadeUp('24h', { temp_c: daily((ts) => 20 + ((ts / 900) % 5)), humidity: daily(() => 50), iaq: daily(() => 80) }, T0, 'Overview');
    const scrolled = () => page.eval(`Math.max(...[...document.querySelectorAll('#root *')].map((e) => e.scrollTop))`);
    await page.touch(true);
    try {
      let area = await chartArea('Humidity');
      const start = { x: area.left + area.width / 2, y: area.top + area.height / 2 };
      const before = await scrolled();
      await page.drag(start, { x: start.x, y: start.y - 250 });
      const after = await scrolled();
      assert(after > before + 100, `the page moved from ${before} to ${after}`);
      assert(!(await page.eval(`document.querySelector('[aria-label^="Close details"]')`)), 'dragging chose a time');

      area = await chartArea('Humidity');
      const x = Math.round(area.width / 3);
      await page.tap({ x: area.left + x, y: area.top + area.height / 2 });
      await page.until(`!!document.querySelector('[aria-label="Close details: Humidity"]')`, 3000, 'the tap to choose a time');
      await compareDetails(body, 'humidity', bucketAt(body, x, area.width));
    } finally {
      await page.touch(false);
    }
  });

  await check('89 keyboard: Tab reaches a chart, Enter opens the latest readings, and the buttons work', async () => {
    const body = await showMadeUp('24h', { temp_c: daily((ts) => 20 + ((ts / 900) % 5)).slice(0, -10) }, T0, 'Overview');
    const focused = () => page.eval(`document.activeElement.getAttribute('aria-label')`);
    const tabTo = async (name) => {
      for (let i = 0; i < 40 && (await focused()) !== name; i++) await page.key('Tab');
      assert((await focused()) === name, `Tab did not reach "${name}", only "${await focused()}"`);
    };
    await page.eval(`document.activeElement.blur()`);
    await tabTo('Look at one time: Temperature');
    const ring = await page.eval(`(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle + ' ' + s.outlineWidth; })()`);
    assert(!ring.startsWith('none') && !ring.endsWith(' 0px'), `there is no visible focus: ${ring}`);
    await page.key('Enter');
    await page.until(`!!document.querySelector('[aria-label="Close details: Temperature"]')`, 3000, 'Enter to open the details');
    const last = body.series[0].points.at(-1).ts;
    await compareDetails(body, 'temp_c', last);
    await tabTo('Earlier time: Temperature');
    await page.key('Enter');
    await sleep(200);
    await compareDetails(body, 'temp_c', last - 900);
    await tabTo('Close details: Temperature');
    await page.key('Enter');
    await page.until(`!document.querySelector('[aria-label="Close details: Temperature"]')`, 3000, 'the details to close');
  });

  // ---- missing data -------------------------------------------------------------------------------------------

  await check('90 missing data: plain words first, and the details give every gap and both warnings', async () => {
    const gaps = [[4, 8], [12, 13], [20, 24], [30, 31], [40, 44], [50, 52], [60, 61]].map(([a, b]) => [T0 - 86_400 + a * 900, T0 - 86_400 + b * 900]);
    const missing = gaps.reduce((sum, [a, b]) => sum + b - a, 0) / 60;
    const total = `${Math.floor(missing / 60)} h${missing % 60 ? ` ${missing % 60} min` : ''}`;
    await showMadeUp('24h', { humidity: daily(() => [50, 40, 60]).filter((p) => !gaps.some(([a, b]) => p.ts >= a && p.ts < b)) }, T0, 'Overview');
    const toggle = `[...document.querySelectorAll('[aria-label$="missing times: Humidity"]')].find((e) => e.checkVisibility())`;
    for (const mode of MODES) {
      await setMode(mode);
      let t = flat(await page.text());
      const plain = 'Some sensor readings are missing during this period.';
      const exact = `No readings for at least ${total} in total, where the chart is empty.`;
      assert(t.includes(mode === 'Overview' ? plain : exact) && !t.includes(mode === 'Overview' ? exact : plain), `${mode}: ${t}`);
      assert((await page.eval(`${toggle}.getAttribute('aria-expanded')`)) === 'false', 'it should start closed');
      await page.click('button', 'Show missing times: Humidity');
      await page.untilText('And 2 more.');
      t = flat(await page.text());
      assert((await page.eval(`${toggle}.getAttribute('aria-expanded')`)) === 'true', 'it should be open');
      assert(t.includes(exact) && gaps.slice(0, 5).every(([a, b]) => t.includes(span(a, b))), `${mode}: ${t}`);
      assert(t.includes('so each gap may be longer than this, and shorter gaps may not show.') && t.includes('Short gaps may not show.'), `${mode}: ${t}`);
      if (mode === 'Overview') await page.shot('90-missing-details-overview');
      await page.click('button', 'Hide missing times: Humidity');
      await page.until(`!document.querySelector('#root').textContent.includes('And 2 more.')`);
    }
    // With no visible gap there is nothing to open, but the warning about short gaps is still there.
    await showMadeUp('24h', { humidity: daily(() => 50) }, T0, 'Overview');
    const t = flat(await page.text());
    assert(!t.includes('missing during') && t.includes('Short gaps may not show.'), t);
  });

  await check('91 Detailed explains how to read the data', async () => {
    await openAnalytics('demo');
    await waitForAnswer('24h');
    const t = flat(await page.text());
    for (const wanted of ['About this data', 'Every saved reading counts equally', 'does not save every sensor message', 'never replaced with zero', 'when the server got the message']) {
      assert(t.includes(wanted), `missing: "${wanted}"`);
    }
  });

  // ---- layout and accessibility ----------------------------------------------------------------------------------

  for (const mode of MODES) {
    await check(`92 ${mode}: fits at 320, 360, 390, 768 and 1280 px, with the longest values and details open`, async () => {
      const columns = mode === 'Overview' ? { 320: 1, 360: 1, 390: 1, 768: 2, 1280: 3 } : { 320: 1, 360: 1, 390: 1, 768: 1, 1280: 2 };
      try {
        for (const width of [320, 360, 390, 768, 1280]) {
          await page.size(width, 844);
          for (const range of ['1h', '24h', '7d']) {
            const bucket = BUCKET[range];
            const end = T0 + 4000;
            const last = Math.floor(end / bucket) * bucket;
            const points = every(last - LENGTH[range] + bucket, last, bucket, (ts) => [100 - ((ts / bucket) % 3) / 100, 0, 100])
              .filter((_, i) => i < 20 || i > 30)
              .map((p) => ({ ...p, count: 8640 }));
            const cold = points.map((p) => ({ ...p, avg: -38.8, min: -40, max: 85 }));
            const body = await showMadeUp(range, { temp_c: cold, humidity: points, iaq: points, soil_99: points }, end, mode);
            if (mode === 'Overview') {
              await compareOverview(body);
              for (const { metric } of body.series) await compareSimpleChart(body, metric);
            }
            const area = await chartArea('Humidity');
            await clickChart('Humidity', area.width / 2);
            await page.click('button', 'Show missing times: Humidity');
            const r = await page.eval(`(() => {
              const visible = [...document.querySelectorAll('#root *')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'));
              const texts = visible.filter((e) => e.childElementCount === 0 && e.textContent.trim());
              const boxes = texts.map((e) => { const r = document.createRange(); r.selectNodeContents(e); const b = r.getBoundingClientRect(); return { text: e.textContent.trim().slice(0, 40), left: b.left, right: b.right }; });
              const small = visible.filter((e) => e.matches('[role="button"], [role="tab"], [role="radio"]')).map((e) => { const b = e.getBoundingClientRect(); return { name: e.getAttribute('aria-label'), w: b.width, h: b.height }; }).filter((b) => b.h < 47.5 || b.w < 47.5);
              const cards = new Set(visible.filter((e) => e.matches('[aria-label^="Look at one time"]')).map((e) => Math.round(e.getBoundingClientRect().left)));
              return { page: document.scrollingElement.scrollWidth, out: boxes.filter((b) => b.left < -1 || b.right > innerWidth + 1).map((b) => b.text), small, columns: cards.size };
            })()`);
            const at = `${width} px, ${range}`;
            assert(r.page <= width && r.out.length === 0, `${at}: off the screen: ${JSON.stringify(r)}`);
            assert(r.small.length === 0, `${at}: too small to tap easily: ${JSON.stringify(r.small)}`);
            assert(r.columns === columns[width], `${at}: ${r.columns} columns instead of ${columns[width]}`);
          }
        }
      } finally {
        await page.size(390, 844);
      }
    });
  }

  await check('93 accessibility: every control has its own name, cards have headings, and icons are hidden', async () => {
    for (const mode of MODES) {
      await openAnalytics('demo', { mode });
      const body = await waitForAnswer('24h');
      for (const { metric } of body.series) await clickChart(info(metric).title, 60);
      const r = await page.eval(`(() => {
        const visible = [...document.querySelectorAll('#root *')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]'));
        const names = visible.filter((e) => e.matches('[role="button"], [role="tab"], [role="radio"]')).map((e) => e.getAttribute('aria-label'));
        return {
          unnamed: names.filter((n) => !n).length, repeated: names.filter((n, i) => names.indexOf(n) !== i),
          headings: visible.filter((e) => e.matches('[role="heading"], h1, h2, h3')).map((e) => e.textContent.trim()),
          images: visible.filter((e) => e.matches('[role="img"]') && !e.getAttribute('aria-label')).length,
          icons: visible.filter((e) => e.childElementCount === 0 && /^[\\uE000-\\uF8FF]|^[\\u{F0000}-\\u{FFFFF}]/u.test(e.textContent) && !e.closest('[role="button"]')).length,
          live: visible.filter((e) => e.getAttribute('aria-live') === 'polite').length,
        };
      })()`);
      assert(r.unnamed === 0 && r.repeated.length === 0 && r.images === 0 && r.icons === 0, `${mode}: ${JSON.stringify(r)}`);
      const wanted = mode === 'Overview' ? ['Analytics', 'Temperature', 'Humidity', 'Air quality', 'Plant 1', 'Plant 2'] : ['Analytics', ...body.series.map((s) => info(s.metric).title), 'About this data'];
      assert(wanted.every((h) => r.headings.includes(h)), `${mode}: headings ${r.headings}`);
      assert(r.live >= 5, `${mode}: the details should be announced`);
    }
  });

  await check('94 times in sentences and details use the device time zone', async () => {
    const end = Date.parse('2026-11-01T06:00:00Z') / 1000 + 50_000;
    try {
      for (const zone of ['Asia/Kolkata', 'America/New_York']) {
        await page.timeZone(zone);
        const last = Math.floor(end / 900) * 900;
        const points = every(last - 72_000, last - 900, 900, (ts) => [50, 49 - ((ts - last) / -900) / 10, 51 + ((ts / 900) % 80) / 10]);
        const made = answer('24h', { humidity: points }, end);
        page.handler = () => made;
        await openAnalytics('demo', { mode: 'Overview' });
        await page.untilText(when(end, zone));
        await page.until(`!!document.querySelector('[aria-label="Look at one time: Humidity"]')`);
        await compareOverview(made.body, zone);
        await compareSimpleChart(made.body, 'humidity', zone);
        const { width } = await chartArea('Humidity');
        const x = Math.round(width / 2);
        await clickChart('Humidity', x);
        const ts = bucketAt(made.body, x, width);
        const d = await readDetails('Humidity');
        assert(d.text.startsWith(`${span(ts, ts + 900, zone)} `), `${zone}: ${d.text}`);
      }
    } finally {
      await page.timeZone('');
    }
  });

  await check('96 on a phone, Overview needs less scrolling than Detailed and than the first design', async () => {
    // A sentence with two dates can need one more line, so the height depends on the time of day. This always uses the
    // minute and time zone in which the first design was measured. The answer comes from the real analytics code and the
    // usual fake readings (seed_history.py): only "now" is fixed.
    const [end, zone] = [Date.parse('2026-11-29T20:21:00Z') / 1000, 'Europe/Istanbul'];
    const code = `import json, sys
from pathlib import Path
backend, end = Path(sys.argv[1]), float(sys.argv[2])
sys.path[:0] = [str(backend), str(backend / 'tools')]
from app import analytics
from app.db import Database
from seed_history import readings
db = Database(':memory:')
rows = (row for row in readings(end, 8, 2, 10, True) if row[0] >= end - 90000)
db._conn.executemany('INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)', rows)
print(json.dumps(analytics.build(db, '24h', end)))`;
    const body = JSON.parse(runPython(['-c', code, BACKEND, String(end)]));
    assert(body.series.length === 5 && body.series.every((s) => s.points.length > 80), 'this compares pages with five sensors');
    page.handler = () => ({ status: 200, body });
    const height = async (mode) => {
      await openAnalytics('demo', { mode });
      await page.untilText(when(end, zone));
      await page.until(`document.querySelectorAll('[role="img"] svg').length === 5`, 5000, '5 charts');
      return page.eval(`Math.max(...[...document.querySelectorAll('#root *')].filter((e) => e.checkVisibility() && !e.closest('[aria-hidden="true"], [inert]')).map((e) => e.scrollHeight))`);
    };
    try {
      await page.timeZone(zone);
      const [overview, detailed] = [await height('Overview'), await height('Detailed')];
      console.log(`      at 390 px wide: Overview ${overview} px, Detailed ${detailed} px, first design (Stage 1.4) 2259 px`);
      assert(overview < 2259 * 0.9 && overview < detailed, `Overview is ${overview} px`);
    } finally {
      await page.timeZone('');
    }
  });

  // ---- pictures ------------------------------------------------------------------------------------------------------

  await check('95 pictures of both modes, with a time chosen, at phone and desktop sizes', async () => {
    try {
      for (const [name, width, height] of [['phone', 390, 844], ['desktop', 1280, 900]]) {
        await page.size(width, height);
        for (const mode of MODES) {
          await openAnalytics('demo', { mode });
          const body = await waitForAnswer('24h');
          await page.shot(`95-${mode.toLowerCase()}-${name}`, { fullPage: true });
          const { width: plot } = await chartArea('Temperature');
          const x = Math.round(plot * 0.4);
          await clickChart('Temperature', x);
          await compareDetails(body, 'temp_c', bucketAt(body, x, plot));
          await page.shot(`95-${mode.toLowerCase()}-${name}-chosen`);
        }
      }
    } finally {
      await page.size(390, 844);
    }
  });
}
