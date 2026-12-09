// Stage 2.3.4 in the real app: JARVIS's intelligence modes (local, cloud, automatic, rules), changed in Settings without
// restarting anything. Run by safety.mjs, which shares its pretend house. To run only these:  $env:ONLY = '^I'
//
// Both models are pretend: fake_ollama.py and fake_groq.py on 127.0.0.1 (the server reaches the pretend Groq through
// cloud_app.py). These checks never contact the real Groq or a real model, need no real key, and use no free quota.
import { FAKE_GROQ, FAKE_OLLAMA, sleep, startFakeGroq, startFakeOllama, stop, TOKEN, url } from './harness.mjs';

const FAKE_KEY = 'fake-browser-groq-key'; // the same as in fake_groq.py; not a real key
const BOTH = {
  HOME_LLM_ENABLED: 'true',
  HOME_LLM_MODE: 'local',
  HOME_LLM_LOCAL_URL: FAKE_OLLAMA,
  HOME_LLM_CLOUD_ALLOWED: 'true',
  HOME_LLM_CLOUD_API_KEY: FAKE_KEY,
  HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED: 'true',
  HOME_LLM_CLOUD_REQUESTS_PER_MINUTE: '30',
  HOME_LLM_MODE_CHANGES_PER_MINUTE: '60',
  HOME_RATE_LIMIT_PER_MINUTE: '600', // these checks ask many questions in a minute; the app's own requests count too
  FAKE_GROQ_URL: `${FAKE_GROQ}/openai/v1/chat/completions`,
};
const UNKNOWN = 'Sorry, I did not understand that. Say help to hear what I can do.';
const TOASTY = /^The temperature is 24\.1°C\. It was last updated (just now|\d seconds? ago)\.$/;

export async function modeChecks(ctx) {
  const { page, check, assert, server, until, see, restart, normal, beat, open, commands, problemsOnPage } = ctx;
  if (process.env.ONLY && !/I/.test(process.env.ONLY)) return; // nothing here was asked for: do not start the pretend models
  const say = async (text) => (await server('/api/jarvis', { text })).body;
  const mode = async () => (await server('/api/jarvis/mode')).body;
  const put = async (body, token = TOKEN) => {
    const r = await fetch(url('demo') + '/api/jarvis/mode', {
      method: 'PUT',
      headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return { status: r.status, body: await r.json() };
  };
  const localAsked = async () => (await (await fetch(`${FAKE_OLLAMA}/questions`)).json());
  const cloudAsked = async () => (await (await fetch(`${FAKE_GROQ}/questions`)).json());
  const counts = async () => [(await localAsked()).length, (await cloudAsked()).length];
  const type = async (text) => {
    await page.type('Message to Jarvis', text);
    await page.click('button', 'Send');
  };
  const notes = (words) => page.eval(`document.body.innerText.split(${JSON.stringify(words)}).length - 1`);

  // Stage 2.5: the modes are in Settings → Developer options, and the Jarvis screen shows two dots instead of a mode line.
  const developer = async () => {
    const shown = () => page.eval(`[...document.querySelectorAll('[role="button"]')].some((e) => ['Developer options', 'Hide developer options'].includes(e.getAttribute('aria-label')))`);
    await until('the Jarvis AI settings', shown);
    if (await page.eval(`[...document.querySelectorAll('[role="button"]')].some((e) => e.getAttribute('aria-label') === 'Developer options')`)) {
      await page.click('button', 'Developer options');
    }
  };
  const seeDots = (wanted) => until(`the AI dots ${wanted}`, async () => wanted.test(await page.eval(`[...document.querySelectorAll('[aria-label^="Local AI:"], [aria-label^="Cloud AI:"]')].map((e) => e.getAttribute('aria-label')).join(' | ')`)));
  /** Chooses a mode in Settings, as a person would, and waits for the server's confirmation. */
  const choose = async (title, { confirm = false } = {}) => {
    await developer();
    await page.click('radio', title);
    if (confirm) {
      await see(new RegExp(`Before you use ${title}`));
      await page.click('button', `Use ${title}`);
    }
    await see(`Saved. Jarvis now uses ${title}.`);
  };

  await startFakeOllama();
  await startFakeGroq();
  try {
    await check('I10 local to cloud in Settings without restarting anything, after the privacy text', async () => {
      await restart({ settings: BOTH, cloud: true });
      await normal();
      await open('/settings');
      await developer();
      await see(/Jarvis AI.*Local AI Selected Qwen3 1\.7B.*Cloud AI GPT-OSS 20B through Groq.*Automatic Local first.*Built-in rules only/i);
      await see(/Local AI · Qwen3 1\.7B (Ready|Not used yet|Starting).*Cloud AI · GPT-OSS 20B Set up · not used yet/);
      const [, cloudBefore] = await counts();
      await page.click('radio', 'Cloud AI');
      await see(/Before you use Cloud AI.*sent to Groq over the internet.*never sensor readings.*up to 30 days/);
      assert((await mode()).selected === 'local', 'the mode changed before the privacy text was confirmed');
      await page.click('button', 'Use Cloud AI');
      await see('Saved. Jarvis now uses Cloud AI.');
      await page.shot('settings-intelligence-phone', { fullPage: true });
      assert((await mode()).selected === 'cloud', 'the server does not have the new mode');
      await open('/jarvis');
      await seeDots(/^Local AI: off \| Cloud AI: (available|not checked yet)$/);
      const [localBefore] = await counts();
      await type('How balmy is it in there?');
      await see(/The temperature is 24\.1°C\. It was last updated (just now|\d seconds? ago)\. Understood by the cloud AI · facts from the house sensors/);
      const [localAfter, cloudAfter] = await counts();
      assert(localAfter === localBefore && cloudAfter === cloudBefore + 1, `local ${localBefore}->${localAfter}, cloud ${cloudBefore}->${cloudAfter}`);
    });

    await check('I11 cloud back to local, and both give word for word the same answer', async () => {
      const byCloud = await say('how balmy is it in there');
      await open('/settings');
      await developer();
      await see(/Cloud AI Selected/);
      await choose('Local AI'); // no privacy text: nothing leaves the laptop
      const [, cloudBefore] = await counts();
      const byLocal = await say('how balmy is it in there');
      assert(byCloud.understood_by === 'cloud_model' && byLocal.understood_by === 'local_model', JSON.stringify([byCloud, byLocal]));
      assert(TOASTY.test(byLocal.reply) && byLocal.reply === byCloud.reply && byLocal.intent === byCloud.intent, JSON.stringify([byCloud.reply, byLocal.reply]));
      assert((await counts())[1] === cloudBefore, 'local mode asked the cloud');
    });

    await check('I12 automatic mode asks the ready local AI first and leaves the cloud alone', async () => {
      await choose('Automatic', { confirm: true }); // it may use the cloud here, so the privacy text comes first
      await open('/jarvis');
      await seeDots(/^Local AI: (available|not checked yet) \| Cloud AI: (available|not checked yet)$/);
      const [localBefore, cloudBefore] = await counts();
      const r = await say('how balmy is it in there');
      assert(r.understood_by === 'local_model' && !r.fallback && TOASTY.test(r.reply), JSON.stringify(r));
      const [localAfter, cloudAfter] = await counts();
      assert(localAfter === localBefore + 1 && cloudAfter === cloudBefore, `local +${localAfter - localBefore}, cloud +${cloudAfter - cloudBefore}`);
    });

    await check('I13 when the local AI is too slow, automatic mode asks the cloud once, within the time the app waits', async () => {
      await open('/jarvis');
      const [localBefore, cloudBefore] = await counts();
      const started = Date.now();
      await type('Think slowly about the house');
      await see(/Understood by the cloud AI because the local AI was too slow · facts from the house sensors/);
      const took = Date.now() - started;
      const [localAfter, cloudAfter] = await counts();
      assert(localAfter === localBefore + 1 && cloudAfter === cloudBefore + 1, `local +${localAfter - localBefore}, cloud +${cloudAfter - cloudBefore}`);
      assert(took < 8000, `${took} ms`);
      const api = await say('think slowly about the house'); // and through the API, with the reason
      assert(api.understood_by === 'cloud_model' && api.fallback?.reason === 'timeout', JSON.stringify(api));
    });

    await check('I14 a slow model in automatic mode does not hold up a fire alarm or the app', async () => {
      const slow = say('think slowly about the house'); // the local AI takes 4 seconds, then the cloud is asked
      await until('the local AI to get the question', async () => (await localAsked()).slice(-1)[0] === 'think slowly about the house', 2000);
      const quick = Date.now();
      const state = await server('/api/state');
      const rules = await say('what is the temperature');
      assert(state.status === 200 && rules.understood_by === 'rules' && Date.now() - quick < 1500, `${Date.now() - quick} ms`);
      beat({ flame: true, gas_level: 8 });
      let alarmFirst = false;
      await until('the critical fire alert', async () => {
        const found = (await server('/api/alerts?open=true')).body.some((a) => a.type === 'fire' && a.severity === 'critical');
        if (found) alarmFirst = !(await Promise.race([slow.then(() => true), sleep(0).then(() => false)]));
        return found;
      }, 3000);
      assert(alarmFirst, 'the fire alert waited for the models');
      const answer = await slow;
      assert(answer.understood_by === 'cloud_model' && answer.reply.startsWith('Danger: the flame sensor is detecting a flame'), answer.reply);
      beat({ flame: false, gas_level: 8 });
    });

    await check('I15 earlier answers keep the label of the model that chose them after the mode changes', async () => {
      await restart({ settings: BOTH, cloud: true });
      await normal();
      await open('/jarvis');
      await seeDots(/^Local AI: (available|not checked yet) \| Cloud AI: off$/);
      await type('How balmy is it in there?');
      await see(/Understood by the local AI · facts from the house sensors/);
      await page.click('tab', 'Home'); // Stage 2.5: no mode button on the Jarvis screen; Settings from Home keeps the chat
      await page.click('button', 'Settings');
      await developer();
      await see(/Local AI Selected/i);
      await choose('Cloud AI', { confirm: true });
      await page.click('button', 'Close');
      await page.click('tab', 'Jarvis');
      await seeDots(/^Local AI: off \| Cloud AI: (available|not checked yet)$/);
      await type('How balmy is it in there?');
      await see(/Understood by the cloud AI · facts from the house sensors/);
      assert((await notes('Understood by the local AI')) === 1 && (await notes('Understood by the cloud AI')) === 1, 'an earlier answer was labelled again');
      const replies = await page.eval(`document.body.innerText.split('The temperature is 24.1°C').length - 1`);
      assert(replies === 2, `${replies} answers`); // one each: none twice, none lost
      await page.shot('jarvis-mode-labels-phone');
    });

    await check('I16 the cloud usage limit is kept when the mode changes', async () => {
      assert((await mode()).selected === 'cloud', 'not in cloud mode');
      const limited = await say('use up the cloud limit');
      assert(limited.reply.startsWith('Sorry, I did not understand that, and the cloud AI usage limit has been reached'), limited.reply);
      const [, cloudBefore] = await counts();
      for (const m of ['local', 'rules', 'auto', 'cloud']) assert((await put({ mode: m })).status === 200, m);
      const again = await say('how balmy is it in there');
      assert(again.reply === limited.reply, again.reply);
      const info = await mode();
      assert(info.providers.cloud.problem === 'rate_limited' && info.providers.cloud.usage.rate_limited >= 2, JSON.stringify(info.providers.cloud));
      assert((await counts())[1] === cloudBefore, 'the cloud was asked again during its wait');
      await open('/settings');
      await developer();
      await see(/Cloud AI · GPT-OSS 20B Usage limit reached · try again later/);
    });

    await check('I17 rules only: no model is asked, commands still work, and the choice is kept after a restart', async () => {
      await open('/settings');
      await developer();
      await choose('Built-in rules only');
      await open('/jarvis');
      await seeDots(/^Local AI: off \| Cloud AI: off$/);
      const before = await counts();
      const r = await say('how balmy is it in there');
      assert(r.reply === UNKNOWN && r.understood_by === 'rules', JSON.stringify(r));
      commands().length = 0;
      await type('Turn on the fan');
      await see(/I sent the command to turn on the fan\. It is not confirmed yet\./);
      await until('the fan command at the board', async () => commands().some(([topic, payload]) => topic === 'home/actuator/fan/command' && payload.action === 'on'));
      assert(JSON.stringify(await counts()) === JSON.stringify(before), 'a model was asked in rules mode');
      await restart({ settings: BOTH, cloud: true, clean: false }); // like a real restart: the saved settings stay
      const info = await mode();
      assert(info.selected === 'rules' && info.stored === 'rules' && info.configured === 'local', JSON.stringify(info));
      await normal();
      await open('/jarvis');
      await seeDots(/^Local AI: off \| Cloud AI: off$/);
    });

    await check('I18 with neither model able to answer, Jarvis says so, and then the local AI comes back by itself', async () => {
      await restart({ settings: { ...BOTH, HOME_LLM_MODE: 'auto' }, cloud: true });
      await normal();
      await put({ mode: 'cloud' });
      await say('use up the cloud limit'); // the pretend Groq answers 429: the cloud waits 2 minutes
      await put({ mode: 'auto' });
      await stop('fake-ollama');
      const both = await say('how balmy is it in there');
      assert(both.reply.startsWith('Sorry, I did not understand that, and neither the local AI nor the cloud AI could answer right now'), both.reply);
      assert(!/°C/.test(both.reply), 'it guessed a reading');
      commands().length = 0;
      await server('/api/actuators/fan', { action: 'on' });
      await until('the fan command', async () => commands().some(([topic]) => topic === 'home/actuator/fan/command'));
      await open('/settings');
      await developer();
      await see(/Local AI · Qwen3 1\.7B (Not running · start Ollama|Starting).*Usage limit reached/);
      await startFakeOllama();
      let back = null;
      await until('the local AI to answer again', async () => {
        await sleep(1900); // it is checked again in the background, at most every 15 seconds
        const r = await say('how balmy is it in there');
        if (r.understood_by === 'local_model') back = r;
        return back !== null;
      }, 45_000);
      assert(TOASTY.test(back.reply), back.reply);
    });

    await check('I19 without automatic fallback permission, a local problem is never sent to the cloud, and the app cannot allow it', async () => {
      await restart({ settings: { ...BOTH, HOME_LLM_MODE: 'auto', HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED: 'false' }, cloud: true });
      await normal();
      await open('/jarvis');
      await seeDots(/Cloud AI: off$/);
      await stop('fake-ollama');
      const cloudBefore = (await cloudAsked()).length;
      const r = await say('how balmy is it in there');
      assert(r.reply.startsWith('Sorry, I did not understand that, and the local AI is not available right now'), r.reply);
      assert((await cloudAsked()).length === cloudBefore, 'the cloud was asked without fallback permission');
      const refused = await put({ mode: 'auto', auto_cloud_fallback_allowed: true });
      assert(refused.status === 422, JSON.stringify(refused));
      await startFakeOllama();
    });

    await check('I20 the mode needs the token, only known modes are accepted, and the server decides what is allowed', async () => {
      await restart({ settings: { ...BOTH, HOME_LLM_CLOUD_ALLOWED: 'false', HOME_LLM_MODE_CHANGES_PER_MINUTE: '2' }, cloud: true });
      await normal();
      assert((await put({ mode: 'local' }, null)).status === 401 && (await put({ mode: 'local' }, 'wrong-token')).status === 401, 'no token');
      for (const body of [{ mode: 'clever' }, { mode: 'cloud', cloud_allowed: true }, { mode: 'cloud', api_key: 'gsk_x' }, {}]) {
        assert((await put(body)).status === 422, JSON.stringify(body));
      }
      const cloud = await put({ mode: 'cloud' });
      assert(cloud.status === 403 && cloud.body.reason === 'cloud_not_allowed', JSON.stringify(cloud));
      await open('/settings');
      await developer();
      await see(/Cloud AI GPT-OSS 20B through Groq Requires internet\. Eligible questions are sent to Groq\. Cloud processing is not allowed on the server \(HOME_LLM_CLOUD_ALLOWED\)\./);
      const disabled = await page.eval(`[...document.querySelectorAll('[role="radio"]')].find((e) => e.getAttribute('aria-label') === 'Cloud AI')?.getAttribute('aria-disabled')`);
      assert(disabled === 'true', `the cloud choice is not disabled: ${disabled}`);
      // A change the server refuses (here: too many changes) is shown as not changed, with the server's real mode.
      assert((await put({ mode: 'rules' })).status === 200, 'second change'); // the refused one above was the first
      await see(/Local AI Selected/); // the page loaded before the change above
      await page.click('radio', 'Built-in rules only');
      await see(/Not changed\. Too many requests\. Wait a moment\./);
      await see(/Built-in rules only Selected/); // read again: the server already had rules from the change above
      assert((await mode()).selected === 'rules', 'the server mode changed');
      await page.shot('settings-intelligence-refused-phone', { fullPage: true });
    });

    await check('I21 the intelligence settings and the Jarvis mode line fit every supported width', async () => {
      await restart({ settings: BOTH, cloud: true });
      await normal();
      const problems = [];
      try {
        for (const width of [320, 360, 390, 768, 1280]) {
          await page.size(width, 800);
          await open('/settings');
          await developer();
          await see(/Local AI Selected/);
          await page.click('radio', 'Cloud AI'); // with the privacy text open, the longest the section gets
          await see(/Before you use Cloud AI/);
          problems.push(...(await problemsOnPage()).map((p) => `${width}px /settings: ${p}`));
          if ([320, 1280].includes(width)) await page.shot(`size-${width}-settings-intelligence`, { fullPage: true });
          await page.click('button', 'Cancel');
          await open('/jarvis');
          await seeDots(/^Local AI: (available|not checked yet) \| Cloud AI: off$/);
          // Stage 2.5: the header buttons and the two AI dots instead of the mode line. The example chips under the chat
          // scroll sideways on purpose, and were there before.
          const buttons = await page.eval(`[...document.querySelectorAll('[role="button"]')].filter((e) => ['Conversation history', 'New conversation'].includes(e.getAttribute('aria-label'))).map((e) => { const b = e.getBoundingClientRect(); return { left: b.left, right: b.right, height: b.height, width: innerWidth }; })`);
          if (buttons.length !== 2) problems.push(`${width}px /jarvis: header buttons ${buttons.length}`);
          for (const button of buttons) if (button.left < -0.5 || button.right > button.width + 0.5 || button.height < 47.5) problems.push(`${width}px /jarvis: a header button ${JSON.stringify(button)}`);
          if (await page.eval('document.documentElement.scrollWidth > innerWidth')) problems.push(`${width}px /jarvis: the page scrolls sideways`);
        }
      } finally {
        await page.size(390, 844);
      }
      assert(problems.length === 0, problems.slice(0, 8).join('\n   '));
    });
  } finally {
    await stop('fake-ollama');
    await stop('fake-groq');
    await restart();
  }
}
