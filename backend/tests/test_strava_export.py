"""Strava export: exercise mapping, client time zones, and the JSON strength-training upload."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from conftest import gql, gql_error, seed_plan, start_workout

from app import schema as schema_module
from app.db import db_session
from app.models import OAuthConnection, OAuthProvider, WorkoutExport, WorkoutSession
from app.exercise_catalog import strava_catalog_rows
from app.strava_exercises import (
    FALLBACK_EXERCISE_TYPE,
    all_mapped_exercise_types,
    strava_exercise_type,
)

STRAVA_TYPES = {row["type"] for row in strava_catalog_rows()}

T0 = datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc)  # 18:00 in New York (EST, -5h)

LOG = "mutation($i: LogWorkoutInput!) { logWorkout(input: $i) { id status } }"
SEND = "mutation($s: Int!) { sendWorkoutToStrava(sessionId: $s) { ok message activityId } }"


# ---------------------------------------------------------------- exercise mapping


def test_every_mapped_exercise_type_is_one_strava_accepts():
    assert all_mapped_exercise_types() - STRAVA_TYPES == set()


@pytest.mark.parametrize(
    ("name", "equipment", "expected"),
    [
        ("Squat", "BARBELL", "BARBELL_BACK_SQUAT"),
        ("Goblet Squat", "DUMBBELL", "GOBLET_SQUAT"),
        ("Bench Press", "BARBELL", "BARBELL_BENCH_PRESS"),
        ("Bench Press", "DUMBBELL", "DUMBBELL_BENCH_PRESS"),
        ("Incline DB Bench Press", "DUMBBELL", "INCLINE_DUMBBELL_BENCH_PRESS"),
        ("Bench Dips", "BODYWEIGHT", "BENCH_DIP"),
        ("Overhead Press", "BARBELL", "OVERHEAD_BARBELL_PRESS"),
        ("Deadlift", "BARBELL", "BARBELL_DEADLIFT"),
        ("RDL", "DUMBBELL", "DUMBBELL_ROMANIAN_DEADLIFTS"),
        ("Lat Pulldown", "CABLE", "LAT_PULLDOWN"),
        ("Tricep Pressdowns", "CABLE", "CABLE_TRICEPS_PUSHDOWN"),
        ("Dumbbell Rows", "DUMBBELL", "DUMBBELL_ROW"),
        ("Bicep Curls", "OTHER", "CURL_GENERIC"),
        ("Lying Leg Curl", "MACHINE", "LEG_CURL_GENERIC"),  # not a biceps curl
        ("Leg Extension", "MACHINE", "MACHINE_LEG_EXTENSION"),  # not a triceps extension
        ("Pull-ups", "BODYWEIGHT", "PULL_UP_GENERIC"),
        ("Farmer's Walk", "OTHER", "FARMERS_WALK"),
        ("Rowing Machine", "MACHINE", "ROWING_MACHINE"),  # not a row
        ("Leg Swings", "OTHER", "FORWARD_AND_BACKWARD_LEG_SWINGS"),  # not a kettlebell swing
        ("Mystery Movement", "OTHER", FALLBACK_EXERCISE_TYPE),
    ],
)
def test_exercise_names_map_to_strava_types(name, equipment, expected):
    assert strava_exercise_type(name, equipment) == expected


# ---------------------------------------------------------------- client time zones


def _ad_hoc_log(client_id: str, **extra) -> dict:
    return {
        "clientId": client_id,
        "name": "Push day",
        "startedAt": T0.isoformat(),
        "finishedAt": (T0 + timedelta(minutes=30)).isoformat(),
        "entries": [
            {
                "exerciseName": "Barbell Bench Press", "plannedSets": 2, "plannedReps": 5, "plannedWeightKg": 80,
                "sets": [
                    {"setIndex": 1, "targetReps": 5, "repsCompleted": 5, "weightKg": 80, "completed": True,
                     "durationSeconds": 200, "completedAt": (T0 + timedelta(minutes=10)).isoformat()},
                    {"setIndex": 2, "targetReps": 5, "repsCompleted": 4, "weightKg": 80, "completed": True,
                     "completedAt": (T0 + timedelta(minutes=14)).isoformat()},
                ],
            },
            {
                # Logged second but its set was done first: sets go to Strava chronologically.
                "exerciseName": "dumbbell row", "plannedSets": 2, "plannedReps": 10, "plannedWeightKg": 30,
                "sets": [
                    {"setIndex": 1, "targetReps": 10, "repsCompleted": 10, "weightKg": 30.123, "completed": True,
                     "completedAt": (T0 + timedelta(minutes=5)).isoformat()},
                    {"setIndex": 2, "targetReps": 10, "weightKg": 30, "skipped": True},
                ],
            },
            {
                # Not a Strava name: a custom exercise, uploaded as the generic type.
                "exerciseName": "Bodyweight Pushies", "plannedSets": 1, "plannedReps": 20, "plannedWeightKg": 0,
                "sets": [
                    {"setIndex": 1, "targetReps": 20, "repsCompleted": 20, "weightKg": 0, "completed": True,
                     "completedAt": (T0 + timedelta(minutes=20)).isoformat()},
                ],
            },
        ],
        "heartRateSamples": [
            {"recordedAt": (T0 + timedelta(seconds=s)).isoformat(), "bpm": bpm}
            for s, bpm in [(-30, 70), (0, 90), (0.4, 91), (60, 120), (60 * 31, 80)]
        ],
        **extra,
    }


def _stored_session(session_id: int) -> WorkoutSession:
    with db_session() as session:
        return session.get(WorkoutSession, session_id)


def test_log_workout_records_the_clients_time_zone():
    logged = gql(LOG, i=_ad_hoc_log("tz-1", timeZone="America/New_York", utcOffsetSeconds=-18000))["logWorkout"]
    ws = _stored_session(logged["id"])
    assert (ws.time_zone, ws.utc_offset_seconds) == ("America/New_York", -18000)


def test_finish_workout_records_the_clients_time_zone():
    seed_plan()
    started = start_workout()
    gql(
        "mutation($s: Int!) { finishWorkout(sessionId: $s, timeZone: \"Europe/Berlin\", utcOffsetSeconds: 3600) { id } }",
        s=started["id"],
    )
    ws = _stored_session(started["id"])
    assert (ws.time_zone, ws.utc_offset_seconds) == ("Europe/Berlin", 3600)


def test_out_of_range_utc_offset_is_rejected():
    error = gql_error(LOG, i=_ad_hoc_log("tz-bad", utcOffsetSeconds=20 * 3600))
    assert "utc_offset_seconds" in error
    assert gql("{ workoutHistory { sessionId } }")["workoutHistory"] == []


def _utc_offset(session_id: int) -> int:
    with db_session() as session:
        return schema_module._session_utc_offset_seconds(session, session.get(WorkoutSession, session_id))


def test_utc_offset_prefers_the_zone_then_the_reported_offset_then_the_users_last_zone():
    # Zone wins (DST-aware for the start time), even if the reported offset disagrees.
    a = gql(LOG, i=_ad_hoc_log("off-a", timeZone="America/New_York", utcOffsetSeconds=-14400))["logWorkout"]
    assert _utc_offset(a["id"]) == -18000
    # A zone this server doesn't know falls back to the reported offset.
    b = gql(LOG, i=_ad_hoc_log("off-b", timeZone="Mars/Olympus_Mons", utcOffsetSeconds=7200))["logWorkout"]
    assert _utc_offset(b["id"]) == 7200
    assert _stored_session(b["id"]).time_zone == "Mars/Olympus_Mons"
    # An older client that sent nothing borrows the user's most recent zone.
    c = gql(LOG, i=_ad_hoc_log("off-c"))["logWorkout"]
    assert _utc_offset(c["id"]) == 7200


# ---------------------------------------------------------------- JSON upload document


def test_strength_upload_document():
    logged = gql(LOG, i=_ad_hoc_log("doc-1", timeZone="America/New_York"))["logWorkout"]
    with db_session() as session:
        ws = session.get(WorkoutSession, logged["id"])
        doc = schema_module._build_strava_strength_upload(session, ws, -18000)

    assert {k: doc[k] for k in ("version", "start_time", "utc_offset", "elapsed_time")} == {
        "version": "1.0",
        "start_time": "2026-12-01T23:00:00Z",
        "utc_offset": -18000,
        "elapsed_time": 1800,
    }
    assert doc["sets"] == [
        {"exercise_type": "DUMBBELL_ROW", "repetitions": 10, "weight": 30.12},
        {"exercise_type": "BARBELL_BENCH_PRESS", "repetitions": 5, "weight": 80.0},
        {"exercise_type": "BARBELL_BENCH_PRESS", "repetitions": 4, "weight": 80.0},
        {"exercise_type": "TOTAL_BODY_GENERIC", "repetitions": 20},  # no weight for bodyweight
    ]
    # Samples before the start / after the finish are dropped; one per second.
    assert doc["streams"] == {"time": [0, 60], "heartrate": [90, 120]}


# ---------------------------------------------------------------- sending


@pytest.fixture
def strava(monkeypatch):
    """Fake Strava: records uploads / created activities instead of calling the API."""
    calls: dict[str, list] = {"upload": [], "create": []}

    def fake_upload(access_token, file_bytes, **kwargs):
        calls["upload"].append({"token": access_token, "doc": json.loads(file_bytes), **kwargs})
        return {"id": 555, "id_str": "555", "error": None, "status": "Your activity is still being processed."}

    def fake_create(access_token, payload):
        calls["create"].append(payload)
        return {"id": 777}

    monkeypatch.setattr(schema_module, "is_strava_configured", lambda: True)
    monkeypatch.setattr(schema_module, "upload_activity", fake_upload)
    monkeypatch.setattr(schema_module, "create_activity", fake_create)
    monkeypatch.setattr(
        schema_module, "get_upload",
        lambda token, upload_id: {"id": upload_id, "error": None, "activity_id": 9001},
    )

    gql("{ workoutHistory { sessionId } }")  # creates the default user
    with db_session() as session:
        session.add(
            OAuthConnection(
                user_id=schema_module.DEFAULT_USER_ID,
                provider=OAuthProvider.STRAVA,
                access_token="token",
                refresh_token="refresh",
                expires_at=datetime.utcnow() + timedelta(hours=6),
            )
        )
        session.commit()
    return calls


def test_send_uploads_sets_as_strava_json(strava):
    logged = gql(LOG, i=_ad_hoc_log("send-1", timeZone="America/New_York"))["logWorkout"]

    result = gql(SEND, s=logged["id"])["sendWorkoutToStrava"]
    assert result == {"ok": True, "message": "Workout sent to Strava", "activityId": "9001"}

    [upload] = strava["upload"]
    assert upload["data_type"] == "json"
    assert upload["sport_type"] == "WeightTraining"
    assert upload["content_type"] == "application/json"
    assert upload["filename"] == upload["external_id"] == f"workout-session-{logged['id']}.json"
    assert upload["doc"]["utc_offset"] == -18000
    assert len(upload["doc"]["sets"]) == 4
    assert strava["create"] == []

    with db_session() as session:
        export = session.query(WorkoutExport).filter_by(session_id=logged["id"]).one()
        assert export.payload_json["transport"]["mode"] == "json_upload"
        assert "streams" not in export.payload_json["transport"]["file"]
        assert export.payload_json["transport"]["hr_stream_points"] == 2


def test_send_without_completed_sets_creates_a_plain_activity_in_local_time(strava):
    payload = _ad_hoc_log("send-2", timeZone="America/New_York")
    for entry in payload["entries"]:
        entry["sets"] = [{"setIndex": 1, "targetReps": 5, "weightKg": 10, "skipped": True}]
    logged = gql(LOG, i=payload)["logWorkout"]

    assert gql(SEND, s=logged["id"])["sendWorkoutToStrava"]["ok"] is True
    assert strava["upload"] == []
    [created] = strava["create"]
    assert created["sport_type"] == "WeightTraining"
    assert created["start_date_local"] == "2026-12-01T18:00:00-05:00"
