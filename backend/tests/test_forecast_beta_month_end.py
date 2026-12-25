"""Month-end landing vs budget on top of the beta regression."""
from datetime import date

from app.forecast_beta import month_end

TODAY = date(2027, 2, 15)


def hotel_row(day, sold, revenue, count=493, stly=None, ly_final=None, stly_rev=None, ly_rev=None,
              budget_rooms=None, budget_rev=None):
    return {"date": day, "rooms": sold, "revenue": revenue, "pmsRoomsSold": sold, "pmsRoomCount": count,
            "stlyRooms": stly, "lyFinalRooms": ly_final, "stlyRevenue": stly_rev, "lyFinalRevenue": ly_rev,
            "budgetRooms": budget_rooms, "budgetRevenue": budget_rev}


def feb(day):
    return f"2027-02-{day:02d}"


def build(future_kwargs, past_kwargs, rt_rows=None):
    hotel = [hotel_row(feb(d), **(past_kwargs if d < 15 else future_kwargs)) for d in range(1, 29)]
    return {"hotel": hotel, "Deluxe Room": rt_rows or [], "Premiere Room": rt_rows or []}


def test_past_nights_are_actuals_and_future_nights_add_regression_pickup():
    pace = build(
        future_kwargs=dict(sold=100, revenue=200_000_000, stly=80, ly_final=120, stly_rev=0, ly_rev=80_000_000,
                           budget_rooms=300, budget_rev=600_000_000),
        past_kwargs=dict(sold=150, revenue=300_000_000, budget_rooms=300, budget_rev=600_000_000))
    # Regression: 30 more Deluxe and 0 more Premiere rooms each future night.
    forecasts = [{"stayDate": feb(d), "roomType": "Deluxe Room", "otb": 40, "predictedFinalRooms": 70,
                  "modelAvailable": True} for d in range(15, 29)]
    forecasts += [{"stayDate": feb(d), "roomType": "Premiere Room", "otb": 50, "predictedFinalRooms": 45,
                   "modelAvailable": True} for d in range(15, 29)]
    m = month_end.landing(1, today=TODAY, pace=pace, forecasts=forecasts)["months"][0]
    # Hotel LY pickup 40/night, Deluxe/Premiere LY pickup unknown (0) -> 40 for the rest of the hotel.
    # Future night: 100 + 30 (Deluxe model) + 0 (Premiere model) + 40 (rest) = 170.
    assert m["forecast"]["roomNights"] == 14 * 150 + 14 * 170
    assert m["onTheBooks"]["roomNights"] == 14 * 150 + 14 * 100
    # Pickup ADR = LY pickup revenue / LY pickup = 2.0m.
    assert m["forecast"]["revenue"] == 14 * 300_000_000 + 14 * 200_000_000 + 14 * 70 * 2_000_000
    assert m["modelCoverage"] == 100
    assert m["budget"]["roomNights"] == 28 * 300
    assert m["gap"]["revenuePct"] == round(m["forecast"]["revenue"] / (28 * 600_000_000) * 100, 1)
    assert m["status"] == "behind"  # ~48% of budget


def test_untrained_models_fall_back_to_last_year_and_report_coverage():
    rt = [{"date": feb(d), "stlyRooms": 10, "lyFinalRooms": 25} for d in range(1, 29)]
    pace = build(future_kwargs=dict(sold=400, revenue=800_000_000, stly=300, ly_final=360,
                                    budget_rooms=420, budget_rev=840_000_000),
                 past_kwargs=dict(sold=420, revenue=840_000_000, budget_rooms=420, budget_rev=840_000_000),
                 rt_rows=rt)
    m = month_end.landing(1, today=TODAY, pace=pace, forecasts=[])["months"][0]
    # 400 + 15 + 15 (Deluxe/Premiere LY) + (60 - 30) rest = 460 a night, under the 493 cap.
    assert m["forecast"]["roomNights"] == 14 * 420 + 14 * 460
    assert m["modelCoverage"] == 0
    assert m["status"] in ("watch", "on_track")


def test_forecast_is_capped_at_the_pms_room_count():
    pace = build(future_kwargs=dict(sold=480, revenue=0, stly=100, ly_final=200),
                 past_kwargs=dict(sold=480, revenue=0))
    m = month_end.landing(1, today=TODAY, pace=pace, forecasts=[])["months"][0]
    # Past nights stay at 480 actual; future nights cap at the 493-room PMS count.
    assert m["forecast"]["roomNights"] == 14 * 480 + 14 * 493


def test_months_without_budget_are_marked():
    pace = build(future_kwargs=dict(sold=100, revenue=1), past_kwargs=dict(sold=100, revenue=1))
    out = month_end.landing(2, today=TODAY, pace=pace, forecasts=[])
    assert [m["month"] for m in out["months"]] == ["2027-02", "2027-03"]
    assert out["months"][0]["status"] == "no_budget" and out["months"][0]["budget"] is None
