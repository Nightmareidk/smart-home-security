// The alert lists: loading, live changes, pages and failures. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { addCritical, addRecent, criticalToShow, loadCritical, LiveList, markSeen, NO_CRITICAL, otherAlerts, removeCritical, shouldReload } from '../src/lib/alerts.ts';

const alert = (id, severity = 'critical', acknowledged = false) => ({ id, ts: id, type: 'fire', severity, message: `alert ${id}`, data: {}, acknowledged });
const ids = (list) => list.map((a) => a.id);

// ---- changing the lists -----------------------------------------------------------------------------------

test('a new critical alert is added once, and counted once', () => {
  const one = addCritical(NO_CRITICAL, alert(5));
  assert.deepEqual([one.total, ids(one.alerts)], [1, [5]]);
  assert.equal(addCritical(one, alert(5)), one, 'the same alert again changes nothing');
  const two = addCritical(one, alert(9));
  assert.deepEqual([two.total, ids(two.alerts)], [2, [9, 5]]);
  assert.equal(addCritical(two, alert(10, 'warning')), two);
  assert.equal(addCritical(two, alert(11, 'critical', true)), two);
});

test('a seen alert leaves the critical list, but is kept in the recent list', () => {
  const list = { total: 70, alerts: [alert(9), alert(5)] };
  assert.deepEqual(removeCritical(list, 9), { total: 69, alerts: [alert(5)] });
  assert.equal(removeCritical(list, 4), list, 'one that is not loaded is not guessed');
  const recent = markSeen([alert(9), alert(8, 'warning')], 9);
  assert.deepEqual(recent.map((a) => a.acknowledged), [true, false]);
});

test('the recent list has no duplicates and stays short', () => {
  let recent = [];
  for (let id = 1; id <= 130; id++) recent = addRecent(recent, alert(id, 'info'));
  recent = addRecent(recent, alert(130, 'info'));
  assert.equal(recent.length, 100);
  assert.deepEqual([recent[0].id, new Set(ids(recent)).size], [130, 100]);
});

// ---- what is shown ---------------------------------------------------------------------------------------------

test('an open critical alert is shown once, above the recent list', () => {
  const recent = [alert(9, 'warning'), alert(8), alert(7, 'critical', true), alert(6, 'info')];
  const critical = { status: 'ready', error: null, value: { total: 2, alerts: [alert(8), alert(1)] } };
  const shown = criticalToShow(critical, recent, true);
  assert.deepEqual([ids(shown.alerts), shown.total, shown.exact], [[8, 1], 2, true]);
  assert.deepEqual(ids(otherAlerts(recent)), [9, 7, 6]);
  const offline = criticalToShow(critical, recent, false);
  assert.deepEqual([ids(offline.alerts), offline.total, offline.exact], [[8, 1], 2, false], 'new ones cannot arrive');
});

test('if the full list cannot be loaded, every critical alert that is known is still shown, and the count is not called exact', () => {
  const recent = [alert(9), alert(8, 'warning'), alert(7)];
  for (const status of ['loading', 'failed']) {
    const shown = criticalToShow({ status, error: 'x', value: { total: 1, alerts: [alert(7)] } }, recent, true);
    assert.deepEqual([ids(shown.alerts), shown.total, shown.exact], [[9, 7], 2, false]);
  }
  const many = criticalToShow({ status: 'failed', error: 'x', value: { total: 70, alerts: [alert(7)] } }, recent, true);
  assert.equal(many.total, 70, 'it never drops below the last count from the server');
});

// ---- loading the pages --------------------------------------------------------------------------------------------

/** A pretend server with these open critical alerts. */
function server(all) {
  const asked = [];
  return {
    asked,
    page: async (before, limit) => {
      asked.push([before, limit]);
      const found = all.filter((a) => before === null || a.id < before);
      const alerts = found.slice(0, limit);
      return { total: all.length, alerts, next_before: found.length > limit ? alerts.at(-1).id : null };
    },
  };
}
const many = (n) => Array.from({ length: n }, (_, i) => alert(n - i));

test('the first page is loaded, with the full count', async () => {
  const s = server(many(130));
  const found = await loadCritical(s.page, 50);
  assert.deepEqual([found.total, found.alerts.length, found.alerts[0].id], [130, 50, 130]);
  assert.deepEqual(s.asked, [[null, 50]]);
});

test('showing more can reach every alert, without duplicates', async () => {
  const s = server(many(517));
  const found = await loadCritical(s.page, 550);
  assert.deepEqual([found.total, found.alerts.length, new Set(ids(found.alerts)).size, found.alerts.at(-1).id], [517, 517, 517, 1]);
  assert.ok(s.asked.every(([, limit]) => limit <= 200), 'the server allows 200 at a time');
});

test('a page that repeats an alert does not duplicate it or load for ever', async () => {
  const found = await loadCritical(async () => ({ total: 2, alerts: [alert(2), alert(1)], next_before: 1 }), 50);
  assert.deepEqual(ids(found.alerts), [2, 1]);
});

test('the list is loaded again if an alert that is not loaded was seen, or if it would look empty', () => {
  const list = { total: 70, alerts: many(50) };
  assert.equal(shouldReload({ ...list, alerts: list.alerts.slice(0, 30) }, 20), true, 'older than every loaded one');
  assert.equal(shouldReload(list, 25), false, 'a loaded one');
  assert.equal(shouldReload(list, 95), false, 'newer, so it is not critical');
  assert.equal(shouldReload({ total: 70, alerts: many(10) }, 5), true, 'only a few are left, but there are more');
  assert.equal(shouldReload({ total: 70, alerts: many(11) }, 5), false);
  assert.equal(shouldReload({ total: 10, alerts: many(10) }, 5), false, 'every one is loaded');
  assert.equal(shouldReload(NO_CRITICAL, 5), false);
});

// ---- live changes while loading, and failures ------------------------------------------------------------------------

function setup() {
  const calls = [];
  const box = { state: { status: 'loading', error: null, value: NO_CRITICAL } };
  const list = new LiveList(
    () => new Promise((resolve, reject) => calls.push({ resolve, reject })),
    (change) => (box.state = change(box.state)),
  );
  return { calls, box, list };
}
const settle = () => new Promise((r) => setTimeout(r, 0));

test('an alert that arrives during a slow request is not lost when the answer arrives', async () => {
  const { calls, box, list } = setup();
  list.refresh();
  list.change((v) => addCritical(v, alert(9)));
  assert.deepEqual([box.state.status, ids(box.state.value.alerts)], ['loading', [9]], 'it is shown straight away');
  calls[0].resolve({ total: 1, alerts: [alert(5)] }); // the server answered before alert 9
  await settle();
  assert.deepEqual([box.state.status, box.state.value.total, ids(box.state.value.alerts)], ['ready', 2, [9, 5]]);
});

test('an alert that was seen during a slow request does not come back', async () => {
  const { calls, box, list } = setup();
  list.refresh();
  list.change((v) => removeCritical(v, 5));
  calls[0].resolve({ total: 2, alerts: [alert(6), alert(5)] });
  await settle();
  assert.deepEqual([box.state.value.total, ids(box.state.value.alerts)], [1, [6]]);
});

test('an alert that is already in the answer is not counted twice', async () => {
  const { calls, box, list } = setup();
  list.refresh();
  list.change((v) => addCritical(v, alert(9)));
  calls[0].resolve({ total: 2, alerts: [alert(9), alert(5)] });
  await settle();
  assert.deepEqual([box.state.value.total, ids(box.state.value.alerts)], [2, [9, 5]]);
});

test('several requests to refresh become one more request, not many', async () => {
  const { calls, box, list } = setup();
  const all = [list.refresh(), list.refresh(), list.refresh()];
  assert.equal(calls.length, 1);
  calls[0].resolve({ total: 1, alerts: [alert(1)] });
  await settle();
  assert.equal(calls.length, 2, 'the second one starts after the first, so it has the newest answer');
  calls[1].resolve({ total: 2, alerts: [alert(2), alert(1)] });
  await Promise.all(all);
  assert.deepEqual([calls.length, box.state.value.total], [2, 2]);
});

test('a failure keeps what is known, says so, and can be tried again', async () => {
  const { calls, box, list } = setup();
  list.refresh();
  calls[0].resolve({ total: 1, alerts: [alert(5)] });
  await settle();
  const failed = list.refresh();
  calls[1].reject(new Error('No connection'));
  await failed;
  assert.deepEqual([box.state.status, box.state.error, ids(box.state.value.alerts)], ['failed', 'No connection', [5]]);
  list.change((v) => addCritical(v, alert(6)));
  assert.deepEqual([box.state.status, ids(box.state.value.alerts)], ['failed', [6, 5]], 'a live alert does not make it complete');
  const again = list.refresh();
  calls[2].resolve({ total: 3, alerts: [alert(6), alert(5), alert(4)] });
  await again;
  assert.deepEqual([box.state.status, box.state.error, box.state.value.total], ['ready', null, 3]);
});

test('after changing server, a late answer, failure or message from the old one changes nothing', async () => {
  for (const end of ['resolve', 'reject']) {
    const { calls, box, list } = setup();
    const before = box.state;
    const done = list.refresh();
    list.stop();
    list.change((v) => addCritical(v, alert(9)));
    calls[0][end](end === 'resolve' ? { total: 1, alerts: [alert(5)] } : new Error('late'));
    await done;
    list.refresh();
    assert.equal(box.state, before);
    assert.equal(calls.length, 1);
  }
});
