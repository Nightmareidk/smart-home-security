// What the Jarvis screen says about its local or cloud AI. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { assistantStatus, understoodNote } from '../src/lib/assistant.ts';

const cloud = (extra = {}) => ({
  llm: { enabled: true, provider: 'groq', location: 'cloud', model: 'openai/gpt-oss-20b', state: 'unknown', problem: null,
    usage: { requests: 0, prompt_tokens: 0, completion_tokens: 0, reasoning_tokens: 0, rate_limited: 0 }, ...extra },
});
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
  assert.match(assistantStatus(local({ location: 'cloud', state: 'ready' })).text, /^Cloud AI available/);
  assert.match(assistantStatus(cloud({ location: 'local', state: 'ready' })).text, /^Local AI ready/);
});

test('an answer whose tool was chosen by the local AI says so; the facts still come from the house', () => {
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'local_model' }), 'Understood by the local AI · facts from the house sensors');
  assert.equal(understoodNote({ ok: false, reply: 'x', intent: 'unknown', understood_by: 'local_model' }), 'Understood by the local AI');
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'rules' }), null);
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env' }), null); // an older server
});

test('the cloud status says that questions may go to Groq, and never claims it works before it has answered', () => {
  assert.deepEqual(assistantStatus(cloud()), { text: 'Cloud AI on · questions may be sent to Groq', tone: 'muted' });
  assert.deepEqual(assistantStatus(cloud({ state: 'ready' })), { text: 'Cloud AI available · questions may be sent to Groq', tone: 'good' });
  assert.deepEqual(assistantStatus(cloud({ state: 'something new' })), { text: 'Cloud AI on · questions may be sent to Groq', tone: 'muted' });
  assert.deepEqual(assistantStatus(cloud({ provider: 'another', state: 'ready' })), { text: 'Cloud AI available · questions may be sent to the cloud', tone: 'good' });
});

test('when the cloud cannot be used, the status says why in plain words, and that the rules still work', () => {
  const says = (state, problem) => assistantStatus(cloud({ state, problem }));
  assert.deepEqual(says('disabled', 'cloud_not_allowed'), { text: 'Cloud processing disabled · using built-in rules', tone: 'muted' });
  assert.deepEqual(says('unavailable', 'rate_limited'), { text: 'Cloud usage limit reached · using built-in rules', tone: 'warning' });
  assert.deepEqual(says('unavailable', 'no_key'), { text: 'Cloud AI key missing · using built-in rules', tone: 'warning' });
  assert.deepEqual(says('unavailable', 'not_authorized'), { text: 'Cloud AI key not accepted · using built-in rules', tone: 'warning' });
  for (const problem of ['unreachable', 'timeout', 'http_error', 'model_missing', 'something new']) {
    assert.deepEqual(says('unavailable', problem), { text: 'Cloud AI unavailable · using built-in rules', tone: 'warning' });
  }
  // A problem that is only about one answer does not make the cloud look ready or down.
  assert.deepEqual(says('unknown', 'invalid_output'), { text: 'Cloud AI on · questions may be sent to Groq', tone: 'muted' });
});

test('an answer whose tool was chosen by the cloud AI says so, and a rules answer never does', () => {
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'cloud_model' }), 'Understood by the cloud AI · facts from the house sensors');
  assert.equal(understoodNote({ ok: false, reply: 'x', intent: 'rejected', understood_by: 'cloud_model' }), 'Understood by the cloud AI');
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'rules' }), null);
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'something new' }), null);
});
