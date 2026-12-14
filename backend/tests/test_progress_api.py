"""API-level tests for records, goals, equipment and per-hand dumbbell volume."""

from __future__ import annotations

from conftest import complete_all_sets, finish, gql, seed_plan, start_workout

LB = 2.2046226218


def _lb(kg: float) -> float:
    return round(kg * LB, 1)


def _run_day(weight_kg: float | None = None, reps: int | None = None) -> dict:
    session = start_workout()
    complete_all_sets(session, weight_kg=weight_kg, reps=reps)
    return finish(session["id"])


def _exercise_id(name: str) -> int:
    return next(e["id"] for e in gql("{ exercises { id name } }")["exercises"] if e["name"] == name)


OVERVIEW = """
{ progressOverview(unit: "lb") {
    stats { totalWorkouts lifetimeVolumeKg bestWorkoutVolumeKg }
    exerciseRecords { exerciseName equipment isBarbell weightPerHand heaviest { weightKg reps } }
    goals { key category title achieved targetValue currentValue exerciseName source }
} }
"""


def test_progress_overview_auto_goals_and_plate_milestones():
    seed_plan()
    _run_day(weight_kg=225 / LB, reps=3)  # day A: squat at 2 plates
    data = gql(OVERVIEW)["progressOverview"]

    squat = next(r for r in data["exerciseRecords"] if r["exerciseName"] == "Squat")
    assert squat["equipment"] == "BARBELL" and squat["isBarbell"]
    assert _lb(squat["heaviest"]["weightKg"]) == 225

    squat_goals = [g for g in data["goals"] if g["exerciseName"] == "Squat"]
    open_plate = next(g for g in squat_goals if g["category"] == "PLATE" and not g["achieved"])
    assert open_plate["targetValue"] == 315
    done_plates = {g["targetValue"] for g in squat_goals if g["category"] == "PLATE" and g["achieved"]}
    assert done_plates == {135, 225}


def test_session_recap_reports_prs_and_milestones():
    seed_plan()
    _run_day(weight_kg=100 / LB, reps=3)  # A
    _run_day()  # B
    heavier = _run_day(weight_kg=140 / LB, reps=3)  # A again
    recap = gql(
        """query($id: Int!) { sessionRecap(sessionId: $id, unit: "lb") {
            achievements { kind exerciseName goalKey } nextGoals { title } } }""",
        id=heavier["id"],
    )["sessionRecap"]
    kinds = {a["kind"] for a in recap["achievements"]}
    assert {"PR_WEIGHT", "PR_E1RM", "MILESTONE_PLATE"} <= kinds
    assert recap["nextGoals"]


def test_custom_goal_lifecycle():
    seed_plan()
    _run_day(weight_kg=100 / LB, reps=5)
    squat_id = _exercise_id("Squat")

    rejected = gql(
        """mutation($e: Int!) { createGoal(input: {kind: LIFT_WEIGHT, exerciseId: $e, targetValue: 95, unit: "lb"}) { ok message } }""",
        e=squat_id,
    )["createGoal"]
    assert not rejected["ok"] and "already" in rejected["message"]

    created = gql(
        """mutation($e: Int!) { createGoal(input: {kind: LIFT_WEIGHT, exerciseId: $e, targetValue: 120, targetReps: 3, unit: "lb"}) {
            ok goal { customGoalId achieved title } } }""",
        e=squat_id,
    )["createGoal"]
    assert created["ok"] and not created["goal"]["achieved"]
    goal_id = created["goal"]["customGoalId"]

    _run_day()  # B
    _run_day(weight_kg=120 / LB, reps=3)  # A at the target
    goal = next(g for g in gql(OVERVIEW)["progressOverview"]["goals"] if g["key"] == f"custom:{goal_id}")
    assert goal["achieved"]

    assert gql("mutation($id: Int!) { deleteGoal(goalId: $id) { ok } }", id=goal_id)["deleteGoal"]["ok"]
    missing_exercise = gql(
        "mutation { createGoal(input: {kind: LIFT_WEIGHT, targetValue: 300}) { ok message } }"
    )["createGoal"]
    assert not missing_exercise["ok"] and "exercise" in missing_exercise["message"].lower()


def test_equipment_override_controls_plate_goals_and_plate_math():
    seed_plan()
    _run_day(weight_kg=225 / LB, reps=3)
    squat_id = _exercise_id("Squat")

    gql("mutation($e: Int!) { setExerciseEquipment(exerciseId: $e, equipment: MACHINE) { ok } }", e=squat_id)
    data = gql(OVERVIEW)["progressOverview"]
    assert not any(g["category"] == "PLATE" for g in data["goals"] if g["exerciseName"] == "Squat")

    # The same setting feeds the equipment used for plate math / warm-ups on workout entries.
    _run_day()  # B, so the next workout is day A (squat) again
    session = gql("mutation { startWorkout { id entries { exerciseName equipmentType } } }")["startWorkout"]
    squat_entry = next(e for e in session["entries"] if e["exerciseName"] == "Squat")
    assert squat_entry["equipmentType"] == "MACHINE"
    gql("mutation($id: Int!) { cancelWorkout(sessionId: $id) { ok } }", id=session["id"])

    gql("mutation($e: Int!) { setExerciseEquipment(exerciseId: $e, equipment: null) { ok } }", e=squat_id)
    plan = gql("{ activePlan { workouts { exercises { exerciseName equipment equipmentOverride } } } }")
    squat = next(
        e for w in plan["activePlan"]["workouts"] for e in w["exercises"] if e["exerciseName"] == "Squat"
    )
    assert squat["equipment"] == "BARBELL" and squat["equipmentOverride"] is None
    session = gql("mutation { startWorkout { entries { exerciseName equipmentType } } }")["startWorkout"]
    assert next(e for e in session["entries"] if e["exerciseName"] == "Squat")["equipmentType"] == "BARBELL"


def test_per_hand_dumbbells_double_volume_everywhere():
    seed_plan()
    _run_day()  # A (squat)
    curls = _run_day(weight_kg=20, reps=10)  # B: "Curl" 3x10 @ 20 kg -> 600 kg one-handed
    curl_id = _exercise_id("Curl")

    def curl_volume() -> tuple[float, float]:
        history = gql('{ workoutHistory(limit: 10, unit: "lb") { sessionId totalVolumeKg exercises { exerciseName volumeKg weightPerHand } } }')
        item = next(h for h in history["workoutHistory"] if h["sessionId"] == curls["id"])
        ex = next(e for e in item["exercises"] if e["exerciseName"] == "Curl")
        return item["totalVolumeKg"], ex["volumeKg"]

    assert curl_volume() == (600, 600)

    gql("mutation($e: Int!) { setExerciseEquipment(exerciseId: $e, equipment: DUMBBELL) { ok } }", e=curl_id)
    assert curl_volume() == (1200, 1200)
    record = next(
        r for r in gql(OVERVIEW)["progressOverview"]["exerciseRecords"] if r["exerciseName"] == "Curl"
    )
    assert record["weightPerHand"] and record["heaviest"]["weightKg"] == 20  # records stay per hand

    gql("mutation($e: Int!) { setExerciseWeightPerHand(exerciseId: $e, perHand: false) { ok } }", e=curl_id)
    assert curl_volume() == (600, 600)
