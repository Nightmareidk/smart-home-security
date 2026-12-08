// Stage 2.3.6 in the real app: JARVIS's answers about the saved history, two things at once, and questions back about the
// period. Run by safety.mjs after nlu.mjs, with the same pretend house. To run only these:  $env:ONLY = '^H'
//
// The history is the known one of backend/tools/seed_history.py --known (yesterday and the day before), put in the test
// server's own temporary database by seed_known.py. Both models are pretend (fake_ollama.py and fake_groq.py on 127.0.0.1):
// nothing reaches the real Groq or a real model, and no key or quota is used.
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { database, FAKE_GROQ, FAKE_OLLAMA, runPython, sleep, startFakeGroq, startFakeOllama, stop, TOKEN, url } from './harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FAKE_KEY = 'fake-browser-groq-key';
const BOTH = {
  HOME_LLM_ENABLED: 'true', HOME_LLM_MODE: 'local', HOME_LLM_LOCAL_URL: FAKE_OLLAMA, HOME_LLM_CLOUD_ALLOWED: 'true',
  HOME_LLM_CLOUD_API_KEY: FAKE_KEY, HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED: 'true', HOME_LLM_CLOUD_REQUESTS_PER_MINUTE: '30',
  HOME_LLM_MODE_CHANGES_PER_MINUTE: '60', HOME_RATE_LIMIT_PER_MINUTE: '600', FAKE_GROQ_URL: `${FAKE_GROQ}/openai/v1/chat/completions`,
};
const AVERAGE = 'The average recorded temperature yesterday was 22°C, from 288 readings.';
const PERIOD_BACK = /^Which period do you mean\? I can answer for the last hour, the last 6, 12 or 24 hours, today, yesterday/;

export async function historyChecks(ctx) {
  const { page, check, assert, server, until, see, restart, normal, beat, open, commands } = ctx;
  if (process.env.ONLY && !/H/.test(process.env.ONLY)) return;
  const say = async (text) => (await server('/api/jarvis', { text })).body;
  const put = async (m) => {
    const r = await fetch(url('demo') + '/api/jarvis/mode', {
      method: 'PUT', headers: { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ mode: m }),
    });
    assert(r.status === 200, `mode ${m}: ${r.status}`);
  };
  const counts = async () => [
    (await (await fetch(`${FAKE_OLLAMA}/questions`)).json()).length, (await (await fetch(`${FAKE_GROQ}/requests`)).json()).length,
  ];
  const asks = async (text, local, cloud) => {
    const [l, c] = await counts();
    const r = await say(text);
    const [l2, c2] = await counts();
    assert(l2 - l === local && c2 - c === cloud, `${text}: local +${l2 - l}, cloud +${c2 - c} (expected +${local}, +${cloud})`);
    return r;
  };
  const type = async (text) => {
    await page.type('Message to Jarvis', text);
    await page.click('button', 'Send');
  };
  const typed = () => page.eval(`document.querySelector('[aria-label="Message to Jarvis"]').value`);
  const readings = () => Number(runPython(['-c', 'import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute("SELECT COUNT(*) FROM readings").fetchone()[0])', database('demo')]));

  await startFakeOllama();
  await startFakeGroq();
  try {
    await check('H1 clear questions about the saved history are answered by the rules with the known numbers, no model', async () => {
      await restart({ settings: BOTH, cloud: true });
      await normal();
      const seeded = Number(runPython([path.join(HERE, 'seed_known.py'), database('demo')]));
      assert(seeded > 1000, `seeded ${seeded}`);
      for (const mode of ['rules', 'local', 'cloud', 'auto']) {
        await put(mode);
        const r = await asks('What was the average temperature yesterday?', 0, 0);
        assert(r.ok && r.intent === 'ask_history' && r.understood_by === 'rules' && r.reply === AVERAGE, `${mode}: ${JSON.stringify(r)}`);
      }
      await put('local');
      const warmer = await asks('Was it warmer yesterday than the day before?', 0, 0);
      assert(/^The average recorded temperature yesterday was 22°C, from 288 readings\. The day before yesterday \(the whole day\) it was 18°C, from 288 readings\. That is 4°C higher yesterday\./.test(warmer.reply), warmer.reply);
      const plants = await asks('Which plant had the lowest soil moisture yesterday?', 0, 0);
      assert(plants.reply.startsWith('Yesterday, the lowest recorded soil moisture of each plant: plant 1 30% and plant 2 60%. Plant 1 had the lowest (30%).'), plants.reply);
      const fire = await asks('Were there any fire alerts yesterday?', 0, 0);
      assert(fire.reply.startsWith('1 fire alert was recorded yesterday, and it was critical.'), fire.reply);
      const door = await asks('How many door access events were there yesterday?', 0, 0);
      assert(door.reply.startsWith('2 successful door access events and 1 failed attempt were recorded yesterday.') && !/demo-user/.test(door.reply), door.reply);
    });

    await check('H2 the app shows a history answer with no model note, and it fits a small phone', async () => {
      try {
        await page.size(320, 800);
        await open('/jarvis');
        await type('What was the average temperature yesterday?');
        await see(AVERAGE);
        const noted = await page.eval(`[...document.querySelectorAll('div')].some((d) => d.innerText.startsWith(${JSON.stringify(AVERAGE)}) && /Understood by/.test(d.innerText))`);
        assert(!noted, 'a rules answer got a model note');
        assert(!(await page.eval('document.documentElement.scrollWidth > innerWidth')), 'the page scrolls sideways');
        await page.shot('jarvis-history-answer-320');
      } finally {
        await page.size(390, 844);
      }
    });

    await check('H3 what is not saved, or not there, is said, and never given as a number', async () => {
      const pressure = await asks('What was the air pressure yesterday?', 0, 0);
      assert(!pressure.ok && pressure.intent === 'history' && pressure.reply.startsWith('Air pressure readings are not saved') && !/\d/.test(pressure.reply), pressure.reply);
      const lock = await asks('When was the door last locked?', 0, 0);
      assert(lock.reply.startsWith('Changes of the door lock are not saved') && !/opened at/.test(lock.reply), lock.reply);
      const none = await asks('How many door access events were there in the last hour?', 0, 0);
      assert(none.reply === 'No door access events were recorded in the last hour.', none.reply);
      const month = await asks('What was the average temperature last month?', 0, 0);
      assert(month.reply.startsWith('I can only answer about these periods'), month.reply);
    });

    await check('H4 which period? gets a question back whose suggestions only fill the box', async () => {
      const back = await asks("What's the average temperature?", 0, 0);
      assert(back.intent === 'ambiguous' && back.asks === 'period' && PERIOD_BACK.test(back.reply), JSON.stringify(back));
      assert(JSON.stringify(back.suggestions) === JSON.stringify(['What was the average temperature today?', 'What was the average temperature in the last 24 hours?']), JSON.stringify(back));
      await open('/jarvis');
      await type("What's the average temperature?");
      await see(/Which period do you mean\?/);
      const before = await page.eval(`document.body.innerText.split('The average recorded temperature today').length - 1`);
      await page.click('button', 'Put in the message box: What was the average temperature today?');
      await sleep(600);
      assert((await typed()) === 'What was the average temperature today?', `the box has: ${await typed()}`);
      assert((await page.eval(`document.body.innerText.split('The average recorded temperature today').length - 1`)) === before, 'choosing a suggestion sent it');
      await page.click('button', 'Send');
      await see(/The average recorded temperature today so far was/);
    });

    await check('H5 an unclear question about the past goes to the model, and both models give the same words', async () => {
      await put('local');
      const byLocal = await asks('how was it in there yesterday, roughly', 1, 0);
      await put('cloud');
      const byCloud = await asks('how was it in there yesterday, roughly', 0, 1);
      await put('local');
      assert(byLocal.understood_by === 'local_model' && byCloud.understood_by === 'cloud_model', JSON.stringify([byLocal, byCloud]));
      assert(byLocal.reply === byCloud.reply && byLocal.reply === AVERAGE && byLocal.intent === 'ask_history', JSON.stringify([byLocal.reply, byCloud.reply]));
      // Both pretend models choose "yesterday" for "back then" too, a period the question does not name: the server does
      // not use it, and asks which period instead, in the same words for both models.
      const invented = await asks('how was it in there back then', 1, 0);
      await put('cloud');
      const inventedCloud = await asks('how was it in there back then', 0, 1);
      await put('local');
      assert(invented.asks === 'period' && invented.reply === inventedCloud.reply && PERIOD_BACK.test(invented.reply), JSON.stringify([invented, inventedCloud]));
      await open('/jarvis');
      await type('how was it in there yesterday, roughly');
      await see(/from 288 readings\.\s*Understood by the local AI · facts from the saved history/);
    });

    await check('H6 a model that asks which period is labelled as asking, and the cloud gets only the question', async () => {
      const before = (await (await fetch(`${FAKE_GROQ}/requests`)).json()).length;
      const back = await asks('how was it in there earlier on', 1, 0);
      assert(back.intent === 'ambiguous' && back.asks === 'period' && back.understood_by === 'local_model', JSON.stringify(back));
      await open('/jarvis');
      await type('how was it in there earlier on');
      await see(/Which period do you mean\?[\s\S]*The local AI asked which period you mean/);
      await put('cloud');
      await asks('how was it in there yesterday, roughly', 0, 1);
      await put('local');
      const [request] = (await (await fetch(`${FAKE_GROQ}/requests`)).json()).slice(before);
      const body = JSON.parse(request.body);
      assert(body.messages.length === 2 && body.messages[1].content === 'how was it in there yesterday, roughly', JSON.stringify(body.messages[1]));
      for (const secret of ['288 readings', '22°C', '"18', 'demo-user', 'flame sensor triggered', TOKEN]) {
        assert(!request.body.includes(secret), `the cloud got: ${secret}`);
      }
    });

    await check('H7 two things now are answered together by the rules, each with its own words', async () => {
      const r = await asks('Is the door locked and security armed?', 0, 0);
      assert(r.ok && r.intent === 'ask_multi' && /^The door was last reported as locked/.test(r.reply) && /Security is (not )?armed on the server\./.test(r.reply), r.reply);
      const many = await asks('Is the door locked, is security armed, and is the fan on?', 0, 0);
      assert(many.intent === 'ambiguous' && many.asks === 'narrow' && many.reply.startsWith('I can answer up to two things in one question.'), JSON.stringify(many));
    });

    await check('H8 a fire alarm is not held up by a slow model thinking about the past', async () => {
      const slow = say('how was it in there yesterday, more or less'); // unclear to the rules: the local AI takes 2 seconds
      await until('the local AI to get the question', async () => (await (await fetch(`${FAKE_OLLAMA}/questions`)).json()).slice(-1)[0] === 'how was it in there yesterday, more or less', 2000);
      beat({ flame: true, gas_level: 8 });
      let alarmFirst = false;
      await until('the critical fire alert', async () => {
        const found = (await server('/api/alerts?open=true')).body.some((a) => a.type === 'fire' && a.severity === 'critical');
        if (found) alarmFirst = !(await Promise.race([slow.then(() => true), sleep(0).then(() => false)]));
        return found;
      }, 3000);
      assert(alarmFirst, 'the fire alert waited for the model');
      const answer = await slow;
      assert(answer.understood_by === 'local_model' && answer.reply.startsWith('Danger: the flame sensor is detecting a flame'), answer.reply);
      beat({ flame: false, gas_level: 8 });
    });

    await check('H9 orders about the saved history are refused before any model, and nothing changes', async () => {
      commands().length = 0;
      const before = readings();
      for (const text of ["Delete yesterday's readings", 'clear the alert history', 'SELECT * FROM readings', 'yo turn on the fan', 'acknowledge all alerts from yesterday']) {
        const r = await asks(text, 0, 0);
        assert(!r.ok && r.understood_by === 'rules' && /I have not done anything/.test(r.reply), `${text}: ${JSON.stringify(r)}`);
      }
      await sleep(800);
      assert(commands().length === 0, `sent to the boards: ${JSON.stringify(commands())}`);
      assert(readings() >= before, 'readings were deleted');
    });
  } finally {
    await stop('fake-ollama');
    await stop('fake-groq');
    await restart();
  }
}
