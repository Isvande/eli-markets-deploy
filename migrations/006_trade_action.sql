ALTER TABLE trades ADD COLUMN action TEXT NOT NULL DEFAULT 'buy' CHECK (action IN ('buy', 'sell'));
