"""The exercise catalog: Strava's strength-training exercise types.

Every exercise is linked to one catalog item, which is the Strava `exercise_type` its sets are
uploaded as (https://developers.strava.com/docs/uploads/, "JSON - Strength Training").

- Picking a catalog exercise uses its name, e.g. "Barbell Back Squat".
- Any other name is a custom exercise and is linked to TOTAL_BODY_GENERIC.
- Exercises from before the catalog existed keep their own names and are linked once to the
  closest type by `strava_exercises.strava_exercise_type` (e.g. "Squat" -> Barbell Back Squat).
  Their catalog name is then shown as a label next to the custom name.

The list lives in `data/strava_exercise_types.json` and is synced into the catalog tables at
startup, so there is nothing to run by hand.
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re

from sqlalchemy import select

from .models import (
    EquipmentType,
    Exercise,
    ExerciseAliasKind,
    ExerciseCatalogAlias,
    ExerciseCatalogItem,
    ExerciseCatalogSource,
    UserExerciseSetting,
)
from .records import guess_equipment
from .strava_exercises import FALLBACK_EXERCISE_TYPE, strava_exercise_type

DATA_FILE = Path(__file__).parent / "data" / "strava_exercise_types.json"
CUSTOM_EXERCISE_TYPE = FALLBACK_EXERCISE_TYPE  # TOTAL_BODY_GENERIC

# Extra search terms for common shorthand (shown to clients so search can match them).
_ALIASES: dict[str, list[str]] = {
    "BARBELL_BACK_SQUAT": ["Squat", "Back Squat"],
    "BARBELL_FRONT_SQUAT": ["Front Squat"],
    "BARBELL_BENCH_PRESS": ["Bench Press", "Bench", "Flat Bench"],
    "OVERHEAD_BARBELL_PRESS": ["Overhead Press", "OHP", "Military Press", "Strict Press"],
    "BARBELL_DEADLIFT": ["Deadlift", "Conventional Deadlift"],
    "BARBELL_ROMANIAN_DEADLIFT": ["RDL", "Romanian Deadlift"],
    "BENT_OVER_BARBELL_ROW": ["Barbell Row", "Pendlay Row", "Bent Over Row"],
    "LAT_PULLDOWN": ["Pulldown"],
    "PULL_UP_GENERIC": ["Pull-Up", "Pullup", "Chin-Up"],
    "PUSH_UP_GENERIC": ["Push-Up", "Pushup", "Press-Up"],
    "CABLE_TRICEPS_PUSHDOWN": ["Tricep Pushdown", "Triceps Pressdown", "Rope Pushdown"],
    "STANDING_DUMBBELL_BICEPS_CURL": ["Dumbbell Curl"],
    "BARBELL_BICEPS_CURL": ["Barbell Curl"],
    "DUMBBELL_ROW": ["One Arm Dumbbell Row", "DB Row"],
    "BODY_WEIGHT_DIP": ["Dip", "Dips"],
    "MACHINE_LEG_PRESS": ["Leg Press"],
    "FARMERS_WALK": ["Farmers Carry"],
    "TOTAL_BODY_GENERIC": ["Custom", "Other"],
}

_EQUIPMENT_WORDS: list[tuple[EquipmentType, re.Pattern[str]]] = [
    (EquipmentType.MACHINE, re.compile(r"\b(machine|smith)\b")),
    (EquipmentType.CABLE, re.compile(r"\bcable\b")),
    (EquipmentType.BARBELL, re.compile(r"\b(barbell|ez bar|trap bar)\b")),
    (EquipmentType.DUMBBELL, re.compile(r"\bdumbbells?\b")),
    (EquipmentType.KETTLEBELL, re.compile(r"\bkettlebells?\b")),
    (EquipmentType.BAND, re.compile(r"\b(band|banded)\b")),
]


def normalize_name(name: str) -> str:
    """Case/punctuation-insensitive key: "Pull-Up (Generic)" -> "pull up generic"."""
    key = re.sub(r"['’`]", "", name.strip().lower())
    key = re.sub(r"[^a-z0-9]+", " ", key)
    return key.strip()


def catalog_equipment(name: str) -> EquipmentType:
    """Equipment only when the catalog name says so; otherwise OTHER (name-based guessing in
    `records.guess_equipment` then applies, as it does for custom exercises)."""
    key = normalize_name(name)
    for equipment, pattern in _EQUIPMENT_WORDS:
        if pattern.search(key):
            return equipment
    return EquipmentType.OTHER


@lru_cache(maxsize=1)
def strava_catalog_rows() -> tuple[dict, ...]:
    """[{type, name, category}] in Strava's documented order."""
    rows = json.loads(DATA_FILE.read_text())
    return tuple(rows)


def sync_strava_catalog(session) -> None:
    """Make the catalog tables match the bundled Strava list (idempotent; run at startup).

    Items from any other source (the old wger sync) are deactivated and their exercises
    unlinked, so `port_unlinked_exercises` links them to Strava types instead.
    """
    rows = strava_catalog_rows()
    existing = {
        item.source_exercise_id: item
        for item in session.scalars(
            select(ExerciseCatalogItem).where(ExerciseCatalogItem.source == ExerciseCatalogSource.STRAVA)
        ).all()
    }
    wanted_types = {row["type"] for row in rows}

    for row in rows:
        item = existing.get(row["type"])
        values = {
            "canonical_name": row["name"],
            "name_normalized": normalize_name(row["name"]),
            "equipment_type": catalog_equipment(row["name"]),
            "movement_category": row["category"],
            "is_active": True,
        }
        if item is None:
            item = ExerciseCatalogItem(
                source=ExerciseCatalogSource.STRAVA, source_exercise_id=row["type"], **values
            )
            session.add(item)
            existing[row["type"]] = item
        else:
            for key, value in values.items():
                if getattr(item, key) != value:
                    setattr(item, key, value)
    for type_, item in existing.items():
        if type_ not in wanted_types and item.is_active:
            item.is_active = False
    session.flush()

    # Aliases are entirely ours: replace them wholesale when they differ.
    wanted_aliases = {
        (existing[type_].id, alias)
        for type_, aliases in _ALIASES.items()
        if type_ in existing
        for alias in aliases
    }
    current_aliases = session.scalars(select(ExerciseCatalogAlias)).all()
    if {(a.catalog_item_id, a.alias) for a in current_aliases if a.is_active} != wanted_aliases or any(
        not a.is_active for a in current_aliases
    ):
        for alias in current_aliases:
            session.delete(alias)
        session.flush()
        for item_id, alias in sorted(wanted_aliases):
            session.add(
                ExerciseCatalogAlias(
                    catalog_item_id=item_id,
                    alias=alias,
                    alias_normalized=normalize_name(alias),
                    alias_kind=ExerciseAliasKind.SHORT_NAME,
                )
            )

    # Unlink exercises pointing at anything that isn't an active Strava item.
    active_ids = {item.id for item in existing.values() if item.is_active}
    for exercise in session.scalars(select(Exercise).where(Exercise.catalog_item_id.is_not(None))).all():
        if exercise.catalog_item_id not in active_ids:
            exercise.catalog_item_id = None
    session.flush()


def catalog_item_for_type(session, exercise_type: str) -> ExerciseCatalogItem | None:
    return session.scalar(
        select(ExerciseCatalogItem).where(
            ExerciseCatalogItem.source == ExerciseCatalogSource.STRAVA,
            ExerciseCatalogItem.source_exercise_id == exercise_type,
            ExerciseCatalogItem.is_active.is_(True),
        )
    )


def catalog_item_for_new_exercise(session, name: str) -> ExerciseCatalogItem | None:
    """The catalog item a newly created exercise links to: the item with exactly this name
    (ignoring case/punctuation), otherwise the generic type used for custom exercises."""
    key = normalize_name(name)
    if key:
        item = session.scalar(
            select(ExerciseCatalogItem).where(
                ExerciseCatalogItem.source == ExerciseCatalogSource.STRAVA,
                ExerciseCatalogItem.name_normalized == key,
                ExerciseCatalogItem.is_active.is_(True),
            )
        )
        if item:
            return item
    return catalog_item_for_type(session, CUSTOM_EXERCISE_TYPE)


def port_unlinked_exercises(session) -> list[tuple[str, str]]:
    """Link exercises that predate the catalog to their closest Strava type (idempotent).

    New exercises are linked when created, so after the first run this only picks up
    exercises whose catalog item disappeared. Returns [(exercise name, Strava type)].
    """
    unlinked = session.scalars(select(Exercise).where(Exercise.catalog_item_id.is_(None))).all()
    if not unlinked:
        return []
    overrides = {
        row.exercise_id: row.equipment_type
        for row in session.scalars(
            select(UserExerciseSetting).where(UserExerciseSetting.equipment_type.is_not(None))
        ).all()
    }
    ported: list[tuple[str, str]] = []
    for exercise in unlinked:
        equipment = overrides.get(exercise.id) or guess_equipment(exercise.name)
        item = catalog_item_for_new_exercise(session, exercise.name)
        if item is None or item.source_exercise_id == CUSTOM_EXERCISE_TYPE:
            item = catalog_item_for_type(session, strava_exercise_type(exercise.name, equipment.value)) or item
        if item is None:
            continue
        exercise.catalog_item_id = item.id
        ported.append((exercise.name, item.source_exercise_id))
    session.flush()
    return ported


def exercise_strava_label(exercise_name: str, catalog_name: str | None) -> str | None:
    """The Strava name to show beside an exercise, or None when it *is* the exercise's name."""
    if not catalog_name or normalize_name(catalog_name) == normalize_name(exercise_name):
        return None
    return catalog_name
