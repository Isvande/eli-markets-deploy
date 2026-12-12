-- Adds the bot accounts: 30 demo traders and Handsome Dan, the AI
-- player, plus an is_demo flag so all 31 can be found and removed later.
-- Only adds accounts. Their trades and forecasts come from the bot script,
-- which goes through the real buy path, so nothing here touches trades,
-- positions or forecasts.

BEGIN;

-- Every existing user gets FALSE automatically
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE;

-- Demo Trader 01 to 30. They stand in for students, so is_ai stays FALSE and
-- they show up on the regular leaderboards. 
INSERT INTO users (yale_email, display_name, password_hash, is_demo)
SELECT format('elimarkets-demo%s@yale.edu', lpad(n::text, 2, '0')),
       'Demo Trader ' || lpad(n::text, 2, '0'),
       '$2b$12$l1nMGrlS.1ughf65fn6LfuRy5zqstGT3cUserkGnQOl0Pof2L/VIe',
       TRUE
FROM generate_series(1, 30) AS n
ON CONFLICT (yale_email) DO NOTHING;

-- Handsome Dan, with the same password, copied from Demo Trader 01
INSERT INTO users (yale_email, display_name, password_hash, is_ai, is_demo, model_name)
VALUES (
    'elimarkets-dan@yale.edu',
    'Handsome Dan (AI)',
    (SELECT password_hash FROM users WHERE yale_email = 'elimarkets-demo01@yale.edu'),
    TRUE,
    TRUE,
    'claude-opus-5-5'
)
ON CONFLICT (yale_email) DO NOTHING;

-- Stop and undo everything unless there are exactly 31 bot accounts, all with
-- a real bcrypt hash. Catches a forgotten paste, or an existing account that
-- already uses one of these emails
DO $$
BEGIN
    IF (SELECT count(*) FROM users WHERE is_demo) <> 31 THEN
        RAISE EXCEPTION 'Expected exactly 31 demo accounts, found %. Nothing was changed',
            (SELECT count(*) FROM users WHERE is_demo);
    END IF;
    IF EXISTS (SELECT 1 FROM users
               WHERE is_demo AND password_hash !~ '^\$2b\$12\$.{53}$') THEN
        RAISE EXCEPTION 'A demo account has no real bcrypt hash. Paste the hash and rerun. Nothing was changed';
    END IF;
    IF (SELECT count(*) FROM users WHERE is_demo AND is_ai) <> 1 THEN
        RAISE EXCEPTION 'Expected Handsome Dan to be the only AI demo account. Nothing was changed';
    END IF;
END $$;

COMMIT;
