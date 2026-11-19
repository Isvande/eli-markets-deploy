"""Forecasts: students post their own probability for a question.

Every forecast is kept as its own row in the forecasts table, so a student's
history is preserved. The Brier score uses their last one made before the
question is closed.
"""

from decimal import Decimal

from flask import Blueprint, flash, g, redirect, request, url_for

from .db import get_conn

forecasts = Blueprint("forecasts", __name__)

MAX_JUSTIFICATION = 280


@forecasts.post("/markets/<int:market_id>/forecast")
def forecast(market_id):
    """Save the logged-in student's forecast if the question is still open."""
    back = redirect(url_for("markets.market_detail", market_id=market_id))

    try:
        percent = int(request.form.get("probability", ""))
    except ValueError:
        percent = None
    if percent is None or not 0 <= percent <= 100:
        flash("Enter a whole number from 0 to 100.", "error")
        return back

    justification = request.form.get("justification", "").strip() or None
    if justification is not None and len(justification) > MAX_JUSTIFICATION:
        flash(f"Keep your reasoning to {MAX_JUSTIFICATION} characters or fewer.", "error")
        return back

    cur = get_conn().execute(
        """
        INSERT INTO forecasts (user_id, market_id, probability, justification)
        SELECT %s, id, %s, %s
        FROM markets
        WHERE id = %s AND status = 'open' AND closes_at > now()
        """,
        (g.user["id"], Decimal(percent) / 100, justification, market_id),
    )

    if cur.rowcount == 0:
        flash("This question is closed.", "error")
    else:
        flash(f"Saved your forecast: {percent}%.", "success")
    return back
