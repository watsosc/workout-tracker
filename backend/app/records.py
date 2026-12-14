"""Personal records, milestones and goals.

Everything here is *derived* from logged sets: we replay completed workouts in chronological
order and track running bests. That keeps records, milestone dates and goal completion
consistent with history (and backfills automatically for workouts logged before this existed).

Only user-created goals are persisted (see ``models.Goal``); auto goals such as the next
round number or the next full plate are computed from the current bests.

Weights are stored in kg. Comparisons are made in the user's display unit after snapping to
0.5 increments (mirroring the UI), so a set logged as 135 lb is never treated as 134.99 lb.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable, Iterator

from sqlalchemy import and_, or_, select

from .models import (
    EquipmentType,
    Exercise,
    ExerciseCatalogItem,
    Goal,
    GoalKind,
    PlanWorkout,
    SessionExerciseEntry,
    SessionSet,
    UserExerciseSetting,
    WorkoutSession,
    WorkoutSessionStatus,
)

LB_PER_KG = 2.2046226218
EPS = 1e-6

# Achievement kinds
PR_WEIGHT = "PR_WEIGHT"
PR_E1RM = "PR_E1RM"
PR_EXERCISE_VOLUME = "PR_EXERCISE_VOLUME"
PR_WORKOUT_VOLUME = "PR_WORKOUT_VOLUME"
MILESTONE_ROUND = "MILESTONE_ROUND"
MILESTONE_PLATE = "MILESTONE_PLATE"
MILESTONE_LIFETIME_VOLUME = "MILESTONE_LIFETIME_VOLUME"
GOAL_COMPLETED = "GOAL_COMPLETED"

# Goal categories
CATEGORY_ROUND = "ROUND_NUMBER"
CATEGORY_PLATE = "PLATE"
CATEGORY_WORKOUT_VOLUME = "WORKOUT_VOLUME"
CATEGORY_LIFETIME_VOLUME = "LIFETIME_VOLUME"
CATEGORY_CUSTOM = "CUSTOM"


# ---------------------------------------------------------------------------
# Units + formatting
# ---------------------------------------------------------------------------


def normalize_unit(unit: str | None) -> str:
    return "kg" if (unit or "").strip().lower() == "kg" else "lb"


def kg_to_unit(value_kg: float, unit: str) -> float:
    return value_kg * LB_PER_KG if unit == "lb" else value_kg


def unit_to_kg(value: float, unit: str) -> float:
    return value / LB_PER_KG if unit == "lb" else value


def snap_half(value: float) -> float:
    # Mirrors `Math.round(value * 2) / 2` used by the UI (round half up).
    return math.floor(value * 2 + 0.5) / 2


def display_weight(value_kg: float, unit: str) -> float:
    return snap_half(kg_to_unit(value_kg, unit))


def display_volume(value_kg: float, unit: str) -> float:
    return float(round(kg_to_unit(value_kg, unit)))


def fmt_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.1f}"


def fmt_weight(value: float, unit: str) -> str:
    return f"{fmt_number(value)} {unit}"


def estimated_1rm_kg(weight_kg: float, reps: int) -> float:
    # Same Epley-style estimate used by analytics + baseline updates.
    return weight_kg * (1.0 + (reps / 30.0))


# ---------------------------------------------------------------------------
# Milestone ladders
# ---------------------------------------------------------------------------


def bar_and_plate(unit: str) -> tuple[float, float]:
    return (45.0, 45.0) if unit == "lb" else (20.0, 20.0)


def round_milestones(unit: str) -> Iterator[float]:
    """Round-number targets: lb 25/50/75/100 then every 50; kg every 10 to 100 then every 25."""
    if unit == "lb":
        yield from (25.0, 50.0, 75.0)
        value, step = 100.0, 50.0
    else:
        yield from (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0)
        value, step = 100.0, 25.0
    while True:
        yield value
        value += step


def plate_milestones(unit: str) -> Iterator[float]:
    """Full plates per side on a standard bar: 135/225/315... lb or 60/100/140... kg."""
    bar, plate = bar_and_plate(unit)
    n = 1
    while True:
        yield bar + 2 * plate * n
        n += 1


def plate_count(value: float, unit: str) -> int:
    bar, plate = bar_and_plate(unit)
    return int(round((value - bar) / (2 * plate)))


def plate_label(value: float, unit: str) -> str:
    n = plate_count(value, unit)
    return f"{n} plate" if n == 1 else f"{n} plates"


def exercise_round_milestones(unit: str, is_barbell: bool) -> Iterator[float]:
    # Avoid duplicate goals when a round number is also a plate milestone (e.g. 100 kg).
    if not is_barbell:
        yield from round_milestones(unit)
        return
    bar, plate = bar_and_plate(unit)
    for value in round_milestones(unit):
        n = (value - bar) / (2 * plate)
        if n >= 1 and abs(n - round(n)) < EPS:
            continue
        yield value


def lifetime_volume_milestones(unit: str) -> Iterator[float]:
    # 1k, 2.5k, 5k, 10k, 25k, 50k, 100k, 250k, ...
    exponent = 3
    while True:
        for mantissa in (1.0, 2.5, 5.0):
            yield mantissa * (10**exponent)
        exponent += 1


def milestones_in_range(
    ladder: Callable[[], Iterator[float]],
    low_exclusive: float,
    high_inclusive: float,
) -> list[float]:
    out: list[float] = []
    for value in ladder():
        if value > high_inclusive + EPS:
            break
        if value > low_exclusive + EPS:
            out.append(value)
    return out


def next_milestone(ladder: Callable[[], Iterator[float]], above: float) -> float:
    for value in ladder():
        if value > above + EPS:
            return value
    raise RuntimeError("milestone ladders are infinite")  # pragma: no cover


def next_workout_volume_target(best: float) -> float:
    """Next 'nice' number roughly 5-10% above the best workout volume."""
    if best <= 0:
        return 1000.0
    raw = best * 0.1
    magnitude = 10 ** math.floor(math.log10(raw))
    step = max(m * magnitude for m in (1, 2, 5) if m * magnitude <= raw + EPS)
    return (math.floor(best / step + EPS) + 1) * step


# ---------------------------------------------------------------------------
# Equipment (plate goals only make sense for barbell lifts)
# ---------------------------------------------------------------------------

# Checked in order; first match wins. Specific equipment words beat movement names, so
# "Dumbbell Bench Press" is a dumbbell lift and "Hack Squat" a machine.
_EQUIPMENT_PATTERNS: list[tuple[EquipmentType, re.Pattern[str]]] = [
    (EquipmentType.BARBELL, re.compile(r"\b(barbell|bb|ez ?bar|trap ?bar|hex ?bar)\b")),
    (EquipmentType.DUMBBELL, re.compile(r"\b(dumbbells?|dumbells?|db|goblet)\b")),
    (EquipmentType.KETTLEBELL, re.compile(r"\b(kettlebells?|kb)\b")),
    (
        EquipmentType.MACHINE,
        re.compile(
            r"\b(machines?|smith|leg press|hack squats?|pec deck|leg extensions?|leg curls?|"
            r"hamstring curls?|hip abduct\w*|hip adduct\w*)\b"
        ),
    ),
    (
        EquipmentType.CABLE,
        re.compile(
            r"\b(cables?|pull ?downs?|press ?downs?|push ?downs?|face ?pulls?|crossovers?|"
            r"seated (cable )?rows?)\b"
        ),
    ),
    (EquipmentType.BAND, re.compile(r"\b(bands?|banded)\b")),
    (
        EquipmentType.BODYWEIGHT,
        re.compile(
            r"\b(bodyweight|pull ?ups?|chin ?ups?|push ?ups?|dips?|planks?|sit ?ups?|crunch(es)?|"
            r"inverted rows?)\b"
        ),
    ),
    (
        EquipmentType.BARBELL,
        re.compile(
            r"\b(squats?|bench|deadlifts?|dead lifts?|rdls?|overhead press|ohp|military press|"
            r"push press|strict press|press|pendlay|bent ?over rows?|power cleans?|cleans?|"
            r"snatch(es)?|jerks?|hip thrusts?|good mornings?)\b"
        ),
    ),
]


def guess_equipment(name: str, catalog_equipment: EquipmentType | None = None) -> EquipmentType:
    """Best guess when the user hasn't chosen. Ambiguous lifts (e.g. "Bicep Curls") are OTHER."""
    if catalog_equipment is not None and catalog_equipment != EquipmentType.OTHER:
        return catalog_equipment
    key = _normalize_name(name)
    for equipment, pattern in _EQUIPMENT_PATTERNS:
        if pattern.search(key):
            return equipment
    return EquipmentType.OTHER


def _normalize_name(name: str) -> str:
    return re.sub(r"[\-_/,]+", " ", name.strip().lower())


# Moves done holding ONE dumbbell/kettlebell even though the implement is usually paired.
_SINGLE_IMPLEMENT = re.compile(
    r"\b(goblet|pullovers?|single (dumbbell|db|kettlebell|kb)|(dumbbell|db) overhead (tricep|triceps) extensions?|"
    r"swings?|turkish get ?ups?)\b"
)
_DOUBLE_IMPLEMENT = re.compile(r"\b(double|pair|two|2)\b")


def default_weight_per_hand(name: str, equipment: EquipmentType | str) -> bool:
    """Whether the logged weight is per hand (two implements), so volume counts it twice."""
    value = equipment.value if isinstance(equipment, EquipmentType) else equipment
    key = _normalize_name(name)
    if value == EquipmentType.DUMBBELL.value:
        return not _SINGLE_IMPLEMENT.search(key)
    if value == EquipmentType.KETTLEBELL.value:
        return bool(_DOUBLE_IMPLEMENT.search(key))
    return False


def supports_weight_per_hand(equipment: EquipmentType | str) -> bool:
    value = equipment.value if isinstance(equipment, EquipmentType) else equipment
    return value in (EquipmentType.DUMBBELL.value, EquipmentType.KETTLEBELL.value)


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoggedSet:
    exercise_id: int
    weight_kg: float
    reps: int


@dataclass
class LoggedSession:
    session_id: int
    when: datetime
    name: str
    in_progress: bool = False
    sets: list[LoggedSet] = field(default_factory=list)


@dataclass(frozen=True)
class ExerciseInfo:
    exercise_id: int
    name: str
    equipment: str = EquipmentType.OTHER.value  # effective (override or auto)
    equipment_auto: str = EquipmentType.OTHER.value
    equipment_override: str | None = None
    weight_per_hand: bool = False  # effective
    weight_per_hand_auto: bool = False
    weight_per_hand_override: bool | None = None

    @property
    def is_barbell(self) -> bool:
        return self.equipment == EquipmentType.BARBELL.value

    @property
    def load_multiplier(self) -> int:
        """Implements moved per logged rep: 2 when weight is logged per hand."""
        return 2 if self.weight_per_hand else 1


@dataclass(frozen=True)
class CustomGoal:
    goal_id: int
    kind: str  # GoalKind value
    exercise_id: int | None
    target_value: float
    unit: str
    target_reps: int
    note: str | None
    created_at: datetime


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------


@dataclass
class Achievement:
    kind: str
    session_id: int
    achieved_at: datetime
    title: str
    detail: str
    exercise_id: int | None = None
    exercise_name: str | None = None
    value_kg: float | None = None
    previous_value_kg: float | None = None
    reps: int | None = None
    goal_key: str | None = None

    @property
    def key(self) -> str:
        """Stable identity within a session (used for 'already celebrated' de-duplication)."""
        return f"{self.kind}:{self.exercise_id or ''}:{self.goal_key or ''}"


@dataclass
class LiftRecord:
    value_kg: float
    weight_kg: float
    reps: int
    session_id: int
    achieved_at: datetime


@dataclass
class ExerciseStats:
    info: ExerciseInfo
    heaviest: LiftRecord | None = None
    best_e1rm: LiftRecord | None = None
    best_session_volume: LiftRecord | None = None
    total_sets: int = 0
    total_reps: int = 0
    total_volume_kg: float = 0.0
    session_count: int = 0
    first_at: datetime | None = None
    last_at: datetime | None = None
    # reps -> heaviest weight (kg) lifted for exactly that many reps
    best_weight_by_reps: dict[int, float] = field(default_factory=dict)
    # milestone value (display unit) -> (session_id, achieved_at)
    round_hits: dict[float, tuple[int, datetime]] = field(default_factory=dict)
    plate_hits: dict[float, tuple[int, datetime]] = field(default_factory=dict)

    def best_weight_for_reps(self, min_reps: int) -> float | None:
        weights = [w for r, w in self.best_weight_by_reps.items() if r >= min_reps]
        return max(weights) if weights else None


@dataclass
class GoalStatus:
    key: str
    source: str  # AUTO | CUSTOM
    kind: str  # GoalKind value
    category: str
    title: str
    unit: str
    target_value: float
    target_kg: float
    target_reps: int
    current_value: float
    progress: float
    achieved: bool
    achieved_at: datetime | None = None
    achieved_session_id: int | None = None
    exercise_id: int | None = None
    exercise_name: str | None = None
    custom_goal_id: int | None = None
    note: str | None = None
    created_at: datetime | None = None


@dataclass
class WorkoutVolumeRecord:
    session_id: int
    achieved_at: datetime
    name: str
    volume_kg: float


@dataclass
class Analysis:
    unit: str
    exercises: dict[int, ExerciseStats]
    achievements: list[Achievement]
    goals: list[GoalStatus]
    session_volume_kg: dict[int, float]
    lifetime_volume_kg: float
    total_sessions: int
    total_sets: int
    total_reps: int
    best_workout: WorkoutVolumeRecord | None
    lifetime_hits: dict[float, tuple[int, datetime]]

    def achievements_for_session(self, session_id: int) -> list[Achievement]:
        return [a for a in self.achievements if a.session_id == session_id]


# ---------------------------------------------------------------------------
# Core replay
# ---------------------------------------------------------------------------


def _custom_goal_title(goal: CustomGoal, exercise_name: str | None) -> str:
    if goal.kind == GoalKind.LIFT_WEIGHT.value:
        reps = f" × {goal.target_reps}" if goal.target_reps > 1 else ""
        return f"{exercise_name or 'Lift'} {fmt_weight(goal.target_value, goal.unit)}{reps}"
    if goal.kind == GoalKind.WORKOUT_VOLUME.value:
        return f"Workout volume {fmt_weight(goal.target_value, goal.unit)}"
    return f"Lifetime volume {fmt_weight(goal.target_value, goal.unit)}"


def _custom_goal_met_by_set(goal: CustomGoal, s: LoggedSet) -> bool:
    return (
        s.exercise_id == goal.exercise_id
        and s.reps >= max(1, goal.target_reps)
        and display_weight(s.weight_kg, goal.unit) >= goal.target_value - EPS
    )


def analyze(
    sessions: Iterable[LoggedSession],
    exercises: dict[int, ExerciseInfo],
    custom_goals: Iterable[CustomGoal] = (),
    unit: str = "lb",
) -> Analysis:
    unit = normalize_unit(unit)
    ordered = sorted(sessions, key=lambda s: (s.in_progress, s.when, s.session_id))
    goals_list = list(custom_goals)

    stats: dict[int, ExerciseStats] = {}
    achievements: list[Achievement] = []
    session_volume_kg: dict[int, float] = {}
    lifetime_kg = 0.0
    lifetime_hits: dict[float, tuple[int, datetime]] = {}
    best_workout: WorkoutVolumeRecord | None = None
    total_sets = 0
    total_reps = 0
    total_sessions = 0
    goal_hits: dict[int, tuple[int, datetime]] = {}

    def stats_for(exercise_id: int) -> ExerciseStats:
        row = stats.get(exercise_id)
        if row is None:
            info = exercises.get(exercise_id) or ExerciseInfo(
                exercise_id=exercise_id, name=f"Exercise {exercise_id}"
            )
            row = ExerciseStats(info=info)
            stats[exercise_id] = row
        return row

    for ws in ordered:
        sets = [s for s in ws.sets if s.reps > 0 and s.weight_kg >= 0]
        if not sets:
            continue
        total_sessions += 1
        sid, when = ws.session_id, ws.when

        by_exercise: dict[int, list[LoggedSet]] = defaultdict(list)
        for s in sets:
            by_exercise[s.exercise_id].append(s)

        workout_kg = 0.0
        for exercise_id, ex_sets in by_exercise.items():
            st = stats_for(exercise_id)
            name = st.info.name
            # Weights stay per hand for records; volume counts every implement moved.
            ex_volume_kg = sum(s.weight_kg * s.reps for s in ex_sets) * st.info.load_multiplier
            workout_kg += ex_volume_kg
            st.total_sets += len(ex_sets)
            st.total_reps += sum(s.reps for s in ex_sets)
            st.total_volume_kg += ex_volume_kg
            st.session_count += 1
            st.first_at = st.first_at or when
            st.last_at = when

            weighted = [s for s in ex_sets if s.weight_kg > 0]
            if not weighted:
                continue

            for s in weighted:
                prev = st.best_weight_by_reps.get(s.reps)
                if prev is None or s.weight_kg > prev:
                    st.best_weight_by_reps[s.reps] = s.weight_kg

            # Heaviest weight (ties broken by reps).
            top = max(weighted, key=lambda s: (display_weight(s.weight_kg, unit), s.reps))
            top_value = display_weight(top.weight_kg, unit)
            prev_top = st.heaviest
            prev_top_value = display_weight(prev_top.weight_kg, unit) if prev_top else None
            if prev_top_value is None or top_value > prev_top_value + EPS:
                if prev_top is not None:
                    achievements.append(
                        Achievement(
                            kind=PR_WEIGHT,
                            session_id=sid,
                            achieved_at=when,
                            title=f"New heaviest {name}",
                            detail=(
                                f"{fmt_weight(top_value, unit)} × {top.reps} "
                                f"(previous best {fmt_weight(prev_top_value, unit)})"
                            ),
                            exercise_id=exercise_id,
                            exercise_name=name,
                            value_kg=top.weight_kg,
                            previous_value_kg=prev_top.weight_kg,
                            reps=top.reps,
                        )
                    )
                st.heaviest = LiftRecord(top.weight_kg, top.weight_kg, top.reps, sid, when)
            elif abs(top_value - prev_top_value) < EPS and top.reps > prev_top.reps:
                st.heaviest = LiftRecord(top.weight_kg, top.weight_kg, top.reps, sid, when)

            # Milestones crossed this session (record all, celebrate the highest).
            low = prev_top_value or 0.0
            ladders: list[tuple[str, Callable[[], Iterator[float]], dict]] = [
                (
                    MILESTONE_ROUND,
                    lambda b=st.info.is_barbell: exercise_round_milestones(unit, b),
                    st.round_hits,
                )
            ]
            if st.info.is_barbell:
                ladders.append((MILESTONE_PLATE, lambda: plate_milestones(unit), st.plate_hits))
            for kind, ladder, hits in ladders:
                crossed = [m for m in milestones_in_range(ladder, low, top_value) if m not in hits]
                for m in crossed:
                    hits[m] = (sid, when)
                if not crossed:
                    continue
                m = crossed[-1]
                if kind == MILESTONE_PLATE:
                    _, plate = bar_and_plate(unit)
                    title = f"{name}: {plate_label(m, unit)}!"
                    detail = (
                        f"{fmt_weight(m, unit)} — {plate_count(m, unit)} × "
                        f"{fmt_weight(plate, unit)} per side"
                    )
                    goal_key = f"auto:plate:{exercise_id}:{fmt_number(m)}"
                else:
                    title = f"{name}: {fmt_weight(m, unit)} milestone"
                    detail = "New round-number lift"
                    goal_key = f"auto:round:{exercise_id}:{fmt_number(m)}"
                if len(crossed) > 1:
                    others = ", ".join(fmt_weight(x, unit) for x in crossed[:-1])
                    detail += f" (also passed {others})"
                achievements.append(
                    Achievement(
                        kind=kind,
                        session_id=sid,
                        achieved_at=when,
                        title=title,
                        detail=detail,
                        exercise_id=exercise_id,
                        exercise_name=name,
                        value_kg=unit_to_kg(m, unit),
                        goal_key=goal_key,
                    )
                )

            # Estimated 1RM.
            best_set = max(weighted, key=lambda s: estimated_1rm_kg(s.weight_kg, s.reps))
            e1rm = estimated_1rm_kg(best_set.weight_kg, best_set.reps)
            prev_e1rm = st.best_e1rm
            if prev_e1rm is None or (
                display_weight(e1rm, unit) > display_weight(prev_e1rm.value_kg, unit) + EPS
            ):
                if prev_e1rm is not None:
                    achievements.append(
                        Achievement(
                            kind=PR_E1RM,
                            session_id=sid,
                            achieved_at=when,
                            title=f"{name} estimated 1RM PR",
                            detail=(
                                f"≈ {fmt_weight(display_weight(e1rm, unit), unit)} from "
                                f"{fmt_weight(display_weight(best_set.weight_kg, unit), unit)} × "
                                f"{best_set.reps} (previous "
                                f"{fmt_weight(display_weight(prev_e1rm.value_kg, unit), unit)})"
                            ),
                            exercise_id=exercise_id,
                            exercise_name=name,
                            value_kg=e1rm,
                            previous_value_kg=prev_e1rm.value_kg,
                            reps=best_set.reps,
                        )
                    )
                st.best_e1rm = LiftRecord(e1rm, best_set.weight_kg, best_set.reps, sid, when)

            # Most volume for this exercise in a single workout.
            prev_vol = st.best_session_volume
            if prev_vol is None or (
                display_volume(ex_volume_kg, unit) > display_volume(prev_vol.value_kg, unit)
            ):
                if prev_vol is not None:
                    achievements.append(
                        Achievement(
                            kind=PR_EXERCISE_VOLUME,
                            session_id=sid,
                            achieved_at=when,
                            title=f"{name} volume PR",
                            detail=(
                                f"{fmt_weight(display_volume(ex_volume_kg, unit), unit)} in one "
                                f"workout (previous "
                                f"{fmt_weight(display_volume(prev_vol.value_kg, unit), unit)})"
                            ),
                            exercise_id=exercise_id,
                            exercise_name=name,
                            value_kg=ex_volume_kg,
                            previous_value_kg=prev_vol.value_kg,
                        )
                    )
                st.best_session_volume = LiftRecord(ex_volume_kg, 0.0, 0, sid, when)

        # Whole-workout volume.
        session_volume_kg[sid] = workout_kg
        total_sets += len(sets)
        total_reps += sum(s.reps for s in sets)
        if best_workout is None or display_volume(workout_kg, unit) > display_volume(
            best_workout.volume_kg, unit
        ):
            if best_workout is not None:
                achievements.append(
                    Achievement(
                        kind=PR_WORKOUT_VOLUME,
                        session_id=sid,
                        achieved_at=when,
                        title="Workout volume record",
                        detail=(
                            f"{fmt_weight(display_volume(workout_kg, unit), unit)} lifted in one "
                            f"workout (previous "
                            f"{fmt_weight(display_volume(best_workout.volume_kg, unit), unit)})"
                        ),
                        value_kg=workout_kg,
                        previous_value_kg=best_workout.volume_kg,
                    )
                )
            best_workout = WorkoutVolumeRecord(sid, when, ws.name, workout_kg)

        # Lifetime volume milestones.
        prev_lifetime = display_volume(lifetime_kg, unit)
        lifetime_kg += workout_kg
        crossed = milestones_in_range(
            lambda: lifetime_volume_milestones(unit), prev_lifetime, display_volume(lifetime_kg, unit)
        )
        for m in crossed:
            lifetime_hits[m] = (sid, when)
        if crossed:
            m = crossed[-1]
            achievements.append(
                Achievement(
                    kind=MILESTONE_LIFETIME_VOLUME,
                    session_id=sid,
                    achieved_at=when,
                    title=f"Lifetime volume: {fmt_weight(m, unit)}",
                    detail="Total weight moved across all workouts",
                    value_kg=unit_to_kg(m, unit),
                    goal_key=f"auto:lifetime:{fmt_number(m)}",
                )
            )

        # Custom goals.
        for goal in goals_list:
            if goal.goal_id in goal_hits:
                continue
            met = False
            if goal.kind == GoalKind.LIFT_WEIGHT.value:
                met = any(_custom_goal_met_by_set(goal, s) for s in sets)
            elif goal.kind == GoalKind.WORKOUT_VOLUME.value:
                met = kg_to_unit(workout_kg, goal.unit) >= goal.target_value - 0.5
            elif goal.kind == GoalKind.LIFETIME_VOLUME.value:
                met = kg_to_unit(lifetime_kg, goal.unit) >= goal.target_value - 0.5
            if not met:
                continue
            goal_hits[goal.goal_id] = (sid, when)
            ex_name = stats[goal.exercise_id].info.name if goal.exercise_id in stats else None
            achievements.append(
                Achievement(
                    kind=GOAL_COMPLETED,
                    session_id=sid,
                    achieved_at=when,
                    title=f"Goal complete: {_custom_goal_title(goal, ex_name)}",
                    detail=goal.note or "Custom goal achieved",
                    exercise_id=goal.exercise_id,
                    exercise_name=ex_name,
                    value_kg=unit_to_kg(goal.target_value, goal.unit),
                    reps=goal.target_reps if goal.kind == GoalKind.LIFT_WEIGHT.value else None,
                    goal_key=f"custom:{goal.goal_id}",
                )
            )

    analysis = Analysis(
        unit=unit,
        exercises=stats,
        achievements=achievements,
        goals=[],
        session_volume_kg=session_volume_kg,
        lifetime_volume_kg=lifetime_kg,
        total_sessions=total_sessions,
        total_sets=total_sets,
        total_reps=total_reps,
        best_workout=best_workout,
        lifetime_hits=lifetime_hits,
    )
    analysis.goals = _build_goals(analysis, exercises, goals_list, goal_hits)
    return analysis


def _progress(current: float, target: float) -> float:
    if target <= 0:
        return 1.0
    return max(0.0, min(1.0, current / target))


def _build_goals(
    analysis: Analysis,
    exercises: dict[int, ExerciseInfo],
    custom_goals: list[CustomGoal],
    goal_hits: dict[int, tuple[int, datetime]],
) -> list[GoalStatus]:
    unit = analysis.unit
    out: list[GoalStatus] = []

    for exercise_id, st in analysis.exercises.items():
        if st.heaviest is None:
            continue
        name = st.info.name
        best = display_weight(st.heaviest.weight_kg, unit)
        ladders: list[tuple[str, Callable[[], Iterator[float]], dict]] = [
            (CATEGORY_ROUND, lambda b=st.info.is_barbell: exercise_round_milestones(unit, b), st.round_hits)
        ]
        if st.info.is_barbell:
            ladders.append((CATEGORY_PLATE, lambda: plate_milestones(unit), st.plate_hits))

        for category, ladder, hits in ladders:
            prefix = "plate" if category == CATEGORY_PLATE else "round"

            def title_for(value: float) -> str:
                if category == CATEGORY_PLATE:
                    return f"{name} {plate_label(value, unit)} ({fmt_weight(value, unit)})"
                return f"{name} {fmt_weight(value, unit)}"

            for value, (sid, when) in sorted(hits.items()):
                out.append(
                    GoalStatus(
                        key=f"auto:{prefix}:{exercise_id}:{fmt_number(value)}",
                        source="AUTO",
                        kind=GoalKind.LIFT_WEIGHT.value,
                        category=category,
                        title=title_for(value),
                        unit=unit,
                        target_value=value,
                        target_kg=unit_to_kg(value, unit),
                        target_reps=1,
                        current_value=best,
                        progress=1.0,
                        achieved=True,
                        achieved_at=when,
                        achieved_session_id=sid,
                        exercise_id=exercise_id,
                        exercise_name=name,
                    )
                )
            target = next_milestone(ladder, best)
            out.append(
                GoalStatus(
                    key=f"auto:{prefix}:{exercise_id}:{fmt_number(target)}",
                    source="AUTO",
                    kind=GoalKind.LIFT_WEIGHT.value,
                    category=category,
                    title=title_for(target),
                    unit=unit,
                    target_value=target,
                    target_kg=unit_to_kg(target, unit),
                    target_reps=1,
                    current_value=best,
                    progress=_progress(best, target),
                    achieved=False,
                    exercise_id=exercise_id,
                    exercise_name=name,
                )
            )

    if analysis.best_workout is not None:
        best_volume = display_volume(analysis.best_workout.volume_kg, unit)
        target = next_workout_volume_target(best_volume)
        out.append(
            GoalStatus(
                key=f"auto:workout-volume:{fmt_number(target)}",
                source="AUTO",
                kind=GoalKind.WORKOUT_VOLUME.value,
                category=CATEGORY_WORKOUT_VOLUME,
                title=f"Workout volume {fmt_weight(target, unit)}",
                unit=unit,
                target_value=target,
                target_kg=unit_to_kg(target, unit),
                target_reps=1,
                current_value=best_volume,
                progress=_progress(best_volume, target),
                achieved=False,
            )
        )

    lifetime = display_volume(analysis.lifetime_volume_kg, unit)
    for value, (sid, when) in sorted(analysis.lifetime_hits.items()):
        out.append(
            GoalStatus(
                key=f"auto:lifetime:{fmt_number(value)}",
                source="AUTO",
                kind=GoalKind.LIFETIME_VOLUME.value,
                category=CATEGORY_LIFETIME_VOLUME,
                title=f"Lifetime volume {fmt_weight(value, unit)}",
                unit=unit,
                target_value=value,
                target_kg=unit_to_kg(value, unit),
                target_reps=1,
                current_value=lifetime,
                progress=1.0,
                achieved=True,
                achieved_at=when,
                achieved_session_id=sid,
            )
        )
    if analysis.total_sessions > 0:
        target = next_milestone(lambda: lifetime_volume_milestones(unit), lifetime)
        out.append(
            GoalStatus(
                key=f"auto:lifetime:{fmt_number(target)}",
                source="AUTO",
                kind=GoalKind.LIFETIME_VOLUME.value,
                category=CATEGORY_LIFETIME_VOLUME,
                title=f"Lifetime volume {fmt_weight(target, unit)}",
                unit=unit,
                target_value=target,
                target_kg=unit_to_kg(target, unit),
                target_reps=1,
                current_value=lifetime,
                progress=_progress(lifetime, target),
                achieved=False,
            )
        )

    for goal in custom_goals:
        st = analysis.exercises.get(goal.exercise_id) if goal.exercise_id is not None else None
        info = exercises.get(goal.exercise_id) if goal.exercise_id is not None else None
        ex_name = st.info.name if st else (info.name if info else None)
        if goal.kind == GoalKind.LIFT_WEIGHT.value:
            best_kg = st.best_weight_for_reps(max(1, goal.target_reps)) if st else None
            current = display_weight(best_kg, goal.unit) if best_kg is not None else 0.0
        elif goal.kind == GoalKind.WORKOUT_VOLUME.value:
            current = (
                display_volume(analysis.best_workout.volume_kg, goal.unit)
                if analysis.best_workout
                else 0.0
            )
        else:
            current = display_volume(analysis.lifetime_volume_kg, goal.unit)
        hit = goal_hits.get(goal.goal_id)
        out.append(
            GoalStatus(
                key=f"custom:{goal.goal_id}",
                source="CUSTOM",
                kind=goal.kind,
                category=CATEGORY_CUSTOM,
                title=_custom_goal_title(goal, ex_name),
                unit=goal.unit,
                target_value=goal.target_value,
                target_kg=unit_to_kg(goal.target_value, goal.unit),
                target_reps=max(1, goal.target_reps),
                current_value=current,
                progress=1.0 if hit else _progress(current, goal.target_value),
                achieved=hit is not None,
                achieved_at=hit[1] if hit else None,
                achieved_session_id=hit[0] if hit else None,
                exercise_id=goal.exercise_id,
                exercise_name=ex_name,
                custom_goal_id=goal.goal_id,
                note=goal.note,
                created_at=goal.created_at,
            )
        )

    # A custom goal that duplicates an open auto goal replaces it (keeps the user's note/date).
    custom_signatures = {
        (g.kind, g.exercise_id, g.unit, g.target_value)
        for g in out
        if g.source == "CUSTOM" and not g.achieved and g.target_reps == 1
    }
    return [
        g
        for g in out
        if not (
            g.source == "AUTO"
            and not g.achieved
            and (g.kind, g.exercise_id, g.unit, g.target_value) in custom_signatures
        )
    ]


# ---------------------------------------------------------------------------
# Database loaders
# ---------------------------------------------------------------------------


def load_logged_sessions(
    db,
    user_id: int,
    include_session_id: int | None = None,
) -> list[LoggedSession]:
    """Completed sessions (plus optionally one in-progress session) with their completed sets."""
    status_filter = WorkoutSession.status == WorkoutSessionStatus.COMPLETED
    if include_session_id is not None:
        status_filter = or_(status_filter, WorkoutSession.id == include_session_id)

    rows = db.execute(
        select(
            WorkoutSession.id,
            WorkoutSession.status,
            WorkoutSession.started_at,
            WorkoutSession.finished_at,
            WorkoutSession.name,
            PlanWorkout.name,
            SessionExerciseEntry.exercise_id,
            SessionExerciseEntry.planned_weight_kg,
            SessionSet.weight_kg,
            SessionSet.reps_completed,
        )
        .select_from(SessionSet)
        .join(SessionExerciseEntry, SessionExerciseEntry.id == SessionSet.entry_id)
        .join(WorkoutSession, WorkoutSession.id == SessionExerciseEntry.session_id)
        .outerjoin(PlanWorkout, PlanWorkout.id == WorkoutSession.plan_workout_id)
        .where(
            and_(
                WorkoutSession.user_id == user_id,
                SessionSet.completed.is_(True),
                WorkoutSession.status != WorkoutSessionStatus.CANCELLED,
                status_filter,
            )
        )
        .order_by(WorkoutSession.id.asc(), SessionExerciseEntry.id.asc(), SessionSet.set_index.asc())
    ).all()

    by_id: dict[int, LoggedSession] = {}
    for sid, status, started_at, finished_at, own_name, day_name, exercise_id, planned_kg, weight_kg, reps in rows:
        ws = by_id.get(sid)
        if ws is None:
            ws = LoggedSession(
                session_id=sid,
                when=finished_at or started_at,
                # Ad-hoc workouts carry their own name; plan workouts use the plan day name.
                name=own_name or day_name or "Workout",
                in_progress=status == WorkoutSessionStatus.IN_PROGRESS,
            )
            by_id[sid] = ws
        weight = weight_kg if weight_kg is not None else planned_kg
        ws.sets.append(
            LoggedSet(exercise_id=exercise_id, weight_kg=float(weight or 0.0), reps=int(reps or 0))
        )
    return list(by_id.values())


def load_exercise_infos(
    db,
    user_id: int,
    exercise_ids: Iterable[int] | None = None,
) -> dict[int, ExerciseInfo]:
    query = select(Exercise, ExerciseCatalogItem.equipment_type).outerjoin(
        ExerciseCatalogItem, ExerciseCatalogItem.id == Exercise.catalog_item_id
    )
    if exercise_ids is not None:
        ids = list(set(exercise_ids))
        if not ids:
            return {}
        query = query.where(Exercise.id.in_(ids))

    settings = {
        row.exercise_id: row
        for row in db.scalars(
            select(UserExerciseSetting).where(UserExerciseSetting.user_id == user_id)
        ).all()
    }

    out: dict[int, ExerciseInfo] = {}
    for exercise, catalog_equipment in db.execute(query).all():
        auto = guess_equipment(exercise.name, catalog_equipment)
        setting = settings.get(exercise.id)
        override = setting.equipment_type if setting else None
        equipment = override or auto
        per_hand_auto = default_weight_per_hand(exercise.name, equipment)
        per_hand_override = setting.weight_per_hand if setting else None
        # The per-hand choice only means something for paired implements.
        per_hand = (
            (per_hand_auto if per_hand_override is None else per_hand_override)
            if supports_weight_per_hand(equipment)
            else False
        )
        out[exercise.id] = ExerciseInfo(
            exercise_id=exercise.id,
            name=exercise.name,
            equipment=equipment.value,
            equipment_auto=auto.value,
            equipment_override=override.value if override else None,
            weight_per_hand=per_hand,
            weight_per_hand_auto=per_hand_auto,
            weight_per_hand_override=per_hand_override,
        )
    return out


def _exercise_setting(db, user_id: int, exercise_id: int, create: bool) -> UserExerciseSetting | None:
    row = db.scalar(
        select(UserExerciseSetting).where(
            and_(
                UserExerciseSetting.user_id == user_id,
                UserExerciseSetting.exercise_id == exercise_id,
            )
        )
    )
    if row is None and create:
        row = UserExerciseSetting(user_id=user_id, exercise_id=exercise_id)
        db.add(row)
    return row


def set_exercise_equipment(
    db,
    user_id: int,
    exercise_id: int,
    equipment: EquipmentType | None,
) -> None:
    """Store the user's equipment choice for an exercise (None = auto-detect). Caller commits."""
    row = _exercise_setting(db, user_id, exercise_id, create=equipment is not None)
    if row is not None:
        row.equipment_type = equipment


def set_exercise_weight_per_hand(
    db,
    user_id: int,
    exercise_id: int,
    per_hand: bool | None,
) -> None:
    """Store whether weight is logged per hand (None = equipment default). Caller commits."""
    row = _exercise_setting(db, user_id, exercise_id, create=per_hand is not None)
    if row is not None:
        row.weight_per_hand = per_hand


def load_custom_goals(db, user_id: int) -> list[CustomGoal]:
    rows = db.scalars(
        select(Goal).where(Goal.user_id == user_id).order_by(Goal.created_at.asc(), Goal.id.asc())
    ).all()
    return [
        CustomGoal(
            goal_id=row.id,
            kind=row.kind.value,
            exercise_id=row.exercise_id,
            target_value=row.target_value,
            unit=normalize_unit(row.unit),
            target_reps=row.target_reps or 1,
            note=row.note,
            created_at=row.created_at,
        )
        for row in rows
    ]


def build_analysis(
    db,
    user_id: int,
    unit: str = "lb",
    include_session_id: int | None = None,
) -> Analysis:
    sessions = load_logged_sessions(db, user_id, include_session_id=include_session_id)
    custom_goals = load_custom_goals(db, user_id)
    exercise_ids = {s.exercise_id for ws in sessions for s in ws.sets}
    exercise_ids.update(g.exercise_id for g in custom_goals if g.exercise_id is not None)
    infos = load_exercise_infos(db, user_id, exercise_ids)
    return analyze(sessions, infos, custom_goals, unit=unit)
