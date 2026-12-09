// The "JARVIS intelligence" settings: what each mode says, what can be chosen, and that a change is only shown after the
// server confirmed it. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { modelLine, modeLine, understoodNote } from '../src/lib/assistant.ts';
import {
  cloudLine,
  localLine,
  modeOptions,
  ModeSettings,
  needsPrivacyConfirmation,
  noticeText,
  privacyText,
  whyNot,
} from '../src/lib/intelligence.ts';

const ok = { allowed: true, reason: null };
const local = (extra = {}) => ({ provider: 'ollama', location: 'local', model: 'qwen3:1.7b', state: 'ready', problem: null, busy: false, ...extra });
const cloud = (extra = {}) => ({
  provider: 'groq', location: 'cloud', model: 'openai/gpt-oss-20b', state: 'unknown', problem: null, busy: false,
  usage: { requests: 0, prompt_tokens: 0, completion_tokens: 0, reasoning_tokens: 0, rate_limited: 0 }, ...extra,
});
const info = (extra = {}) => ({
  llm_enabled: true, configured: 'local', stored: null, selected: 'local', effective: 'local', notice: null,
  cloud_allowed: true, auto_cloud_fallback_allowed: true, auto_cloud_fallback: true, auto_cloud_fallback_reason: null,
  modes: { local: ok, cloud: ok, auto: ok, rules: ok }, providers: { local: local(), cloud: cloud() }, ...extra,
});
const noCloud = (extra = {}) =>
  info({ cloud_allowed: false, auto_cloud_fallback: false, auto_cloud_fallback_reason: 'cloud_not_allowed',
    modes: { local: ok, cloud: { allowed: false, reason: 'cloud_not_allowed' }, auto: ok, rules: ok },
    providers: { local: local(), cloud: cloud({ state: 'disabled', problem: 'cloud_not_allowed' }) }, ...extra });

test('the modes are described in plain words, with the real models', () => {
  const options = modeOptions(info());
  assert.deepEqual(options.map((o) => [o.mode, o.title, o.model]), [
    ['local', 'Local AI', 'Qwen3 1.7B'],
    ['cloud', 'Cloud AI', 'GPT-OSS 20B through Groq'],
    ['auto', 'Automatic', 'Local first'],
    ['rules', 'Built-in rules only', 'No language model'],
    ['smart', 'Smart (recommended)', 'Jarvis chooses'], // Stage 2.5: for developers; everyone else uses it without choosing
  ]);
  assert.match(options[0].description, /Runs on this laptop\. Questions stay local\. No internet required for inference\./);
  assert.match(options[1].description, /Requires internet\. Eligible questions are sent to Groq\./);
  assert.match(options[2].description, /May use Groq when the local AI cannot answer, because automatic cloud fallback is permitted/);
  assert.match(modeOptions(noCloud())[2].description, /only the local AI here: automatic cloud fallback is not permitted/);
  assert.equal(options[3].description, 'No language model requests.');
  // Another local model is named as the server names it.
  assert.equal(modeOptions(info({ providers: { local: local({ model: 'llama3.2:3b' }), cloud: cloud() } }))[0].model, 'llama3.2:3b');
});

test('a mode the server does not allow says why, and only the server can change it', () => {
  assert.equal(whyNot(null), null);
  assert.match(whyNot('cloud_not_allowed'), /not allowed on the server \(HOME_LLM_CLOUD_ALLOWED\)/);
  assert.match(whyNot('no_key'), /no cloud AI key/);
  assert.match(whyNot('llm_disabled'), /turned off on the server/);
  assert.match(whyNot('something new'), /does not allow/);
});

test('the privacy text comes first for the cloud and for automatic mode only when it may use the cloud', () => {
  assert.equal(needsPrivacyConfirmation('cloud', info()), true);
  assert.equal(needsPrivacyConfirmation('auto', info()), true);
  assert.equal(needsPrivacyConfirmation('auto', noCloud()), false);
  assert.equal(needsPrivacyConfirmation('local', info()), false);
  assert.equal(needsPrivacyConfirmation('rules', info()), false);
  const text = privacyText('cloud', info());
  assert.match(text, /sent to Groq over the internet/);
  assert.match(text, /never sensor readings, camera images, names, passwords or earlier questions/);
  assert.match(text, /can still contain private details/);
  assert.match(text, /up to 30 days/);
  assert.doesNotMatch(text, /guarantee|never stores|nothing is kept/i);
  assert.match(privacyText('auto', info()), /When the local AI cannot answer/);
});

test('a model is only called ready or available after it has worked', () => {
  assert.deepEqual(localLine(local()), { text: 'Ready', tone: 'good' });
  assert.deepEqual(localLine(local({ state: 'unknown' })), { text: 'Not used yet', tone: 'muted' });
  assert.deepEqual(localLine(local({ state: 'starting' })), { text: 'Starting', tone: 'warning' });
  assert.deepEqual(localLine(local({ state: 'unavailable', problem: 'unreachable' })), { text: 'Not running · start Ollama', tone: 'warning' });
  assert.deepEqual(localLine(local({ state: 'unavailable', problem: 'model_missing' })), { text: 'Model not installed', tone: 'warning' });
  assert.deepEqual(localLine(local({ busy: true })), { text: 'Busy with a question', tone: 'muted' });
  assert.deepEqual(localLine(undefined, false), { text: 'Turned off on the server', tone: 'muted' });
  assert.deepEqual(cloudLine(cloud()), { text: 'Set up · not used yet', tone: 'muted' }); // a key alone proves nothing
  assert.deepEqual(cloudLine(cloud({ state: 'ready' })), { text: 'Available · answered last time', tone: 'good' });
  assert.deepEqual(cloudLine(cloud({ state: 'disabled', problem: 'cloud_not_allowed' })), { text: 'Not allowed on the server', tone: 'muted' });
  assert.deepEqual(cloudLine(cloud({ state: 'unavailable', problem: 'no_key' })), { text: 'No key on the server', tone: 'warning' });
  assert.deepEqual(cloudLine(cloud({ state: 'unavailable', problem: 'not_authorized' })), { text: 'Key not accepted', tone: 'warning' });
  assert.deepEqual(cloudLine(cloud({ state: 'unavailable', problem: 'rate_limited' })), { text: 'Usage limit reached · try again later', tone: 'warning' });
  assert.deepEqual(cloudLine(cloud({ state: 'unavailable', problem: 'http_error' })), { text: 'Unavailable', tone: 'warning' });
});

test('the screen says when the server did not use the saved choice', () => {
  assert.equal(noticeText(info()), null);
  assert.match(noticeText(noCloud({ stored: 'cloud', notice: 'stored_not_allowed' })), /Cloud AI was chosen earlier, but the server does not allow it now, so it uses Local AI/);
  assert.match(noticeText(info({ notice: 'stored_invalid' })), /could not be read/);
  assert.match(noticeText(noCloud({ selected: 'cloud', effective: 'rules' })), /Cloud AI cannot be used now .*built-in rules/);
});

test('the Jarvis tab shows the mode, and the model state only when it adds something', () => {
  const status = (mode) => ({ llm: { enabled: true, provider: 'ollama', location: 'local', model: 'qwen3:1.7b', state: 'ready', problem: null }, mode });
  assert.deepEqual(modeLine(status(info())), { text: 'Mode: Local AI', tone: 'muted' });
  assert.deepEqual(modeLine(status(info({ selected: 'cloud' }))), { text: 'Mode: Cloud AI', tone: 'muted' });
  assert.equal(modeLine(status(info({ selected: 'auto' }))).text, 'Mode: Automatic · local first, cloud fallback permitted');
  assert.equal(modeLine(status(noCloud({ selected: 'auto' }))).text, 'Mode: Automatic · local only, cloud fallback disabled');
  assert.equal(modeLine({ llm: { enabled: false }, mode: info({ selected: 'rules' }) }).text, 'Mode: Built-in rules only');
  assert.equal(modelLine({ llm: { enabled: false }, mode: info({ selected: 'rules' }) }), null); // not "rules only" twice
  assert.equal(modelLine(status(info())).text, 'Local AI ready · runs on this laptop');
  // A server older than the modes: only the model line, as before.
  assert.equal(modeLine({ llm: { enabled: false } }), null);
  assert.equal(modeLine(null), null);
  assert.equal(modelLine({ llm: { enabled: false } }).text, 'Built-in rules only');
});

test('an answer is labelled with the model that really chose it, also after a fallback', () => {
  const reply = (extra) => ({ ok: true, reply: 'The temperature is 24.0°C.', intent: 'ask_env', ...extra });
  assert.equal(understoodNote(reply({ understood_by: 'local_model' })), 'Understood by the local AI · facts from the house sensors');
  assert.equal(understoodNote(reply({ understood_by: 'cloud_model' })), 'Understood by the cloud AI · facts from the house sensors');
  assert.equal(
    understoodNote(reply({ understood_by: 'cloud_model', fallback: { from: 'local', reason: 'starting' } })),
    'Understood by the cloud AI because the local AI was still starting · facts from the house sensors',
  );
  assert.equal(
    understoodNote(reply({ understood_by: 'cloud_model', fallback: { from: 'local', reason: 'unreachable' } })),
    'Understood by the cloud AI because the local AI could not answer · facts from the house sensors',
  );
  assert.equal(understoodNote(reply({ understood_by: 'cloud_model', ok: false, fallback: { from: 'local', reason: 'timeout' } })), 'Understood by the cloud AI because the local AI was too slow');
  assert.equal(understoodNote(reply({ understood_by: 'rules', fallback: { from: 'local', reason: 'timeout' } })), null);
});

// ---------------------------------------------------------------- choosing a mode

class FakeServer {
  constructor(start = info()) {
    this.info = start;
    this.puts = [];
    this.fail = null; // the next PUT fails with this
    this.failGet = null;
    this.release = null; // a PUT waits until release() when set to a promise
  }
  async jarvisMode() {
    if (this.failGet) throw this.failGet;
    return structuredClone(this.info);
  }
  async setJarvisMode(mode) {
    this.puts.push(mode);
    if (this.release) await this.release;
    if (this.fail) {
      const e = this.fail;
      this.fail = null;
      throw e;
    }
    this.info = { ...this.info, selected: mode, effective: mode, stored: mode };
    return structuredClone(this.info);
  }
}

const problem = (e) => ({ status: e.status ?? 0, text: e.message });
const failure = (status, message) => Object.assign(new Error(message), { status });

async function screen(server) {
  const shown = [];
  const s = new ModeSettings(server, (state) => shown.push(state), problem);
  await s.load();
  return { s, shown };
}

test('the settings load, show loading first, and tell an older server apart from a failure', async () => {
  const { s, shown } = await screen(new FakeServer());
  assert.equal(new ModeSettings(new FakeServer(), () => {}, problem).state.loaded.kind, 'loading');
  assert.equal(s.state.loaded.kind, 'ready');
  assert.equal(shown.length, 1);
  const older = new FakeServer();
  older.failGet = failure(404, 'Not Found');
  assert.equal((await screen(older)).s.state.loaded.kind, 'older');
  const down = new FakeServer();
  down.failGet = failure(0, 'Could not reach the server. Check the address and the Wi-Fi.');
  assert.deepEqual((await screen(down)).s.state.loaded, { kind: 'failed', text: 'Could not reach the server. Check the address and the Wi-Fi.' });
});

test('a local or rules choice is saved straight away, and success is only shown after the server confirmed it', async () => {
  const server = new FakeServer(info({ selected: 'cloud', effective: 'cloud' }));
  let release;
  server.release = new Promise((r) => (release = r));
  const { s } = await screen(server);
  const saving = s.choose('local');
  assert.equal(s.state.saving, 'local');
  assert.equal(s.state.result, null); // not "saved" yet
  assert.equal(s.info.selected, 'cloud');
  release();
  await saving;
  assert.deepEqual(s.state.result, { ok: true, text: 'Saved. Jarvis now uses Local AI.' });
  assert.equal(s.info.selected, 'local');
  assert.equal(s.state.saving, null);
  assert.deepEqual(server.puts, ['local']);
});

test('the cloud is only chosen after the privacy text, and cancel sends nothing', async () => {
  const server = new FakeServer();
  const { s } = await screen(server);
  await s.choose('cloud');
  assert.equal(s.state.asking, 'cloud');
  assert.deepEqual(server.puts, []);
  s.cancel();
  assert.equal(s.state.asking, null);
  assert.deepEqual(server.puts, []);
  await s.choose('auto');
  assert.equal(s.state.asking, 'auto');
  await s.confirm();
  assert.deepEqual(server.puts, ['auto']);
  assert.equal(s.info.selected, 'auto');
});

test('quick presses send one change at a time, and nothing while one is being saved', async () => {
  const server = new FakeServer();
  let release;
  server.release = new Promise((r) => (release = r));
  const { s } = await screen(server);
  const first = s.choose('rules');
  await s.choose('rules');
  await s.choose('local');
  await s.choose('cloud'); // would ask for the privacy confirmation, but a change is being saved
  await s.confirm();
  assert.deepEqual(server.puts, ['rules']);
  assert.equal(s.state.asking, null);
  release();
  await first;
  assert.equal(s.info.selected, 'rules');
});

test('a mode the server does not allow cannot be chosen from the app', async () => {
  const server = new FakeServer(noCloud());
  const { s } = await screen(server);
  await s.choose('cloud');
  await s.confirm();
  assert.deepEqual(server.puts, []);
  assert.equal(s.state.asking, null);
});

test('when the server refuses or cannot save, the screen says so and shows what the server really uses', async () => {
  const server = new FakeServer();
  const { s } = await screen(server);
  server.fail = failure(403, 'Cloud processing is not allowed on the server (HOME_LLM_CLOUD_ALLOWED).');
  await s.choose('cloud');
  await s.confirm();
  assert.equal(s.state.result.ok, false);
  assert.match(s.state.result.text, /^Not changed\. Cloud processing is not allowed/);
  assert.equal(s.info.selected, 'local'); // read again from the server
  server.fail = failure(503, 'The mode could not be saved, so it was not changed.');
  await s.choose('rules');
  assert.match(s.state.result.text, /could not be saved/);
  assert.equal(s.info.selected, 'local');
  assert.equal(s.state.saving, null);
  // Another app changed the mode meanwhile: reading again shows the server's mode.
  server.info = { ...server.info, selected: 'auto', effective: 'auto' };
  await s.load();
  assert.equal(s.info.selected, 'auto');
});
