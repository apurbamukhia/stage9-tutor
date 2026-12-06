// A local credits server for the app's own tests (tests/test_premium.py) and for trying things by hand:
// the real Worker code and a real local database (Miniflare), with a fake OpenRouter that always answers.
// Prints one JSON line {"url": ...} when ready, and stops when its input is closed.
//   node server/test/dev_server.mjs
import http from 'node:http';
import net from 'node:net';
import { readFileSync } from 'node:fs';
import { Miniflare } from 'miniflare';

const ADMIN_KEY = process.env.S9_ADMIN_KEY || 'local-admin-key-0123456789abcdef';
// Also a fake Razorpay (payment links; POST /control/pay/<id> marks one paid) and OpenRouter's /key and /credits.
const links = {};
let nLinks = 0;
const ai = http.createServer((req, res) => {
  let raw = '';
  req.on('data', (c) => { raw += c; });
  req.on('end', () => {
    const json = (code, obj) => { res.writeHead(code, { 'content-type': 'application/json' }); res.end(JSON.stringify(obj)); };
    // A fake Google token endpoint: the code is 'ok:<email>:<nonce>' (the test plays the browser).
    if (req.method === 'POST' && req.url === '/google/token') {
      const form = new URLSearchParams(raw);
      const [ok, email, nonce] = String(form.get('code') || '').split(':');
      if (ok !== 'ok' || !email || form.get('client_secret') !== 'local-google-secret') return json(400, { error: 'invalid_grant' });
      const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
      const claims = { iss: 'https://accounts.google.com', aud: 'local-google-client', sub: `sub-${email}`, email, email_verified: true,
        name: 'Local Parent', nonce, exp: Math.floor(Date.now() / 1000) + 3600 };
      return json(200, { id_token: `${b64({ alg: 'RS256' })}.${b64(claims)}.sig`, access_token: 'x' });
    }
    if (req.url === '/or/key') return json(200, { data: { usage: 0.5, usage_daily: 0.05, usage_weekly: 0.35, usage_monthly: 0.4, limit: null, limit_remaining: null } });
    if (req.url === '/or/credits') return json(200, { data: { total_credits: 5, total_usage: 0.5 } });
    if (req.method === 'POST' && req.url === '/rzp/payment_links') {
      const b = JSON.parse(raw || '{}');
      const id = `plink_dev${++nLinks}`;
      links[id] = { id, amount: b.amount, amount_paid: 0, currency: b.currency, status: 'created', short_url: `https://rzp.io/rzp/${id}`, payments: null };
      return json(200, links[id]);
    }
    let m = req.url.match(/^\/rzp\/payment_links\/(\w+)$/);
    if (m && links[m[1]]) return json(200, links[m[1]]);
    m = req.url.match(/^\/control\/pay\/(\w+)$/);
    if (m && links[m[1]]) {
      Object.assign(links[m[1]], { status: 'paid', amount_paid: links[m[1]].amount, payments: [{ payment_id: `pay_${m[1]}` }] });
      return json(200, links[m[1]]);
    }
    if (req.url.startsWith('/rzp/') || req.url.startsWith('/or/') || req.url.startsWith('/control/')) return json(404, {});
    const body = JSON.parse(raw || '{}');
    const last = body.messages ? body.messages[body.messages.length - 1] : {};
    const text = typeof last.content === 'string' ? last.content : 'your picture';
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ model: body.model, choices: [{ message: { content: `Tutor (${body.model}): hint about "${text}"` }, finish_reason: 'stop' }],
      usage: { prompt_tokens: 100, completion_tokens: 20, cost: text.includes('free') ? 0 : 0.001 } }));
  });
});
await new Promise((r) => ai.listen(0, '127.0.0.1', r));

// The server's public address has to be known before it starts (Google sends the browser back to it).
const port = await new Promise((resolve) => { const t = net.createServer(); t.listen(0, '127.0.0.1', () => { const p = t.address().port; t.close(() => resolve(p)); }); });
const mf = new Miniflare({
  modules: true,
  modulesRules: [{ type: 'ESModule', include: ['**/*.js'] }],
  scriptPath: new URL('../src/index.js', import.meta.url).pathname,
  compatibilityDate: '2026-08-01',
  d1Databases: ['DB', 'LESSONS'],
  host: '127.0.0.1',
  port,
  bindings: { ADMIN_KEY, TOKEN_SECRET: 'local-token-secret-0123456789abcdef0123', OPENROUTER_KEY: 'sk-or-local',
    OPENROUTER_URL: `http://127.0.0.1:${ai.address().port}/chat`,
    OPENROUTER_API: `http://127.0.0.1:${ai.address().port}/or`, OPENROUTER_MGMT_KEY: 'sk-or-local-mgmt',
    RAZORPAY_API: `http://127.0.0.1:${ai.address().port}/rzp`, RAZORPAY_KEY_ID: 'rzp_test_local', RAZORPAY_KEY_SECRET: 'local-rzp-secret',
    GOOGLE_CLIENT_ID: 'local-google-client', GOOGLE_CLIENT_SECRET: 'local-google-secret',
    GOOGLE_TOKEN_URL: `http://127.0.0.1:${ai.address().port}/google/token`, PUBLIC_URL: `http://127.0.0.1:${port}` },
});
const db = await mf.getD1Database('DB');
const lessonsSchema = readFileSync(new URL('../lessons_schema.sql', import.meta.url), 'utf8').replace(/--.*$/gm, '').split(';').map((s) => s.trim()).filter(Boolean);
const schema = readFileSync(new URL('../schema.sql', import.meta.url), 'utf8').replace(/--.*$/gm, '').split(';').map((s) => s.trim()).filter(Boolean);
for (const stmt of schema) await db.prepare(stmt).run();
const ldb = await mf.getD1Database('LESSONS');
for (const stmt of lessonsSchema) await ldb.prepare(stmt).run();
const url = (await mf.ready).toString().replace(/\/$/, '');
process.stdout.write(JSON.stringify({ url, admin_key: ADMIN_KEY, fake: `http://127.0.0.1:${ai.address().port}` }) + '\n');

process.stdin.resume();
process.stdin.on('end', async () => { await mf.dispose(); ai.close(); process.exit(0); });
