import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from app.compute import trade_cost_cents
from app.markets import TradeError, buy_shares


def run_concurrent_trades(database_url, schema_name, orders):
    barrier = Barrier(len(orders))

    def run(order):
        user_id, market_id, side, shares, expected_cost = order
        with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
            conn.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
            )
            conn.execute("SET lock_timeout = '5s'")
            barrier.wait(timeout=10)
            try:
                result = buy_shares(conn, user_id, market_id, side, shares, expected_cost)
            except TradeError as exc:
                result = exc
            return order, result

    with ThreadPoolExecutor(max_workers=len(orders)) as executor:
        return list(executor.map(run, orders))


@pytest.fixture
def postgres_market():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL concurrency tests.")

    schema_name = f"test_trades_{uuid4().hex}"
    schema = sql.Identifier(schema_name)

    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            conn.execute(sql.SQL("SET search_path TO {}").format(schema))
            schema_sql = (Path(__file__).resolve().parents[1] / "schema.sql").read_text()
            conn.execute(schema_sql)
            # Hold transactions briefly so the other workers contend on locks.
            conn.execute(
                """
                CREATE FUNCTION delay_trade_insert() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    PERFORM pg_sleep(0.1);
                    RETURN NEW;
                END;
                $$
                """
            )
            conn.execute(
                "CREATE TRIGGER delay_trade_insert BEFORE INSERT ON trades "
                "FOR EACH ROW EXECUTE FUNCTION delay_trade_insert()"
            )
            user = conn.execute(
                "INSERT INTO users (display_name, balance_cents) VALUES (%s, %s) RETURNING id",
                ("Concurrent trader", 0),
            ).fetchone()
            market = conn.execute(
                "INSERT INTO markets (question, resolution_rule, closes_at, q_yes, q_no) "
                "VALUES (%s, %s, now() + interval '1 day', 0, 1000) RETURNING id",
                ("Concurrent trade test?", "Test outcome"),
            ).fetchone()
            user_id, market_id = user["id"], market["id"]
            yield database_url, schema_name, user_id, market_id
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


@pytest.mark.parametrize(
    ("starting_balance", "expected_successes"),
    [(2, 2), (1, 1)],
)
def test_concurrent_trades_serialize_market_and_prevent_overspending(
    postgres_market, starting_balance, expected_successes
):
    database_url, schema_name, user_id, market_id = postgres_market
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        conn.execute(
            "UPDATE users SET balance_cents = %s WHERE id = %s",
            (starting_balance, user_id),
        )

    expected_cost = trade_cost_cents(0, 1000, "yes", 1)
    orders = [(user_id, market_id, "yes", 1, expected_cost)] * 2
    results = run_concurrent_trades(database_url, schema_name, orders)
    trade_results = [result for _, result in results]
    successes = [result for result in trade_results if isinstance(result, int)]
    failures = [result for result in trade_results if isinstance(result, TradeError)]
    assert len(successes) == expected_successes
    assert all(result == expected_cost for result in successes)
    assert len(failures) == 2 - expected_successes
    if failures:
        assert "not have enough coins" in str(failures[0])

    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        user = conn.execute(
            "SELECT balance_cents FROM users WHERE id = %s", (user_id,)
        ).fetchone()
        market = conn.execute(
            "SELECT q_yes, q_no FROM markets WHERE id = %s", (market_id,)
        ).fetchone()
        position = conn.execute(
            "SELECT shares_yes, shares_no FROM positions WHERE user_id = %s AND market_id = %s",
            (user_id, market_id),
        ).fetchone()
        trade_count = conn.execute(
            "SELECT count(*) AS count FROM trades WHERE user_id = %s AND market_id = %s",
            (user_id, market_id),
        ).fetchone()["count"]

    assert user["balance_cents"] == starting_balance - expected_successes * expected_cost
    assert market["q_yes"] == expected_successes
    assert market["q_no"] == 1000
    assert position["shares_yes"] == expected_successes
    assert position["shares_no"] == 0
    assert trade_count == expected_successes


def test_concurrent_trades_on_different_markets_cannot_overspend_one_user(
    postgres_market,
):
    database_url, schema_name, user_id, first_market_id = postgres_market
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        conn.execute(
            "UPDATE users SET balance_cents = 1 WHERE id = %s",
            (user_id,),
        )
        second_market = conn.execute(
            "INSERT INTO markets (question, resolution_rule, closes_at, q_yes, q_no) "
            "VALUES (%s, %s, now() + interval '1 day', 0, 1000) RETURNING id",
            ("Second concurrent market?", "Test outcome"),
        ).fetchone()
        second_market_id = second_market["id"]

    expected_cost = trade_cost_cents(0, 1000, "yes", 1)
    orders = [
        (user_id, first_market_id, "yes", 1, expected_cost),
        (user_id, second_market_id, "yes", 1, expected_cost),
    ]
    results = run_concurrent_trades(database_url, schema_name, orders)

    successes = [(order, result) for order, result in results if isinstance(result, int)]
    failures = [result for _, result in results if isinstance(result, TradeError)]
    assert len(successes) == 1
    assert successes[0][1] == expected_cost
    assert len(failures) == 1
    assert "not have enough coins" in str(failures[0])

    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        user = conn.execute(
            "SELECT balance_cents FROM users WHERE id = %s", (user_id,)
        ).fetchone()
        markets = conn.execute(
            "SELECT id, q_yes, q_no FROM markets WHERE id IN (%s, %s)",
            (first_market_id, second_market_id),
        ).fetchall()
        positions = conn.execute(
            "SELECT market_id, shares_yes, shares_no FROM positions "
            "WHERE user_id = %s AND market_id IN (%s, %s)",
            (user_id, first_market_id, second_market_id),
        ).fetchall()
        trade_count = conn.execute(
            "SELECT count(*) AS count FROM trades WHERE user_id = %s AND market_id IN (%s, %s)",
            (user_id, first_market_id, second_market_id),
        ).fetchone()["count"]

    assert user["balance_cents"] == 0
    assert {row["id"] for row in markets} == {first_market_id, second_market_id}
    assert sorted(row["q_yes"] for row in markets) == [0, 1]
    assert all(row["q_no"] == 1000 for row in markets)
    assert len(positions) == 1
    assert positions[0]["market_id"] == successes[0][0][1]
    assert positions[0]["shares_yes"] == 1
    assert positions[0]["shares_no"] == 0
    assert trade_count == 1


def test_concurrent_users_on_same_market_reject_stale_quote(postgres_market):
    database_url, schema_name, first_user_id, market_id = postgres_market
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        conn.execute(
            "UPDATE users SET balance_cents = 300 WHERE id = %s",
            (first_user_id,),
        )
        conn.execute(
            "UPDATE markets SET q_no = 0 WHERE id = %s",
            (market_id,),
        )
        second_user = conn.execute(
            "INSERT INTO users (display_name, balance_cents) VALUES (%s, %s) RETURNING id",
            ("Second concurrent trader", 300),
        ).fetchone()
        second_user_id = second_user["id"]

    expected_cost = trade_cost_cents(0, 0, "yes", 2)
    orders = [
        (first_user_id, market_id, "yes", 2, expected_cost),
        (second_user_id, market_id, "yes", 2, expected_cost),
    ]
    results = run_concurrent_trades(database_url, schema_name, orders)

    successes = [(order, result) for order, result in results if isinstance(result, int)]
    failures = [result for _, result in results if isinstance(result, TradeError)]
    assert len(successes) == 1
    assert successes[0][1] == expected_cost
    assert len(failures) == 1
    assert "price changed" in str(failures[0])

    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        users = conn.execute(
            "SELECT id, balance_cents FROM users WHERE id IN (%s, %s)",
            (first_user_id, second_user_id),
        ).fetchall()
        market = conn.execute(
            "SELECT q_yes, q_no FROM markets WHERE id = %s",
            (market_id,),
        ).fetchone()
        positions = conn.execute(
            "SELECT user_id, shares_yes, shares_no FROM positions "
            "WHERE market_id = %s AND user_id IN (%s, %s)",
            (market_id, first_user_id, second_user_id),
        ).fetchall()
        trade_count = conn.execute(
            "SELECT count(*) AS count FROM trades WHERE market_id = %s",
            (market_id,),
        ).fetchone()["count"]

    assert sorted(row["balance_cents"] for row in users) == [199, 300]
    assert market["q_yes"] == 2
    assert market["q_no"] == 0
    assert len(positions) == 1
    assert positions[0]["user_id"] == successes[0][0][0]
    assert positions[0]["shares_yes"] == 2
    assert positions[0]["shares_no"] == 0
    assert trade_count == 1


def test_sale_updates_balance_position_and_market(postgres_market):
    from app.compute import sale_value_cents
    from app.markets import sell_shares

    database_url, schema_name, user_id, market_id = postgres_market
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name)))
        conn.execute("UPDATE markets SET q_yes = 10 WHERE id = %s", (market_id,))
        conn.execute("INSERT INTO positions (user_id, market_id, shares_yes) VALUES (%s, %s, 10)", (user_id, market_id))
        value = sale_value_cents(10, 1000, "yes", 5)
        assert sell_shares(conn, user_id, market_id, "yes", 5, value) == value
        assert conn.execute("SELECT balance_cents FROM users WHERE id = %s", (user_id,)).fetchone()["balance_cents"] == value
        assert conn.execute("SELECT shares_yes FROM positions WHERE user_id = %s AND market_id = %s", (user_id, market_id)).fetchone()["shares_yes"] == 5
        assert conn.execute("SELECT q_yes FROM markets WHERE id = %s", (market_id,)).fetchone()["q_yes"] == 5
        assert conn.execute("SELECT action FROM trades WHERE user_id = %s", (user_id,)).fetchone()["action"] == "sell"
        with pytest.raises(TradeError, match="enough shares"):
            sell_shares(conn, user_id, market_id, "yes", 6, value)


def test_concurrent_sales_cannot_sell_same_shares(postgres_market):
    from app.compute import sale_value_cents
    from app.markets import sell_shares

    database_url, schema_name, user_id, market_id = postgres_market
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name)))
        conn.execute("UPDATE markets SET q_yes = 10 WHERE id = %s", (market_id,))
        conn.execute("INSERT INTO positions (user_id, market_id, shares_yes) VALUES (%s, %s, 10)", (user_id, market_id))

    barrier = Barrier(2)
    value = sale_value_cents(10, 1000, "yes", 10)

    def sell():
        with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name)))
            barrier.wait(timeout=10)
            try:
                return sell_shares(conn, user_id, market_id, "yes", 10, value)
            except TradeError as exc:
                return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: sell(), range(2)))
    assert sum(isinstance(result, int) for result in results) == 1
    assert sum(isinstance(result, TradeError) for result in results) == 1
