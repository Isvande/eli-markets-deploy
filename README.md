# cpsc-4190-26fa-project-group-1

# Eli Markets

A play-money prediction market for Yale students. CPSC 4190, Fall 2026.

## Live URL: https://eli-markets-deploy.onrender.com/

## Run it locally

1. Install PostgreSQL (Mac):

   ```bash
   brew install postgresql@16
   brew services start postgresql@16
   createdb elimarkets
   ```

2. Set up Python:

   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   ```

3. Load the database:

   ```bash
   psql elimarkets -f schema.sql
   psql elimarkets -f seed.sql
   ```

   **Warning:** `schema.sql` drops and recreates the app tables, including users
   and sessions. Run it only when you are willing to erase that database's data.
   If your app tables already exist, apply the safe sessions migration instead:

   ```bash
   psql elimarkets -f migrations/001_sessions.sql
   psql elimarkets -f migrations/002_alpha_tables.sql
   psql elimarkets -f migrations/003_alpha_seed.sql
   psql elimarkets -f migrations/004_admin_login.sql
   psql elimarkets -f migrations/005_bot_accounts.sql
   ```

4. Start the app:

   ```bash
   flask --app wsgi run
   ```

   Then open http://127.0.0.1:5000. To go straight to account creation, visit
   http://127.0.0.1:5000/signup.

   Sign up with a `@yale.edu` email address to create an account with 1,000 coins.
   Signup and login require the exact `@yale.edu` domain, but do not yet send a
   confirmation email to verify mailbox ownership.
   The local `.env.example` uses non-secure cookies for HTTP development; set
   `SESSION_COOKIE_SECURE=true` when serving the app over HTTPS.

5. Log in as the admin to create questions, settle them and review disputes:

   - Email: `elimarkets-admin@yale.edu`
   - Password: `elimarkets-admin`

   This account comes from `seed.sql`, or from migration 004 on a database
   that already existed (step 3).
   Admins see "New question" and "Admin" in the top bar and can settle any
   closed question. Admins don't appear on the leaderboard.

   To make another existing account an admin, run
   `flask --app wsgi make-admin someone@yale.edu`.

## Bot accounts (demo data)

The beta comes with 31 bot accounts so the site has trading history to show:
30 demo traders (`elimarkets-demo01@yale.edu` through `elimarkets-demo30@yale.edu`,
shown as "Demo Trader 01" and so on) and Handsome Dan, the AI player
(`elimarkets-dan@yale.edu`). All 31 have `is_demo = TRUE`, and Dan also has
`is_ai = TRUE`. They're created by `seed.sql` on a fresh setup and by
`migrations/005_bot_accounts.sql` on an existing database.

All 31 share one password. Only its bcrypt hash is in the repo. The password is
in `.env` as `BOT_PASSWORD=...`

Handsome Dan's estimate and reasoning for each question were written ahead of
time by Claude Opus 5.5 and live in `scripts/dan_estimates.json`. They don't 
update with news, and questions added after 12/11/26 have no estimate.

### Running a bot

Bots log into the site and use the same pages and forms a person does. They
read `BOT_PASSWORD` and `ELI_BASE_URL` from `.env` (`ELI_BASE_URL` defaults to
`http://127.0.0.1:5000`). With the app running:

```bash
python3 scripts/bot.py --email elimarkets-demo01@yale.edu --market 1 --actions 5
python3 scripts/bot.py --email elimarkets-dan@yale.edu --mode dan --actions 1
scripts/run_bots.sh 1 5 --with-dan
```

Demo bots (`--mode random`, the default) trade, forecast and comment at random.
Handsome Dan (`--mode dan`) posts his pre-written forecast on each question and
trades only when the price is more than 5 points from his estimate. The script
refuses to run as any account that isn't a bot. `scripts/run_bots.sh` starts
several bots at once and logs each one to `logs/`; Ctrl-C stops them all. The
demo comments in `scripts/demo_comments.json` were written by Claude Opus 5.5. 

After a run, `psql elimarkets -f scripts/check_invariants.sql` checks that every
market's share totals, every position and every balance still match the trade
history. It prints only problems, so no rows means everything adds up.

Known issue: the bots read the HTML of the pages, so renaming a form field or
changing the header can break them.

## Tests

Run the unit tests with `pytest -q`. The PostgreSQL concurrency test is opt-in
and requires a separate disposable test database; it creates and drops an
isolated schema in that database:

```bash
createdb elimarkets_test
TEST_DATABASE_URL=postgresql://localhost/elimarkets_test \
  pytest -q tests/test_concurrent_trades.py
```

Do not point `TEST_DATABASE_URL` at a database containing data you need.

## Concurrency test

On December 11, 2026, five demo bots traded on question 1 at the same time,
40 actions each with 0 to 1 seconds between them, against gunicorn with 4
workers and 2 threads (`gunicorn -w 4 --threads 2`), so their transactions
genuinely overlapped. 122 purchases completed and 18 were correctly refused
with "The price changed", meaning another bot had traded between that bot's
preview and its confirm and the row lock rejected the stale price. No server
errors. All three checks in `scripts/check_invariants.sql` returned zero rows:
every market's share totals, every position and every balance matched the
trade history exactly.
