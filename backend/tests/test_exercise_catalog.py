"""The Strava exercise catalog: syncing, linking new exercises, and porting old ones."""

from __future__ import annotations

from sqlalchemy import func, select

from conftest import gql

from app.db import apply_sqlite_migrations, db_session, engine
from app.exercise_catalog import (
    port_unlinked_exercises,
    strava_catalog_rows,
    sync_strava_catalog,
)
from app.main import on_startup
from app.models import Exercise, ExerciseCatalogItem

EXERCISES = "{ exercises { name stravaExerciseType stravaName stravaLabel } }"
CATALOG = "{ exerciseCatalog { sourceExerciseId canonicalName movementCategory equipmentType source aliases } }"


def _exercise(name: str) -> dict:
    return next(e for e in gql(EXERCISES)["exercises"] if e["name"] == name)


def _add_exercise_to_plan(name: str) -> None:
    gql(
        """mutation($n: String!) { seedPlan(planName: "P", totalWeeks: null, activate: true, exercises: [],
             workouts: [{ name: "A", sequenceIndex: 0, exercises: [
               { exerciseName: $n, sets: 3, reps: 5, targetWeightKg: 50, progressionType: NONE }] }]) { planId } }""",
        n=name,
    )


def test_catalog_lists_every_strava_exercise_once():
    catalog = gql(CATALOG)["exerciseCatalog"]
    assert len(catalog) == len(strava_catalog_rows()) == 656
    assert len({c["sourceExerciseId"] for c in catalog}) == 656
    assert len({c["canonicalName"].lower() for c in catalog}) == 656, "names must be unique to resolve by name"
    assert {c["source"] for c in catalog} == {"STRAVA"}

    squat = next(c for c in catalog if c["sourceExerciseId"] == "BARBELL_BACK_SQUAT")
    assert squat["canonicalName"] == "Barbell Back Squat"
    assert squat["movementCategory"] == "Squat"
    assert squat["equipmentType"] == "BARBELL"
    assert "Back Squat" in squat["aliases"]
    generic = next(c for c in catalog if c["sourceExerciseId"] == "TOTAL_BODY_GENERIC")
    assert generic["canonicalName"] == "Total Body (Generic)"


def test_sync_is_idempotent():
    with db_session() as session:
        sync_strava_catalog(session)
        sync_strava_catalog(session)
        session.commit()
        total = session.scalar(select(func.count(ExerciseCatalogItem.id)))
    assert total == 656


def test_picking_a_strava_exercise_links_it_with_no_label():
    _add_exercise_to_plan("barbell back squat")  # case/punctuation-insensitive
    assert _exercise("barbell back squat") == {
        "name": "barbell back squat",
        "stravaExerciseType": "BARBELL_BACK_SQUAT",
        "stravaName": "Barbell Back Squat",
        "stravaLabel": None,
    }


def test_custom_exercises_are_total_body_generic_with_a_label():
    _add_exercise_to_plan("Zercher Good Morning")
    assert _exercise("Zercher Good Morning") == {
        "name": "Zercher Good Morning",
        "stravaExerciseType": "TOTAL_BODY_GENERIC",
        "stravaName": "Total Body (Generic)",
        "stravaLabel": "Total Body (Generic)",
    }


def test_existing_exercises_are_ported_to_the_closest_strava_type():
    legacy = ["Squat", "Bench Press", "Overhead Press", "Deadlift", "Lat Pulldown", "Tricep Pressdowns",
              "Dumbbell Rows", "Bicep Curls", "Mystery Movement"]
    with db_session() as session:
        session.add_all([Exercise(name=name, catalog_item_id=None) for name in legacy])
        session.commit()
        ported = dict(port_unlinked_exercises(session))
        session.commit()
        assert port_unlinked_exercises(session) == [], "only runs for unlinked exercises"

    assert ported == {
        "Squat": "BARBELL_BACK_SQUAT",
        "Bench Press": "BARBELL_BENCH_PRESS",
        "Overhead Press": "OVERHEAD_BARBELL_PRESS",
        "Deadlift": "BARBELL_DEADLIFT",
        "Lat Pulldown": "LAT_PULLDOWN",
        "Tricep Pressdowns": "CABLE_TRICEPS_PUSHDOWN",
        "Dumbbell Rows": "DUMBBELL_ROW",
        "Bicep Curls": "CURL_GENERIC",
        "Mystery Movement": "TOTAL_BODY_GENERIC",
    }
    # The custom name stays; the Strava name becomes its label.
    assert _exercise("Squat")["stravaLabel"] == "Barbell Back Squat"
    assert _exercise("Bicep Curls")["stravaLabel"] == "Curl (Generic)"


def test_wger_rows_are_dropped_and_their_exercises_relinked():
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO exercise_catalog_items (source, source_exercise_id, canonical_name, name_normalized, "
            "equipment_type, is_active, created_at, updated_at) "
            "VALUES ('WGER', '73', 'Squat', 'squat', 'BARBELL', 1, '2025-01-01', '2025-01-01')"
        )
        wger_id = conn.exec_driver_sql("SELECT id FROM exercise_catalog_items WHERE source = 'WGER'").scalar()
        conn.exec_driver_sql(
            "INSERT INTO exercise_catalog_aliases (catalog_item_id, alias, alias_normalized, alias_kind, is_active, "
            f"created_at, updated_at) VALUES ({wger_id}, 'Back squat', 'back squat', 'SOURCE_NAME', 1, '2025-01-01', "
            "'2025-01-01')"
        )
        conn.exec_driver_sql(f"INSERT INTO exercises (name, catalog_item_id, created_at) VALUES ('Squat', {wger_id}, '2025-01-01')")

    apply_sqlite_migrations()
    on_startup()

    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM exercise_catalog_items WHERE source = 'WGER'").scalar() == 0
    assert _exercise("Squat")["stravaExerciseType"] == "BARBELL_BACK_SQUAT"
