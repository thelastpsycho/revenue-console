"""Phase 0: parsing the Fast Pipeline's run logs into bar_history - both the
yield-step "Remaining N (band) -> BARx [to BARy]" lines and the BAR-push
step's "[room] BAR n (ranges: ...)" / "Applied ... successfully" pair."""
import pytest

from app.forecast_beta import bar_history as bh
from app.forecast_beta import db as beta_db
from app.pipeline import fast_pipeline_log_store as log_store


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(beta_db, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(log_store, "get_data_path", lambda name: str(tmp_path / name))
    log_store.init_db()  # module-level init_db() already ran against the real path at import time
    return tmp_path


def _entries(*messages):
    return [{"message": m} for m in messages]


def test_parses_scarcity_escalation_line():
    rows, pushed, unparsed = bh.parse_log_entries(_entries(
        "2026-12-10 Deluxe Room: Remaining 12 (Low) → BAR4 to BAR3",
    ))
    assert rows[("2026-12-10", "Deluxe Room")] == {
        "remaining": 12, "scarcity_band": "Low", "base_bar": "BAR4", "final_bar": "BAR3",
    }
    assert pushed == []
    assert unparsed == []


def test_parses_unchanged_line_final_bar_equals_base():
    rows, _, unparsed = bh.parse_log_entries(_entries(
        "2026-12-11 Premiere Room: Remaining 180 (Moderate/High) → BAR5",
    ))
    assert rows[("2026-12-11", "Premiere Room")]["final_bar"] == "BAR5"
    assert rows[("2026-12-11", "Premiere Room")]["base_bar"] == "BAR5"
    assert unparsed == []


def test_parses_push_confirmation_and_expands_ranges():
    rows, pushed, unparsed = bh.parse_log_entries(_entries(
        "\n[DELUXE-ROOM - Deluxe Room] BAR 3  (1 ranges: 2026-12-10->2026-12-12)",
        "  Applied BAR 3 to DELUXE-ROOM - Deluxe Room successfully",
    ))
    assert rows == {}
    assert sorted(pushed) == [
        ("2026-12-10", "Deluxe Room", "BAR3"),
        ("2026-12-11", "Deluxe Room", "BAR3"),
        ("2026-12-12", "Deluxe Room", "BAR3"),
    ]
    assert unparsed == []


def test_push_without_a_matching_applied_line_is_not_counted_pushed():
    # e.g. a dry run, or an error before the apply click.
    _, pushed, unparsed = bh.parse_log_entries(_entries(
        "[PREMIERE-ROOM-KING - Premiere Room] BAR 2  (1 ranges: 2026-12-20->2026-12-20)",
        "  [dry-run] configured everything, NOT clicking 'Apply price level'",
    ))
    assert pushed == []
    assert unparsed == []  # the dry-run line isn't a yield/push shape we claim to parse


def test_garbled_yield_line_is_counted_unparsed_not_guessed():
    rows, pushed, unparsed = bh.parse_log_entries(_entries(
        "2026-12-10 Deluxe Room: Remaining strange (Low) → BAR4 to BAR3",
    ))
    assert rows == {}
    assert pushed == []
    assert len(unparsed) == 1


def test_parse_and_store_run_round_trips_and_marks_pushed(data_dir):
    run_id = log_store.start_run({"trigger": "manual"})
    for msg in [
        "2026-12-10 Deluxe Room: Remaining 12 (Low) → BAR4 to BAR3",
        "[DELUXE-ROOM - Deluxe Room] BAR 3  (1 ranges: 2026-12-10->2026-12-10)",
        "  Applied BAR 3 to DELUXE-ROOM - Deluxe Room successfully",
    ]:
        log_store.log_entry(run_id, "yield", "info", msg)
    log_store.finish_run(run_id, "success", None)

    summary = bh.parse_pending()
    assert len(summary) == 1
    assert summary[0] == {"runId": run_id, "yieldRows": 1, "pushedRows": 1, "unparsed": 0}

    rows = bh.list_history()
    assert len(rows) == 1
    assert rows[0]["final_bar"] == "BAR3"
    assert rows[0]["pushed"] == 1

    # Re-running parse_pending doesn't re-parse an already-parsed run.
    assert bh.parse_pending() == []


def test_parse_pending_skips_runs_still_in_progress(data_dir):
    run_id = log_store.start_run({"trigger": "manual"})
    log_store.log_entry(run_id, "yield", "info",
                        "2026-12-10 Deluxe Room: Remaining 12 (Low) → BAR4 to BAR3")
    # Not finished yet.
    assert bh.parse_pending() == []


def test_parser_health_reports_unparsed_count(data_dir):
    run_id = log_store.start_run({"trigger": "manual"})
    log_store.log_entry(run_id, "yield", "info",
                        "2026-12-10 Deluxe Room: Remaining strange (Low) → BAR4 to BAR3")
    log_store.finish_run(run_id, "success", None)
    bh.parse_pending()
    health = bh.parser_health()
    assert health["runsParsed"] == 1
    assert health["totalUnparsedLines"] == 1
    assert len(health["recentErrors"]) == 1
