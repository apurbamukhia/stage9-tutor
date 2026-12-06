# CamJr credits server (Premium)

A small program in your own Cloudflare account. It keeps your OpenRouter key, gives each learner
computer an account (with the ₹100 starter credit, once per computer), charges each tutor message from
OpenRouter's own cost × your margin, and stops at zero. Learner apps never see the key.

The server is reached at **https://api.edtonic.com** (a custom domain on the Worker, added in Cloudflare under
*Workers & Pages > the Worker > Settings > Domains & Routes*). The Worker and its database keep the technical name
`stage9-credits` on purpose: renaming them would create a new, empty database. The old
`https://stage9-credits.<account>.workers.dev` address keeps working too, so apps installed before release R
are not cut off.

Cost: Cloudflare's free plan (100,000 requests a day) and OpenRouter's free plan while testing.

## One-time setup (about 20 minutes, no installing)

You make five secrets, store them in GitHub, and press one button. GitHub then builds the server in
your Cloudflare account and tells you its address.

### 1. Cloudflare (free)
1. Sign up at **dash.cloudflare.com** (personal name is fine) and turn on two-step login.
2. On the account home page, copy the **Account ID** (right-hand side, or *Workers & Pages* overview).
   That is secret **CLOUDFLARE_ACCOUNT_ID**.
3. Open *Workers & Pages* once and choose your free **workers.dev** subdomain when asked
   (e.g. `yourname`). The server's first address will be `https://stage9-credits.yourname.workers.dev`; then add your own domain (see above).
4. *My Profile > API Tokens > Create Token* > template **Edit Cloudflare Workers** > *Use template*.
   Under **Permissions** click *Add more* and add **Account · D1 · Edit**. Continue, create, copy the token.
   That is secret **CLOUDFLARE_API_TOKEN** (shown only once).

### 2. OpenRouter (free plan for now)
1. Sign up at **openrouter.ai** and turn on two-step login.
2. *Settings > API Keys > Create Key*, name it `stage9-credits`. Give it a **credit limit** (e.g. $5) so a
   mistake can never spend more. Copy it: secret **OPENROUTER_KEY** (shown only once).

### 3. Two keys you make up
Make two long random passwords (a password manager can generate them):
- **ADMIN_KEY** – at least 24 characters. CamJr Studio uses it to look after accounts. Keep a copy:
  you will type it into Studio.
- **TOKEN_SECRET** – at least 32 characters. Only the server uses it. Never change it later
  (changing it signs every learner computer out and they reconnect by themselves, but avoid it).

### 4. Put the five secrets in GitHub
Your GitHub repository > *Settings > Secrets and variables > Actions > New repository secret*,
once for each: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `OPENROUTER_KEY`, `ADMIN_KEY`, `TOKEN_SECRET`.
Secrets are never shown in the logs, even though the repository is public.

### 5. Deploy
*Actions > Deploy credits server > Run workflow*. After about two minutes the run's summary shows the
address (the workers.dev one; the custom domain is added in Cloudflare). Open `<address>/v1/health` in a browser: it
says `"ok": true`.

### 6. Connect CamJr Studio
*Settings > Premium credits*: paste the address and the admin key, **Save**, **Test connection**.
Then **Levels and prices...**: choose one model for each subject (Mathematics, English, Science) in each
level - Lite, Standard and Premium (**Fill in suggested models** puts in the owner's table) - set what
learners pay (OpenRouter's cost × the multiplier, 2.5 by default) and, while testing with free models, a
**test price** so balances still go down.

Learners' computers (CamJr) use the owner's server address built into the app, or the address the Studio
publishes with its content. *Settings > Premium tutor > Connect / check credits* connects one and shows its
balance.

Run the workflow again whenever the server code changes; accounts and balances are kept.

## Doing it from your own computer instead
Needs Node.js 22. In this folder: `npm install`, `npx wrangler login`, `npx wrangler d1 create stage9-credits`
(paste the id into `wrangler.toml`), `npx wrangler d1 execute stage9-credits --remote --file=schema.sql`,
`npx wrangler deploy`, then `npx wrangler secret put` for `OPENROUTER_KEY`, `ADMIN_KEY` and `TOKEN_SECRET`.

## For developers
- `npm test` runs the server on a local database with a fake OpenRouter (Miniflare).
- `node test/dev_server.mjs` starts the same local server for the app's tests (`tests/test_premium.py`).
- Requests: `POST /v1/hello` (computer IDs → account, token, balance, levels), `GET /v1/me`,
  `POST /v1/chat` (level + messages → reply, charge, balance), and `/v1/admin/*` with the `X-Admin-Key` header
  (`settings` GET/PUT, `accounts`, `credit`, `note`, `usage`).
- Money is whole paise. A message holds at most the level's hold (never more than the balance), is charged
  `ceil(cost_usd × rupees_per_usd × 100 × margin)` capped at the hold, and the rest is returned. If the AI
  fails, nothing is charged. A safety prompt for 14-year-olds is always sent first by the server.

## Optional (0.16.8): learner top-ups with UPI and the OpenRouter balance

Add any of these repository secrets, then run **Deploy credits server** again. Each is used only when it is there.

| Secret | What it turns on |
|---|---|
| `RAZORPAY_KEY_ID` + `RAZORPAY_KEY_SECRET` | Learners top up in CamJr (Settings > Premium tutor > Top up with UPI). From Razorpay Dashboard > Account & Settings > API Keys. Razorpay pays the money into your bank account and keeps its fee (about 2% + GST). |
| `RAZORPAY_WEBHOOK_SECRET` | Payments confirmed instantly. In Razorpay add a webhook for `payment_link.paid` (and `.expired`, `.cancelled`) to `<server address>/v1/razorpay/webhook` with this secret. Without it, the learner's app confirms by asking every few seconds while its QR window is open. |
| `OPENROUTER_MGMT_KEY` | Studio > OpenRouter vs learners shows the OpenRouter credit left and roughly when it runs out. An OpenRouter *management* key (not the normal API key). |

Then in CamJr Studio > Settings > Premium tutor > Tutor models and multiplier, tick *Learners can top up*.

## Lessons (0.18.0): the tutor's brief is built on the server

The learner's app does **not** hold the teaching rules or the question and mark-scheme content. It sends the server
only *which lesson* (subject, objective code, session type, plan), the student's own records for that objective and
its direct prerequisites, and the chat. The server builds the brief (`src/brief.js`), puts the safety prompt in
front, and asks the model (`POST /v1/lesson`, charged exactly like `/v1/chat`).

- **Second database.** *Deploy credits server* creates a separate D1 database `camjr-lessons` (binding `LESSONS`,
  tables in `lessons_schema.sql`). It holds no student data. Run the workflow again after updating the repository
  and it is created and filled in for you.
- **What is in it.** The tutor *charter* (the teaching wording, kept by the owner as `charter.json` in the Drive
  master folder) and, per objective, the lesson content text. CamJr Studio sends both: *Settings > Premium tutor >
  Lessons on the server... > Publish to server*. A publish is staged under a new version and becomes live only when
  every part has arrived, so a failed upload changes nothing. *Preview a lesson brief* shows exactly what the server
  would send the model for an objective.
- **Free-plan limits.** D1 free: 5 GB in total, 500 MB per database, 5 million row reads a day. A lesson message reads
  one objective (a few rows, cached per Worker instance). Workers free: 100,000 requests a day. The free plan *stops*
  at its limits rather than billing; move to Workers Paid ($5 a month) once real students pay.

### Pictures (R2) - prepared, not switched on

Nothing sends pictures to the tutor yet (item 3), so no R2 bucket is needed now. When you want it:

1. Cloudflare dashboard > *R2 object storage* > turn it on (Cloudflare may ask for a payment method even for the free
   allowance of 10 GB-month; this is the one step to check when you get there).
2. Create a bucket called `camjr-pictures`.
3. Add *Account · Workers R2 Storage · Edit* to your Cloudflare API token (the GitHub secret `CLOUDFLARE_API_TOKEN`).
4. In `wrangler.toml` remove the `#` marks from the `[[r2_buckets]]` block and run *Deploy credits server* again.

`GET /v1/health` then shows `"pictures": true`, and the Studio's *Lessons on the server* screen says the store is ready.
Until then `PUT /v1/admin/lessons/image` answers `no_pictures_store` and everything else works.
