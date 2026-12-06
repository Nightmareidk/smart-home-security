// What the Jarvis screen says about its local AI. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { assistantStatus, understoodNote } from '../src/lib/assistant.ts';

const local = (extra = {}) => ({ llm: { enabled: true, provider: 'ollama', location: 'local', model: 'qwen3:1.7b', state: 'ready', problem: null, ...extra } });

test('the status says if the local AI can be used, and that the rules work either way', () => {
  assert.deepEqual(assistantStatus(local()), { text: 'Local AI ready · runs on this laptop', tone: 'good' });
  assert.deepEqual(assistantStatus(local({ state: 'unknown' })), { text: 'Local AI on · runs on this laptop', tone: 'muted' });
  assert.deepEqual(assistantStatus(local({ state: 'starting' })), { text: 'Local AI is starting · built-in rules meanwhile', tone: 'warning' });
  assert.deepEqual(assistantStatus(local({ state: 'unavailable', problem: 'unreachable' })), { text: 'Local AI unavailable · using built-in rules', tone: 'warning' });
  assert.deepEqual(assistantStatus(local({ state: 'unavailable', problem: 'model_missing' })), { text: 'Local AI model not installed · using built-in rules', tone: 'warning' });
  assert.deepEqual(assistantStatus({ llm: { enabled: false } }), { text: 'Built-in rules only', tone: 'muted' });
});

test('nothing is said when the status is not known, and an unknown state is never called ready', () => {
  assert.equal(assistantStatus(null), null);
  assert.equal(assistantStatus(undefined), null);
  assert.deepEqual(assistantStatus(local({ state: 'something new' })), { text: 'Local AI on · runs on this laptop', tone: 'muted' });
});

test('a model never appears to be in the cloud when the server says local, and the reverse', () => {
  assert.match(assistantStatus(local({ location: 'cloud', state: 'ready' })).text, /^Cloud AI ready/);
});

test('an answer whose tool was chosen by the local AI says so; the facts still come from the house', () => {
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'local_model' }), 'Understood by the local AI · facts from the house sensors');
  assert.equal(understoodNote({ ok: false, reply: 'x', intent: 'unknown', understood_by: 'local_model' }), 'Understood by the local AI');
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'rules' }), null);
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env' }), null); // an older server
});
