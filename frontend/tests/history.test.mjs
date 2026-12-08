// JARVIS's answers about the past and about two things at once (Stage 2.3.6). The server writes every word and number;
// the screen only labels who understood the question, and offers whole questions after a question back. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isQuestionBack, suggestionsOf, understoodNote } from '../src/lib/assistant.ts';

const history = (extra = {}) => ({
  ok: true,
  reply: 'The average recorded temperature yesterday was 22°C, from 288 readings.',
  intent: 'ask_history',
  understood_by: 'rules',
  ...extra,
});
const period = (extra = {}) => ({
  ok: false,
  reply: 'Which period do you mean? I can answer for the last hour, ... Try asking "What was the average temperature today?" or ...',
  intent: 'ambiguous',
  understood_by: 'rules',
  suggestions: ['What was the average temperature today?', 'What was the average temperature in the last 24 hours?'],
  asks: 'period',
  ...extra,
});

test('a history answer from the rules has no note, like every rules answer', () => {
  assert.equal(understoodNote(history()), null);
  assert.equal(isQuestionBack(history()), false);
});

test('a history answer chosen by a model says the facts come from the saved history', () => {
  assert.equal(understoodNote(history({ understood_by: 'local_model' })), 'Understood by the local AI · facts from the saved history');
  assert.equal(
    understoodNote(history({ understood_by: 'cloud_model', fallback: { from: 'local', reason: 'starting' } })),
    'Understood by the cloud AI because the local AI was still starting · facts from the saved history',
  );
});

test('two answers at once, and answers about now, still say the house sensors', () => {
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_multi', understood_by: 'local_model' }), 'Understood by the local AI · facts from the house sensors');
  assert.equal(understoodNote({ ok: true, reply: 'x', intent: 'ask_env', understood_by: 'cloud_model' }), 'Understood by the cloud AI · facts from the house sensors');
});

test('a limit about the past is not a failure of the model and has no facts note', () => {
  const limit = { ok: false, reply: 'Air pressure readings are not saved, so I cannot tell you about earlier air pressure.', intent: 'history', understood_by: 'cloud_model' };
  assert.equal(understoodNote(limit), 'Understood by the cloud AI');
  assert.equal(isQuestionBack(limit), false);
  assert.equal(understoodNote({ ...limit, understood_by: 'rules' }), null);
});

test('which period? is a question back with whole read-only questions, never sent by themselves', () => {
  assert.equal(isQuestionBack(period()), true);
  assert.deepEqual(suggestionsOf(period()), ['What was the average temperature today?', 'What was the average temperature in the last 24 hours?']);
  assert.equal(understoodNote(period()), null);
  assert.equal(understoodNote(period({ understood_by: 'local_model' })), 'The local AI asked which period you mean');
});

test('more than two questions asks to narrow them, with at most three suggestions', () => {
  const narrow = period({ asks: 'narrow', suggestions: ['Is the door locked?', 'Is security armed?', 'Give me a status report.'] });
  assert.deepEqual(suggestionsOf(narrow), ['Is the door locked?', 'Is security armed?', 'Give me a status report.']);
  assert.equal(understoodNote({ ...narrow, understood_by: 'cloud_model' }), 'The cloud AI found more than two questions');
});

test('an older server without "asks" keeps the Stage 2.3.5 words', () => {
  const old = period({ asks: undefined, understood_by: 'local_model' });
  assert.equal(understoodNote(old), 'The local AI found two possible meanings');
});

test('an unknown "asks" value is not trusted to change the words', () => {
  assert.equal(understoodNote(period({ asks: 'unlock the door', understood_by: 'local_model' })), 'The local AI found two possible meanings');
});
