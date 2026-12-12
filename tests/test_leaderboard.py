from unittest.mock import Mock

import pytest


class FakeSessionStore:
    def __init__(self):
        self.rows = {}

    def execute(self, sql, params):
        if sql.lstrip().startswith("DELETE"):
            self.rows.pop(params[0], None)
        else:
            self.rows[params[0]] = {"session_data": params[1]}


@pytest.fixture
def logged_in_client(monkeypatch):
    from app import create_app

    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    application = create_app()
    application.config.update(TESTING=True)
    session_store = FakeSessionStore()
    monkeypatch.setattr("app.sessions.get_conn", lambda: session_store)
    monkeypatch.setattr("app.sessions.query_one", lambda _sql, params: session_store.rows.get(params[0]))
    monkeypatch.setattr("app.query_one", Mock(return_value={
        "id": 12,
        "yale_email": "student@yale.edu",
        "display_name": "Student",
        "balance_cents": 100000,
        "is_admin": False,
    }))
    monkeypatch.setattr("app.leaderboard.coins_leaderboard", Mock(return_value=[]))
    monkeypatch.setattr("app.leaderboard.accuracy_leaderboard", Mock(return_value=[]))
    client = application.test_client()
    with client.session_transaction() as session:
        session["user_id"] = 12
    return client


def test_students_vs_ai_table(logged_in_client, monkeypatch):
    monkeypatch.setattr("app.leaderboard.students_vs_ai", Mock(return_value=[
        {"grp": "AI", "players": 1, "forecasts": 2, "brier": 0.065},
        {"grp": "Students", "players": 2, "forecasts": 3, "brier": 0.243},
        {"grp": "Demo traders", "players": 1, "forecasts": 1, "brier": 0.36},
    ]))
    response = logged_in_client.get("/leaderboard")

    assert response.status_code == 200
    for text in (b"Students vs AI", b"Demo traders", b"0.065", b"0.243", b"0.360"):
        assert text in response.data


def test_students_vs_ai_before_anything_is_settled(logged_in_client, monkeypatch):
    monkeypatch.setattr("app.leaderboard.students_vs_ai", Mock(return_value=[]))
    response = logged_in_client.get("/leaderboard")

    assert response.status_code == 200
    assert b"Students vs AI" in response.data
    assert response.data.count(b"No questions have been settled yet.") == 2


# The three queries can only be checked against a real database, so these just
# make sure nobody drops the admin filter from any of them.
@pytest.mark.parametrize("call", [
    lambda lb: lb.coins_leaderboard(),
    lambda lb: lb.accuracy_leaderboard(),
    lambda lb: lb.students_vs_ai(),
])
def test_leaderboards_leave_out_admins(monkeypatch, call):
    from app import leaderboard

    run_query = Mock(return_value=[])
    monkeypatch.setattr(leaderboard, "query_all", run_query)
    call(leaderboard)

    sql = run_query.call_args.args[0]
    assert "is_admin IS NOT TRUE" in sql
