// JARVIS's question back (Stage 2.3.5): shown as a question, not as a failure, with whole questions to choose from that are
// never sent by themselves. Older servers send none. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isQuestionBack, suggestionsOf, understoodNote } from '../src/lib/assistant.ts';

const back = (extra = {}) => ({
  ok: false,
  reply: 'Do you mean the humidity in the air or the soil moisture of your plants? Try asking "What is the humidity?" or "How are my plants?"',
  intent: 'ambiguous',
  understood_by: 'rules',
  suggestions: ['What is the humidity?', 'How are my plants?'],
  ...extra,
});

test('a question back is recognised, and an answer or a refusal is not', () => {
  assert.equal(isQuestionBack(back()), true);
  assert.equal(isQuestionBack({ ok: true, reply: 'The temperature is 24.0°C.', intent: 'ask_env', understood_by: 'rules' }), false);
  assert.equal(isQuestionBack({ ok: false, reply: 'I have not done anything.', intent: 'rejected', understood_by: 'rules' }), false);
});

test('the suggestions are the whole questions the server sent, in order', () => {
  assert.deepEqual(suggestionsOf(back()), ['What is the humidity?', 'How are my plants?']);
});

test('an older server, or any other reply, gives no suggestions', () => {
  assert.deepEqual(suggestionsOf(back({ suggestions: undefined })), []);
  assert.deepEqual(suggestionsOf({ ok: true, reply: 'x', intent: 'ask_env', suggestions: ['Turn on the fan'] }), []);
});

test('only short text is offered, at most three, so nothing odd can be shown', () => {
  const odd = back({ suggestions: ['  Is the fan on?  ', 7, null, '', 'x'.repeat(201), { a: 1 }, 'Is the pump on?', 'Is the light on?', 'Is the heater on?'] });
  assert.deepEqual(suggestionsOf(odd), ['Is the fan on?', 'Is the pump on?', 'Is the light on?']);
  assert.deepEqual(suggestionsOf(back({ suggestions: 'What is the humidity?' })), []);
});

test('a question back from a model says which model found two meanings', () => {
  assert.equal(understoodNote(back({ understood_by: 'local_model' })), 'The local AI found two possible meanings');
  assert.equal(understoodNote(back({ understood_by: 'cloud_model' })), 'The cloud AI found two possible meanings');
  assert.equal(
    understoodNote(back({ understood_by: 'cloud_model', fallback: { from: 'local', reason: 'timeout' } })),
    'The cloud AI found two possible meanings because the local AI was too slow',
  );
  assert.equal(understoodNote(back()), null); // the rules asked: no note, as for every rules answer
});

test('the notes for answers and refusals are unchanged', () => {
  const answer = { ok: true, reply: 'x', intent: 'ask_env', understood_by: 'local_model' };
  assert.equal(understoodNote(answer), 'Understood by the local AI · facts from the house sensors');
  assert.equal(understoodNote({ ...answer, ok: false, intent: 'unknown' }), 'Understood by the local AI');
});
