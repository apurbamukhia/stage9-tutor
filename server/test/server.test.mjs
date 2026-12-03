// Tests for the Stage 9 credits server: the real Worker code, a real local D1 (Miniflare) and a fake OpenRouter.
// Run: cd server && npm test
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { Miniflare } from 'miniflare';

const ADMIN = 'admin-key-for-tests-only-0123456789';
const SECRET = 'token-secret-for-tests-only-0123456789abcdef';
let mf, fake, fakeUrl;
const ai = { cost: 0.0004, fail: false, calls: [] };

const hex = (s) => createHash('sha256').update(s).digest('hex');

async function call(path, { method = 'GET', body, token, admin } = {}) {
  const headers = { 'content-type': 'application/json' };
  if (token) headers.authorization = `Bearer ${token}`;
  if (admin) headers['x-admin-key'] = admin;
  const res = await mf.dispatchFetch(`http://localhost${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  return { status: res.status, data: await res.json() };
}
const hello = (win, board) => call('/v1/hello', { method: 'POST', body: { win, board, app_version: '0.16.0' } });
const setModels = async (extra = {}) => {
  const s = (await call('/v1/admin/settings', { admin: ADMIN })).data;
  s.levels = s.levels.map((l) => ({ ...l, model: `test/${l.id}` }));
  return call('/v1/admin/settings', { method: 'PUT', admin: ADMIN, body: { ...s, ...extra } });
};
const say = (token, level = 'standard', text = 'What is 3 + 4?') =>
  call('/v1/chat', { method: 'POST', token, body: { level, messages: [{ role: 'user', content: text }] } });

before(async () => {
  fake = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (c) => { raw += c; });
    req.on('end', () => {
      const body = JSON.parse(raw);
      ai.calls.push({ auth: req.headers.authorization, body });
      if (ai.fail) { res.writeHead(500, { 'content-type': 'application/json' }); res.end('{"error":{"message":"provider down"}}'); return; }
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ model: body.model, choices: [{ message: { content: 'Try adding them on a number line.' }, finish_reason: 'stop' }],
        usage: { prompt_tokens: 120, completion_tokens: 30, cost: ai.cost } }));
    });
  });
  await new Promise((r) => fake.listen(0, '127.0.0.1', r));
  fakeUrl = `http://127.0.0.1:${fake.address().port}/chat`;
  mf = new Miniflare({
    modules: true,
    scriptPath: new URL('../src/index.js', import.meta.url).pathname,
    compatibilityDate: '2026-08-01',
    d1Databases: ['DB'],
    bindings: { ADMIN_KEY: ADMIN, TOKEN_SECRET: SECRET, OPENROUTER_KEY: 'sk-or-test', OPENROUTER_URL: fakeUrl },
  });
  const db = await mf.getD1Database('DB');
  const schema = readFileSync(new URL('../schema.sql', import.meta.url), 'utf8')
    .replace(/--.*$/gm, '').split(';').map((s) => s.trim()).filter(Boolean);
  for (const stmt of schema) await db.prepare(stmt).run();
  // The default starter credit is now 0; these tests were written with ₹100 for each new computer.
  const s = (await call('/v1/admin/settings', { admin: ADMIN })).data;
  assert.equal(s.starter_paise, 0);
  await call('/v1/admin/settings', { method: 'PUT', admin: ADMIN, body: { ...s, starter_paise: 10000 } });
});

after(async () => { await mf.dispose(); fake.close(); });

test('health', async () => {
  const r = await call('/v1/health');
  assert.equal(r.status, 200);
  assert.equal(r.data.ok, true);
});

test('a new computer gets an account and the starter credit once; a reinstall gets the same account back', async () => {
  const a = await hello(hex('win-A'), hex('board-A'));
  assert.equal(a.status, 200);
  assert.equal(a.data.new_account, true);
  assert.equal(a.data.balance_paise, 10000);
  assert.match(a.data.account, /^S9-[A-Z2-9]{4}-[A-Z2-9]{4}$/);
  const again = await hello(hex('win-A'), hex('board-A'));
  assert.equal(again.data.new_account, false);
  assert.equal(again.data.account, a.data.account);
  assert.equal(again.data.balance_paise, 10000);
  // Windows reinstalled on the same computer: new Windows ID, same board -> same account, no second starter.
  const winNew = await hello(hex('win-A2'), hex('board-A'));
  assert.equal(winNew.data.account, a.data.account);
  assert.equal(winNew.data.new_account, false);
  // Only the Windows ID (board unreadable) still finds it.
  const onlyWin = await hello(hex('win-A2'), undefined);
  assert.equal(onlyWin.data.account, a.data.account);
  // Another computer is a new account.
  const b = await hello(hex('win-B'), hex('board-B'));
  assert.notEqual(b.data.account, a.data.account);
  assert.equal(b.data.new_account, true);
});

test('bad computer IDs and bad tokens are refused', async () => {
  assert.equal((await hello('not-a-hash', undefined)).status, 400);
  assert.equal((await call('/v1/hello', { method: 'POST', body: {} })).status, 400);
  assert.equal((await call('/v1/me')).status, 401);
  const a = await hello(hex('win-C'), hex('board-C'));
  const forged = a.data.account.replace(/.$/, (c) => (c === 'A' ? 'B' : 'A')) + a.data.token.slice(a.data.token.indexOf('.'));
  assert.equal((await call('/v1/me', { token: forged })).status, 401);
  assert.equal((await call('/v1/me', { token: a.data.token })).status, 200);
});

test('a level without a model says it is not ready; admin can set the models', async () => {
  const a = await hello(hex('win-D'), hex('board-D'));
  assert.equal((await say(a.data.token)).status, 503);
  assert.equal((await call('/v1/admin/settings', { admin: 'wrong' })).status, 403);
  const r = await setModels();
  assert.equal(r.status, 200);
  const me = await call('/v1/me', { token: a.data.token });
  assert.ok(me.data.levels.every((l) => l.ready));
});

test('a message is charged OpenRouter cost x margin in paise, and the key and safety prompt are added by the server', async () => {
  await setModels({ margin: 1.5, inr_per_usd: 90 });
  const a = await hello(hex('win-E'), hex('board-E'));
  ai.cost = 0.0004; ai.calls.length = 0;
  const r = await say(a.data.token);
  assert.equal(r.status, 200);
  assert.equal(r.data.reply, 'Try adding them on a number line.');
  // 0.0004 USD x 90 x 100 x 1.5 = 5.4 -> 6 paise (always rounded up)
  assert.equal(r.data.charge_paise, 6);
  assert.equal(r.data.balance_paise, 10000 - 6);
  const sent = ai.calls[0];
  assert.equal(sent.auth, 'Bearer sk-or-test');
  assert.equal(sent.body.model, 'test/standard');
  assert.equal(sent.body.messages[0].role, 'system');
  assert.match(sent.body.messages[0].content, /about 14 years old/);
  assert.equal(sent.body.messages[1].content, 'What is 3 + 4?');
  assert.equal(sent.body.user, a.data.account);
});

test('a message never costs more than the hold, and the hold never exceeds the balance', async () => {
  await setModels({ margin: 1.5, inr_per_usd: 90 });
  const a = await hello(hex('win-F'), hex('board-F'));
  ai.cost = 5; // a huge reply: 67,500 paise, but standard holds at most 300
  const r = await say(a.data.token);
  assert.equal(r.data.charge_paise, 300);
  assert.equal(r.data.balance_paise, 10000 - 300);
});

test('when the AI fails nothing is charged', async () => {
  await setModels();
  const a = await hello(hex('win-G'), hex('board-G'));
  ai.fail = true;
  const r = await say(a.data.token);
  ai.fail = false;
  assert.equal(r.status, 502);
  const me = await call('/v1/me', { token: a.data.token });
  assert.equal(me.data.balance_paise, 10000);
});

test('free models can be charged a test price; at zero the tutor stops', async () => {
  await setModels({ test_price_paise: 4000, starter_paise: 10000 });
  const a = await hello(hex('win-H'), hex('board-H'));
  ai.cost = 0;
  // Best holds 1000 paise; test price 4000 is capped at the hold.
  let r = await say(a.data.token, 'best');
  assert.equal(r.data.charge_paise, 1000);
  for (let i = 0; i < 9; i++) r = await say(a.data.token, 'best');
  assert.equal(r.data.balance_paise, 0);
  r = await say(a.data.token, 'best');
  assert.equal(r.status, 402);
  assert.equal(r.data.error, 'no_credits');
  // The owner adds ₹50: the tutor works again.
  const c = await call('/v1/admin/credit', { method: 'POST', admin: ADMIN, body: { account: a.data.account, paise: 5000, reason: 'test' } });
  assert.equal(c.data.balance_paise, 5000);
  r = await say(a.data.token, 'quick');
  assert.equal(r.status, 200);
  assert.equal(r.data.charge_paise, 100); // quick holds 100
  await setModels({ test_price_paise: 0 });
});

test('pictures only go to levels that can see them', async () => {
  await setModels();
  const a = await hello(hex('win-I'), hex('board-I'));
  ai.cost = 0.0001;
  const pic = [{ role: 'user', content: [{ type: 'text', text: 'Look' }, { type: 'image_url', image_url: { url: 'data:image/png;base64,iVBORw0KGgo=' } }] }];
  const quick = await call('/v1/chat', { method: 'POST', token: a.data.token, body: { level: 'quick', messages: pic } });
  assert.equal(quick.status, 400);
  assert.equal(quick.data.error, 'no_pictures');
  const std = await call('/v1/chat', { method: 'POST', token: a.data.token, body: { level: 'standard', messages: pic } });
  assert.equal(std.status, 200);
});

test('too many messages in a minute are slowed down', async () => {
  await setModels({ rate_per_minute: 3, test_price_paise: 0 });
  const a = await hello(hex('win-J'), hex('board-J'));
  ai.cost = 0.0001;
  for (let i = 0; i < 3; i++) assert.equal((await say(a.data.token, 'quick')).status, 200);
  assert.equal((await say(a.data.token, 'quick')).status, 429);
  await setModels({ rate_per_minute: 20 });
});

test('admin sees accounts, notes and usage; credit cannot make a balance negative', async () => {
  const a = await hello(hex('win-K'), hex('board-K'));
  assert.equal((await call('/v1/admin/credit', { method: 'POST', admin: ADMIN, body: { account: a.data.account, paise: -20000 } })).status, 404);
  assert.equal((await call('/v1/admin/note', { method: 'POST', admin: ADMIN, body: { account: a.data.account, note: 'Mary' } })).status, 200);
  const list = await call('/v1/admin/accounts', { admin: ADMIN });
  const row = list.data.accounts.find((x) => x.id === a.data.account);
  assert.equal(row.note, 'Mary');
  const u = await call('/v1/admin/usage', { admin: ADMIN });
  assert.ok(u.data.messages > 0);
  assert.ok(u.data.cost_usd > 0);
  assert.equal(u.data.stuck_holds, 0);
  assert.equal((await call('/v1/admin/settings', { method: 'PUT', admin: ADMIN, body: { margin: 50 } })).status, 400);
});
