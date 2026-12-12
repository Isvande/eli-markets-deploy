"""Leaderboards: students ranked by coins and by forecasting accuracy.

Accuracy is the Brier score. For each settled question, take the student's
last forecast made before it closed and score it (probability - outcome)^2,
where outcome is 1 for yes and 0 for no. A student's score is the average
over their settled questions. Only students count, not the admin 
account or AI players.

The Students vs AI table uses the same scoring but puts everyone into one of
three groups: AI (is_ai), Demo traders (is_demo bots that aren't AI) and
Students (everyone else). 
"""

from flask import Blueprint, render_template

from .db import query_all, query_one

leaderboard_bp = Blueprint("leaderboard", __name__)

# user_id NULL scores every student; a number scores just that student
BRIER_SQL = """
    SELECT u.id AS user_id,
           u.display_name,
           AVG((latest.probability - latest.outcome) ^ 2) AS brier,
           COUNT(*) AS questions
    FROM (
        SELECT DISTINCT ON (f.user_id, f.market_id)
               f.user_id,
               f.probability,
               CASE WHEN m.outcome = 'yes' THEN 1 ELSE 0 END AS outcome
        FROM forecasts f
        JOIN markets m ON m.id = f.market_id
        WHERE m.status = 'resolved'
          AND m.outcome IS NOT NULL
          AND f.made_at < m.closes_at
        ORDER BY f.user_id, f.market_id, f.made_at DESC
    ) AS latest
    JOIN users u ON u.id = latest.user_id
    WHERE u.yale_email IS NOT NULL
      AND u.is_ai = FALSE
      AND (%(user_id)s::integer IS NULL OR u.id = %(user_id)s::integer)
    GROUP BY u.id, u.display_name
    ORDER BY brier, questions DESC, u.display_name
"""


def accuracy_leaderboard():
    """Return every student with a settled forecast, best Brier score first."""
    return query_all(BRIER_SQL, {"user_id": None})


def user_accuracy(user_id):
    """Return one student's Brier score and question count, or None if they have no settled forecasts."""
    return query_one(BRIER_SQL, {"user_id": user_id})


def coins_leaderboard():
    """Return the top 50 students by coin balance."""
    return query_all(
        """
        SELECT id, display_name, balance_cents
        FROM users
        WHERE yale_email IS NOT NULL AND is_ai = FALSE
        ORDER BY balance_cents DESC, display_name
        LIMIT 50
        """
    )


def students_vs_ai():
    """Return one row per group (grp, players, forecasts, brier), best Brier score first."""
    return query_all(
        """
        SELECT CASE WHEN u.is_ai THEN 'AI'
                    WHEN u.is_demo THEN 'Demo traders'
                    ELSE 'Students' END AS grp,
               COUNT(DISTINCT u.id) AS players,
               COUNT(*) AS forecasts,
               AVG((latest.probability - latest.outcome) ^ 2) AS brier
        FROM (
            SELECT DISTINCT ON (f.user_id, f.market_id)
                   f.user_id,
                   f.probability,
                   CASE WHEN m.outcome = 'yes' THEN 1 ELSE 0 END AS outcome
            FROM forecasts f
            JOIN markets m ON m.id = f.market_id
            WHERE m.status = 'resolved'
              AND m.outcome IS NOT NULL
              AND f.made_at < m.closes_at
            ORDER BY f.user_id, f.market_id, f.made_at DESC
        ) AS latest
        JOIN users u ON u.id = latest.user_id
        WHERE u.yale_email IS NOT NULL
          AND u.is_admin IS NOT TRUE
        GROUP BY grp
        ORDER BY brier, grp
        """
    )


@leaderboard_bp.get("/leaderboard")
def index():
    """Show both leaderboards and the Students vs AI comparison."""
    return render_template(
        "leaderboard.html",
        coins=coins_leaderboard(),
        accuracy=accuracy_leaderboard(),
        versus=students_vs_ai(),
    )
