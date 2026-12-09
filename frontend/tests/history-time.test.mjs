// Saved conversations show the phone's own time (Stage 2.5 fix): on the Android phone the history said 05:54 when it was
// 08:55 in Istanbul (UTC+3). Each test file runs in its own process, so the time zone can be set here.
process.env.TZ = 'Europe/Istanbul';
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { lastUsed } from '../src/lib/format.ts';

const at = (iso) => Date.parse(iso) / 1000; // seconds, as the server sends them
const NOW = Date.parse('2026-12-09T05:56:00Z'); // 08:56 in Istanbul

test('a conversation from this morning shows the local time, not UTC', () => {
  assert.equal(lastUsed(at('2026-12-09T05:55:00Z') - 3600, NOW), 'today 07:55'); // not 04:55
  assert.equal(lastUsed(at('2026-12-09T02:10:00Z'), NOW), 'today 05:10');
});

test('recent, yesterday and older conversations', () => {
  assert.equal(lastUsed(at('2026-12-09T05:55:30Z'), NOW), 'just now');
  assert.equal(lastUsed(at('2026-12-09T05:44:00Z'), NOW), '12 min ago');
  assert.equal(lastUsed(at('2026-12-08T18:10:00Z'), NOW), 'yesterday 21:10');
  assert.equal(lastUsed(at('2026-11-29T14:05:00Z'), NOW), '29 Nov, 17:05');
  // 22:30 UTC on 8 Dec is already 01:30 on 9 Dec in Istanbul: "today", by the phone's calendar
  assert.equal(lastUsed(at('2026-12-08T22:30:00Z'), NOW), 'today 01:30');
});
