// JARVIS's short conversations (Stage 2.3.7). The server remembers what the last question was about; the app only keeps
// the conversation's id, and only sends it to a server that says it keeps conversations. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { asksAgain, isQuestionBack, NEW_CONVERSATION, nextConversation, supportsMemory, understoodNote } from '../src/lib/assistant.ts';

const ID = 'AbCdEfGhIjKlMnOpQrStUv'; // 22 characters, like secrets.token_urlsafe(16)

test('only a server that says so keeps conversations', () => {
  assert.equal(supportsMemory({ llm: { enabled: false }, memory: { idle_minutes: 15 } }), true);
  assert.equal(supportsMemory({ llm: { enabled: false } }), false); // Stage 2.3.6 and older
  assert.equal(supportsMemory({ llm: { enabled: false }, memory: {} }), false);
  assert.equal(supportsMemory(null), false); // the status could not be read
});

test('the next question uses the id the server sent back', () => {
  assert.equal(nextConversation(NEW_CONVERSATION, { ok: true, reply: 'x', intent: 'ask_env', conversation: ID }), ID);
  const other = 'ZyXwVuTsRqPoNmLkJiHgFe';
  assert.equal(nextConversation(ID, { ok: false, reply: 'x', intent: 'context_missing', conversation: other }), other); // forgotten: a new one
});

test('a reply without an id, or with something that is not one, keeps the current id', () => {
  assert.equal(nextConversation(ID, { ok: true, reply: 'x', intent: 'ask_env' }), ID); // an older server
  for (const bad of ['', 'new', 'x'.repeat(23), '../../etc/passwd', 5, null, { id: ID }]) {
    assert.equal(nextConversation(ID, { ok: true, reply: 'x', intent: 'ask_env', conversation: bad }), ID);
  }
});

test('a follow-up says it continued the earlier question; other answers keep their notes', () => {
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_history', understood_by: 'rules', followup: true }), 'Continued from your earlier question');
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_history', understood_by: 'rules' }), null);
  assert.equal(understoodNote({ ok: false, reply: 'x', intent: 'context_missing', understood_by: 'rules', followup: true }), null);
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'local_model' }), 'Understood by the local AI · facts from the house sensors');
});

// What is sent (only the text to an older server, the id otherwise) is checked in the browser (tests/browser/memory.mjs):
// src/lib/api.ts uses TypeScript that Node cannot load on its own.

test('asking for the whole question is not shown as a failure, and is not a question back with suggestions', () => {
  const again = { ok: false, reply: 'I am not sure what that refers to. Please ask the whole question, ...', intent: 'context_missing' };
  assert.equal(asksAgain(again), true);
  assert.equal(isQuestionBack(again), false);
  assert.equal(asksAgain({ ok: false, reply: 'x', intent: 'rejected' }), false); // a refusal is still shown as one
});

// ---------------------------------------------------------------- Stage 2.5: the two AI dots
import { aiDots } from '../src/lib/assistant.ts';

const modeInfo = (extra = {}) => ({
  llm_enabled: true, selected: 'smart', cloud_allowed: true, auto_cloud_fallback: false,
  modes: { local: { allowed: true, reason: null }, cloud: { allowed: true, reason: null }, auto: { allowed: true, reason: null }, rules: { allowed: true, reason: null }, smart: { allowed: true, reason: null } },
  providers: { local: { state: 'ready' }, cloud: { state: 'unknown' } },
  ...extra,
});

test('green only when checked, red when unavailable, neutral when off or not checked yet', () => {
  assert.deepEqual(aiDots({ llm: { enabled: true }, mode: modeInfo() }), { local: 'ok', cloud: 'unknown' });
  assert.deepEqual(aiDots({ llm: { enabled: true }, mode: modeInfo({ providers: { local: { state: 'unavailable' }, cloud: { state: 'ready' } } }) }), { local: 'down', cloud: 'ok' });
  assert.deepEqual(aiDots({ llm: { enabled: true }, mode: modeInfo({ providers: { local: { state: 'starting' }, cloud: { state: 'unavailable' } } }) }), { local: 'unknown', cloud: 'down' });
});

test('a cloud that is not allowed, or not used, is shown as off', () => {
  const noCloud = modeInfo({ cloud_allowed: false, modes: { ...modeInfo().modes, cloud: { allowed: false, reason: 'cloud_not_allowed' } } });
  assert.equal(aiDots({ llm: { enabled: true }, mode: noCloud }).cloud, 'off');
  assert.deepEqual(aiDots({ llm: { enabled: true }, mode: modeInfo({ selected: 'local' }) }), { local: 'ok', cloud: 'off' });
  assert.deepEqual(aiDots({ llm: { enabled: true }, mode: modeInfo({ selected: 'rules' }) }), { local: 'off', cloud: 'off' });
  assert.deepEqual(aiDots({ llm: { enabled: false } }), { local: 'off', cloud: 'off' }); // models off on the server
  assert.deepEqual(aiDots(null), { local: 'off', cloud: 'off' });
});
