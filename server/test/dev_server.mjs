// A local credits server for the app's own tests (tests/test_premium.py) and for trying things by hand:
// the real Worker code and a real local database (Miniflare), with a fake OpenRouter that always answers.
// Prints one JSON line {"url": ...} when ready, and stops when its input is closed.
//   node server/test/dev_server.mjs
import http from 'node:http';
import { readFileSync } from 'node:fs';
import { Miniflare } from 'miniflare';

const ADMIN_KEY = process.env.S9_ADMIN_KEY || 'local-admin-key-0123456789abcdef';
const ai = http.createServer((req, res) => {
  let raw = '';
  req.on('data', (c) => { raw += c; });
  req.on('end', () => {
    const body = JSON.parse(raw || '{}');
    const last = body.messages ? body.messages[body.messages.length - 1] : {};
    const text = typeof last.content === 'string' ? last.content : 'your picture';
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ model: body.model, choices: [{ message: { content: `Tutor (${body.model}): hint about "${text}"` }, finish_reason: 'stop' }],
      usage: { prompt_tokens: 100, completion_tokens: 20, cost: text.includes('free') ? 0 : 0.001 } }));
  });
});
await new Promise((r) => ai.listen(0, '127.0.0.1', r));

const mf = new Miniflare({
  modules: true,
  scriptPath: new URL('../src/index.js', import.meta.url).pathname,
  compatibilityDate: '2026-08-01',
  d1Databases: ['DB'],
  host: '127.0.0.1',
  port: 0,
  bindings: { ADMIN_KEY, TOKEN_SECRET: 'local-token-secret-0123456789abcdef0123', OPENROUTER_KEY: 'sk-or-local',
    OPENROUTER_URL: `http://127.0.0.1:${ai.address().port}/chat` },
});
const db = await mf.getD1Database('DB');
const schema = readFileSync(new URL('../schema.sql', import.meta.url), 'utf8').replace(/--.*$/gm, '').split(';').map((s) => s.trim()).filter(Boolean);
for (const stmt of schema) await db.prepare(stmt).run();
const url = (await mf.ready).toString().replace(/\/$/, '');
process.stdout.write(JSON.stringify({ url, admin_key: ADMIN_KEY }) + '\n');

process.stdin.resume();
process.stdin.on('end', async () => { await mf.dispose(); ai.close(); process.exit(0); });
