from __future__ import annotations

from datetime import datetime, timedelta

from app import records as rec
from app.models import EquipmentType

T0 = datetime(2025, 1, 1, 12, 0, 0)


def lb(value: float) -> float:
    return rec.unit_to_kg(value, "lb")


def session(sid: int, day: int, sets: list[tuple[int, float, int]], in_progress: bool = False):
    return rec.LoggedSession(
        session_id=sid,
        when=T0 + timedelta(days=day),
        name=f"Day {sid}",
        in_progress=in_progress,
        sets=[rec.LoggedSet(exercise_id=e, weight_kg=lb(w), reps=r) for e, w, r in sets],
    )


EXERCISES = {
    1: rec.ExerciseInfo(exercise_id=1, name="Squat", equipment="BARBELL"),
    2: rec.ExerciseInfo(exercise_id=2, name="Bicep Curls", equipment="DUMBBELL"),
}


def kinds_for(analysis: rec.Analysis, sid: int) -> list[str]:
    return [a.kind for a in analysis.achievements_for_session(sid)]


def active_goal(analysis: rec.Analysis, exercise_id: int, category: str) -> rec.GoalStatus:
    return next(
        g
        for g in analysis.goals
        if g.exercise_id == exercise_id and g.category == category and not g.achieved
    )


def test_ladders():
    assert [m for _, m in zip(range(5), rec.plate_milestones("lb"))] == [135, 225, 315, 405, 495]
    assert [m for _, m in zip(range(3), rec.plate_milestones("kg"))] == [60, 100, 140]
    assert [m for _, m in zip(range(7), rec.round_milestones("lb"))] == [25, 50, 75, 100, 150, 200, 250]
    # 100 kg is both round and a plate milestone: only the plate goal is generated for barbells.
    barbell_kg = [m for _, m in zip(range(12), rec.exercise_round_milestones("kg", True))]
    assert 100 not in barbell_kg and 60 not in barbell_kg
    assert rec.plate_label(225, "lb") == "2 plates"
    assert rec.plate_label(135, "lb") == "1 plate"


def test_next_workout_volume_target():
    assert rec.next_workout_volume_target(12340) == 13000
    assert rec.next_workout_volume_target(4200) == 4400
    assert rec.next_workout_volume_target(13000) == 14000
    assert rec.next_workout_volume_target(0) == 1000


def test_equipment_detection():
    E = EquipmentType
    cases = {
        "Squat": E.BARBELL,
        "Bench Press": E.BARBELL,
        "Overhead Press": E.BARBELL,
        "Romanian Deadlift": E.BARBELL,
        "Barbell Curl": E.BARBELL,
        "Dumbbell Rows": E.DUMBBELL,
        "Incline DB Bench Press": E.DUMBBELL,
        "Goblet Squat": E.DUMBBELL,
        "Kettlebell Swing": E.KETTLEBELL,
        "Leg Press": E.MACHINE,
        "Hack Squat": E.MACHINE,
        "Smith Machine Bench": E.MACHINE,
        "Leg Curl": E.MACHINE,
        "Lat Pulldown": E.CABLE,
        "Tricep Pressdowns": E.CABLE,
        "Face Pulls": E.CABLE,
        "Pull-ups": E.BODYWEIGHT,
        "Banded Pull Apart": E.BAND,
        "Bicep Curls": E.OTHER,  # ambiguous: let the user pick
    }
    for name, expected in cases.items():
        assert rec.guess_equipment(name) == expected, name
    # Catalog equipment wins over name heuristics, unless the catalog doesn't know.
    assert rec.guess_equipment("Bench Press", E.DUMBBELL) == E.DUMBBELL
    assert rec.guess_equipment("Bench Press", E.OTHER) == E.BARBELL
    assert rec.ExerciseInfo(1, "x", equipment="BARBELL").is_barbell
    assert not rec.ExerciseInfo(1, "x", equipment="MACHINE").is_barbell


def test_first_session_sets_baseline_without_pr_noise():
    a = rec.analyze([session(1, 0, [(1, 185, 5), (1, 185, 5)])], EXERCISES, unit="lb")
    kinds = kinds_for(a, 1)
    assert rec.PR_WEIGHT not in kinds and rec.PR_E1RM not in kinds
    # Milestones still count on the first workout, but only the highest one is celebrated.
    plates = [x for x in a.achievements if x.kind == rec.MILESTONE_PLATE]
    assert [p.title for p in plates] == ["Squat: 1 plate!"]
    rounds = [x for x in a.achievements if x.kind == rec.MILESTONE_ROUND]
    assert len(rounds) == 1 and "150 lb" in rounds[0].title
    assert "also passed" in rounds[0].detail
    # ...while every crossed milestone gets a trophy with its date.
    assert set(a.exercises[1].round_hits) == {25, 50, 75, 100, 150}


def test_weight_pr_and_milestones_and_next_goals():
    a = rec.analyze(
        [
            session(1, 0, [(1, 185, 5)]),
            session(2, 2, [(1, 205, 3)]),
            session(3, 4, [(1, 225, 1)]),
        ],
        EXERCISES,
        unit="lb",
    )
    assert rec.PR_WEIGHT in kinds_for(a, 2)
    s3 = a.achievements_for_session(3)
    assert any(x.kind == rec.MILESTONE_PLATE and "2 plates" in x.title for x in s3)
    assert any(x.kind == rec.PR_WEIGHT for x in s3)
    # 200 lb round milestone was hit in session 2.
    assert a.exercises[1].round_hits[200][0] == 2

    plate_goal = active_goal(a, 1, rec.CATEGORY_PLATE)
    assert plate_goal.target_value == 315
    assert plate_goal.current_value == 225
    round_goal = active_goal(a, 1, rec.CATEGORY_ROUND)
    assert round_goal.target_value == 250
    assert abs(round_goal.progress - 225 / 250) < 1e-9

    heaviest = a.exercises[1].heaviest
    assert heaviest is not None and heaviest.session_id == 3 and heaviest.reps == 1


def test_non_barbell_has_no_plate_goals():
    a = rec.analyze([session(1, 0, [(2, 40, 10)])], EXERCISES, unit="lb")
    cats = {g.category for g in a.goals if g.exercise_id == 2}
    assert cats == {rec.CATEGORY_ROUND}
    assert active_goal(a, 2, rec.CATEGORY_ROUND).target_value == 50


def test_lb_conversion_does_not_create_phantom_records():
    # Logged 135 lb stored as kg must compare equal to 135 lb later (no fake PRs from float noise).
    a = rec.analyze(
        [session(1, 0, [(1, 135, 5)]), session(2, 1, [(1, 135.0000001, 5)])],
        EXERCISES,
        unit="lb",
    )
    assert [k for k in kinds_for(a, 2) if k != rec.MILESTONE_LIFETIME_VOLUME] == []
    assert 135 in a.exercises[1].plate_hits


def test_workout_volume_record_and_lifetime_milestones():
    a = rec.analyze(
        [
            session(1, 0, [(1, 100, 10), (1, 100, 10)]),  # 2,000 lb
            session(2, 1, [(1, 100, 10)]),  # 1,000 lb
            session(3, 2, [(1, 100, 10), (1, 100, 10), (1, 100, 5)]),  # 2,500 lb
        ],
        EXERCISES,
        unit="lb",
    )
    assert rec.PR_WORKOUT_VOLUME not in kinds_for(a, 2)
    assert rec.PR_WORKOUT_VOLUME in kinds_for(a, 3)
    assert a.best_workout is not None and a.best_workout.session_id == 3
    assert round(rec.kg_to_unit(a.lifetime_volume_kg, "lb")) == 5500
    assert set(a.lifetime_hits) == {1000, 2500, 5000}
    assert a.lifetime_hits[5000][0] == 3
    wv = next(g for g in a.goals if g.category == rec.CATEGORY_WORKOUT_VOLUME)
    assert wv.target_value == 2600 and wv.current_value == 2500


def test_exercise_volume_and_e1rm_prs():
    a = rec.analyze(
        [session(1, 0, [(1, 200, 5)]), session(2, 1, [(1, 200, 8)])],
        EXERCISES,
        unit="lb",
    )
    kinds = kinds_for(a, 2)
    assert rec.PR_E1RM in kinds
    assert rec.PR_EXERCISE_VOLUME in kinds
    assert rec.PR_WEIGHT not in kinds
    # Same weight with more reps upgrades the heaviest record without a weight PR.
    assert a.exercises[1].heaviest.reps == 8


def test_custom_goals():
    goals = [
        rec.CustomGoal(1, "LIFT_WEIGHT", 1, 225, "lb", 5, "Two plates for five", T0),
        rec.CustomGoal(2, "WORKOUT_VOLUME", None, 3000, "lb", 1, None, T0),
        rec.CustomGoal(3, "LIFETIME_VOLUME", None, 100000, "lb", 1, None, T0),
    ]
    a = rec.analyze(
        [
            session(1, 0, [(1, 225, 3), (1, 225, 3)]),
            session(2, 1, [(1, 225, 5), (1, 225, 5), (1, 225, 5)]),
        ],
        EXERCISES,
        goals,
        unit="lb",
    )
    by_id = {g.custom_goal_id: g for g in a.goals if g.source == "CUSTOM"}
    assert by_id[1].achieved and by_id[1].achieved_session_id == 2
    assert by_id[1].title == "Squat 225 lb × 5"
    assert by_id[2].achieved and by_id[2].achieved_session_id == 2
    assert not by_id[3].achieved
    assert 0 < by_id[3].progress < 1
    assert [x.goal_key for x in a.achievements_for_session(2) if x.kind == rec.GOAL_COMPLETED] == [
        "custom:1",
        "custom:2",
    ]


def test_rep_goal_progress_uses_best_weight_for_those_reps():
    goals = [rec.CustomGoal(1, "LIFT_WEIGHT", 1, 225, "lb", 5, None, T0)]
    a = rec.analyze(
        [session(1, 0, [(1, 230, 1), (1, 200, 5)])], EXERCISES, goals, unit="lb"
    )
    g = next(x for x in a.goals if x.custom_goal_id == 1)
    assert not g.achieved
    assert g.current_value == 200


def test_in_progress_session_is_replayed_last():
    a = rec.analyze(
        [
            session(9, 5, [(1, 235, 1)], in_progress=True),
            session(1, 0, [(1, 225, 1)]),
        ],
        EXERCISES,
        unit="lb",
    )
    assert rec.PR_WEIGHT in kinds_for(a, 9)


def test_kg_unit_milestones():
    a = rec.analyze([session(1, 0, [(1, rec.kg_to_unit(100, "lb"), 1)])], EXERCISES, unit="kg")
    assert 100 in a.exercises[1].plate_hits
    assert 100 not in a.exercises[1].round_hits
    assert active_goal(a, 1, rec.CATEGORY_PLATE).target_value == 140


def test_weight_per_hand_defaults():
    E = EquipmentType
    assert rec.default_weight_per_hand("Dumbbell Rows", E.DUMBBELL)
    assert rec.default_weight_per_hand("Incline DB Press", E.DUMBBELL)
    assert not rec.default_weight_per_hand("Goblet Squat", E.DUMBBELL)
    assert not rec.default_weight_per_hand("Dumbbell Pullover", E.DUMBBELL)
    assert not rec.default_weight_per_hand("Kettlebell Swing", E.KETTLEBELL)
    assert rec.default_weight_per_hand("Double Kettlebell Front Squat", E.KETTLEBELL)
    assert not rec.default_weight_per_hand("Squat", E.BARBELL)


def test_per_hand_doubles_volume_but_not_weight_records():
    infos = {
        1: rec.ExerciseInfo(1, "Squat", equipment="BARBELL"),
        3: rec.ExerciseInfo(3, "Dumbbell Rows", equipment="DUMBBELL", weight_per_hand=True),
    }
    goals = [rec.CustomGoal(1, "WORKOUT_VOLUME", None, 2500, "lb", 1, None, T0)]
    a = rec.analyze(
        [session(1, 0, [(1, 100, 10), (3, 50, 10), (3, 50, 10)])],  # 1,000 + 2 x 2 x 500
        infos,
        goals,
        unit="lb",
    )
    assert round(rec.kg_to_unit(a.session_volume_kg[1], "lb")) == 3000
    assert round(rec.kg_to_unit(a.exercises[3].total_volume_kg, "lb")) == 2000
    assert round(rec.kg_to_unit(a.exercises[3].best_session_volume.value_kg, "lb")) == 2000
    # Heaviest lift and milestones stay per hand: "rowed the 50s", not "rowed 100".
    assert rec.display_weight(a.exercises[3].heaviest.weight_kg, "lb") == 50
    assert 50 in a.exercises[3].round_hits and 75 not in a.exercises[3].round_hits
    # Volume goals see the doubled number.
    assert next(g for g in a.goals if g.custom_goal_id == 1).achieved
