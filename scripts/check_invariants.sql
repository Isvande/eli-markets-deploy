-- Consistency checks for the money and shares in Eli Markets.
-- Each of the three queries lists ONLY violations: zero rows from all three
-- means the data adds up. Run with:  psql elimarkets -f scripts/check_invariants.sql
--
-- Known exceptions, which these checks will rightly flag:
--   * Anything edited by hand (a balance, q_yes/q_no, a position) shows up in
--     check 1, 2 or 3. 
--   * Check 3 rebuilds payouts from each settled question's current outcome.
--     Overturning a dispute moves payouts to the other side (admin.py), so it
--     still adds up, with one exception: if someone had already spent a wrong
--     payout, the overturn floors their balance at 0 instead of going
--     negative. Such a person will show up in check 3. 

-- Check 1: every market's share totals match its trades.
-- Zero rows = pass.
SELECT m.id AS market_id, m.q_yes, m.q_no,
       COALESCE(SUM(t.shares) FILTER (WHERE t.side = 'yes'), 0) AS traded_yes,
       COALESCE(SUM(t.shares) FILTER (WHERE t.side = 'no'), 0) AS traded_no
FROM markets m
LEFT JOIN trades t ON t.market_id = m.id
GROUP BY m.id, m.q_yes, m.q_no
HAVING m.q_yes <> COALESCE(SUM(t.shares) FILTER (WHERE t.side = 'yes'), 0)
    OR m.q_no  <> COALESCE(SUM(t.shares) FILTER (WHERE t.side = 'no'), 0)
ORDER BY m.id;

-- Check 2: every position matches that user's trades on that market.
-- Zero rows = pass.
WITH traded AS (
    SELECT user_id, market_id,
           SUM(shares) FILTER (WHERE side = 'yes') AS yes_total,
           SUM(shares) FILTER (WHERE side = 'no')  AS no_total
    FROM trades
    GROUP BY user_id, market_id
)
SELECT COALESCE(p.user_id, t.user_id) AS user_id,
       COALESCE(p.market_id, t.market_id) AS market_id,
       p.shares_yes, p.shares_no, t.yes_total, t.no_total
FROM positions p
FULL OUTER JOIN traded t ON t.user_id = p.user_id AND t.market_id = p.market_id
WHERE COALESCE(p.shares_yes, 0) <> COALESCE(t.yes_total, 0)
   OR COALESCE(p.shares_no, 0)  <> COALESCE(t.no_total, 0)
ORDER BY 1, 2;

-- Check 3: every balance equals 1,000 coins, minus what was spent, plus payouts.
-- Zero rows = pass.
WITH spent AS (
    SELECT user_id, SUM(cost_cents) AS cents
    FROM trades
    GROUP BY user_id
),
paid AS (
    SELECT p.user_id,
           SUM(CASE WHEN m.outcome = 'yes' THEN p.shares_yes ELSE p.shares_no END * 100) AS cents
    FROM positions p
    JOIN markets m ON m.id = p.market_id
    WHERE m.status = 'resolved'
    GROUP BY p.user_id
)
SELECT u.id AS user_id, u.display_name, u.balance_cents,
       100000 - COALESCE(s.cents, 0) + COALESCE(pd.cents, 0) AS expected_cents
FROM users u
LEFT JOIN spent s ON s.user_id = u.id
LEFT JOIN paid pd ON pd.user_id = u.id
WHERE u.balance_cents <> 100000 - COALESCE(s.cents, 0) + COALESCE(pd.cents, 0)
ORDER BY u.id;

-- Summary
SELECT (SELECT count(*) FROM trades) AS trades,
       (SELECT count(*) FROM positions) AS positions,
       (SELECT count(*) FROM markets WHERE status = 'resolved') AS settled;
