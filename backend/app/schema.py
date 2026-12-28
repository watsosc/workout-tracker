from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import enum
import json
import re
import secrets
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import strawberry
from graphql import ExecutionResult, GraphQLError
from graphql.language import FieldNode, OperationDefinitionNode
from sqlalchemy import and_, delete, func, or_, select, update
from strawberry.extensions import SchemaExtension
from strawberry.types import Info

from . import auth

from .config import (
    DEFAULT_USER_NAME,
    STRAVA_DEV_FAKE_CONNECT,
    STRAVA_REDIRECT_URI,
    STRAVA_SCOPES,
)
from .db import db_session
from .models import (
    Exercise,
    ExerciseBaseline,
    ExerciseCatalogAlias,
    ExerciseCatalogItem,
    ExerciseCatalogSource,
    ExerciseTier,
    Goal,
    GoalKind,
    HeartRateSample,
    EquipmentType,
    OAuthConnection,
    OAuthProvider,
    OAuthState,
    Plan,
    PlanRun,
    PlanRunBaseline,
    PlanRunStatus,
    PlanWorkout,
    PlanWorkoutExercise,
    ProgressionProtocol,
    ProgressionType,
    ResetEvent,
    RunExerciseState,
    SessionExerciseEntry,
    SessionSet,
    User,
    UserPreference,
    WorkoutExport,
    WorkoutExportStatus,
    WorkoutSession,
    WorkoutSessionStatus,
)
from .progression import (
    DEFAULT_WEIGHT_INCREMENT_KG,
    evaluate_progression,
    exercise_prescription,
    initial_weight_for_template,
)
from . import records as rec
from .strava import (
    StravaError,
    build_authorize_url,
    create_activity,
    deauthorize,
    exchange_code_for_token,
    get_upload,
    is_strava_configured,
    refresh_access_token,
    upload_activity,
)
from .exercise_catalog import (
    CUSTOM_EXERCISE_TYPE,
    catalog_item_for_new_exercise,
    exercise_strava_label,
)

DEFAULT_USER_ID = 1


@strawberry.enum
class GQLProgressionType(enum.Enum):
    NONE = "NONE"
    LINEAR_KG = "LINEAR_KG"
    PERCENT_1RM = "PERCENT_1RM"


@strawberry.enum
class GQLProgressionProtocol(enum.Enum):
    BASIC = "BASIC"
    GZCLP_T1 = "GZCLP_T1"
    GZCLP_T2 = "GZCLP_T2"
    GZCLP_T3 = "GZCLP_T3"


@strawberry.enum
class GQLExerciseTier(enum.Enum):
    T1 = "T1"
    T2 = "T2"
    T3 = "T3"


@strawberry.enum
class GQLWorkoutSessionStatus(enum.Enum):
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


@strawberry.enum
class GQLExerciseCatalogSource(enum.Enum):
    STRAVA = "STRAVA"
    MANUAL = "MANUAL"


@strawberry.enum
class GQLEquipmentType(enum.Enum):
    BARBELL = "BARBELL"
    DUMBBELL = "DUMBBELL"
    MACHINE = "MACHINE"
    CABLE = "CABLE"
    BODYWEIGHT = "BODYWEIGHT"
    KETTLEBELL = "KETTLEBELL"
    BAND = "BAND"
    OTHER = "OTHER"


@strawberry.enum
class GQLPersonalRecordKind(enum.Enum):
    WEIGHT = "WEIGHT"
    ESTIMATED_1RM = "ESTIMATED_1RM"


@strawberry.enum
class GQLWorkoutExportStatus(enum.Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"


@strawberry.type
class ExerciseType:
    id: int
    name: str
    # The Strava exercise this is uploaded as (always set once the catalog has loaded).
    strava_exercise_type: str | None = None
    strava_name: str | None = None
    # `strava_name` when it differs from `name` (a custom name), for showing beside it.
    strava_label: str | None = None


@strawberry.type
class ExerciseCatalogItemType:
    id: int
    source: GQLExerciseCatalogSource
    source_exercise_id: str
    canonical_name: str
    equipment_type: GQLEquipmentType
    movement_category: str | None
    primary_muscle: str | None
    aliases: list[str] = strawberry.field(default_factory=list)


@strawberry.type
class ExerciseCatalogMatchType:
    catalog_item_id: int
    canonical_name: str
    equipment_type: GQLEquipmentType
    matched_alias: str
    source: GQLExerciseCatalogSource


@strawberry.type
class BaselineType:
    exercise_id: int
    exercise_name: str
    baseline_1rm_kg: float


@strawberry.type
class CurrentStatusType:
    plan_run_id: int
    plan_name: str
    week: int
    workout_index: int
    last_workout_at: datetime | None
    days_since_last_workout: int | None
    needs_new_1rm_exercises: list[str]


@strawberry.type
class DashboardType:
    status: CurrentStatusType | None
    baselines: list[BaselineType]
    reset_baselines: list[BaselineType]


@strawberry.type
class SessionSetType:
    id: int
    set_index: int
    target_reps: int | None
    is_amrap: bool
    reps_completed: int | None
    weight_kg: float | None
    duration_seconds: int | None
    completed: bool
    completed_at: datetime | None
    skipped: bool = False


@strawberry.type
class SessionExerciseEntryType:
    id: int
    plan_workout_exercise_id: int | None
    exercise_id: int
    exercise_name: str
    planned_sets: int
    planned_reps: int
    planned_weight_kg: float
    progression_protocol: GQLProgressionProtocol
    tier: GQLExerciseTier | None
    equipment_type: GQLEquipmentType | None
    expected_rest_seconds: int
    weight_per_hand: bool
    sets: list[SessionSetType]


@strawberry.type
class PersonalRecordType:
    exercise_id: int
    exercise_name: str
    kind: GQLPersonalRecordKind
    value_kg: float
    reps: int
    previous_kg: float


@strawberry.type
class PrescribedSetType:
    set_index: int
    target_reps: int | None
    is_amrap: bool
    weight_kg: float


@strawberry.type
class PrescribedEntryType:
    plan_workout_exercise_id: int
    exercise_id: int
    exercise_name: str
    planned_sets: int
    planned_reps: int
    planned_weight_kg: float
    progression_protocol: GQLProgressionProtocol
    tier: GQLExerciseTier | None
    equipment_type: GQLEquipmentType | None
    expected_rest_seconds: int
    sets: list[PrescribedSetType]


@strawberry.type
class WorkoutPrescriptionType:
    """What the next workout would look like if started now, without creating a session.

    Offline-capable clients cache this so a workout can be started and logged with no signal.
    """

    plan_id: int
    plan_name: str
    plan_workout_id: int
    workout_name: str
    sequence_index: int
    week: int
    blocked_reason: str | None
    entries: list[PrescribedEntryType]


@strawberry.type
class WorkoutSessionType:
    id: int
    status: GQLWorkoutSessionStatus
    started_at: datetime
    finished_at: datetime | None
    heart_rate_sample_count: int
    avg_heart_rate_bpm: int | None
    max_heart_rate_bpm: int | None
    strava_export_status: GQLWorkoutExportStatus | None
    strava_activity_id: str | None
    strava_activity_url: str | None
    strava_last_error: str | None
    plan_workout_id: int | None
    plan_workout_name: str
    entries: list[SessionExerciseEntryType]
    personal_records: list[PersonalRecordType]


@strawberry.type
class HeartRateSampleType:
    id: int
    session_id: int
    recorded_at: datetime
    bpm: int
    source: str | None


@strawberry.type
class WorkoutHistoryExerciseType:
    exercise_id: int
    exercise_name: str
    completed_sets: int
    total_reps: int
    top_weight_kg: float
    weight_per_hand: bool
    volume_kg: float


@strawberry.enum
class GQLGoalKind(enum.Enum):
    LIFT_WEIGHT = "LIFT_WEIGHT"
    WORKOUT_VOLUME = "WORKOUT_VOLUME"
    LIFETIME_VOLUME = "LIFETIME_VOLUME"


@strawberry.type
class AchievementType:
    key: str
    kind: str
    session_id: int
    achieved_at: datetime
    title: str
    detail: str
    exercise_id: int | None
    exercise_name: str | None
    value_kg: float | None
    previous_value_kg: float | None
    reps: int | None
    goal_key: str | None


@strawberry.type
class GoalType:
    key: str
    source: str
    kind: GQLGoalKind
    category: str
    title: str
    unit: str
    target_value: float
    target_kg: float
    target_reps: int
    current_value: float
    progress: float
    achieved: bool
    achieved_at: datetime | None
    achieved_session_id: int | None
    exercise_id: int | None
    exercise_name: str | None
    custom_goal_id: int | None
    note: str | None
    created_at: datetime | None


@strawberry.type
class LiftRecordType:
    value_kg: float
    weight_kg: float
    reps: int
    session_id: int
    achieved_at: datetime


@strawberry.type
class RepMaxType:
    reps: int
    weight_kg: float


@strawberry.type
class ExerciseRecordType:
    exercise_id: int
    exercise_name: str
    equipment: GQLEquipmentType
    equipment_auto: GQLEquipmentType
    equipment_override: GQLEquipmentType | None
    is_barbell: bool
    weight_per_hand: bool
    weight_per_hand_auto: bool
    weight_per_hand_override: bool | None
    heaviest: LiftRecordType | None
    best_estimated_1rm: LiftRecordType | None
    best_workout_volume: LiftRecordType | None
    rep_maxes: list[RepMaxType]
    total_sets: int
    total_reps: int
    total_volume_kg: float
    workout_count: int
    first_at: datetime | None
    last_at: datetime | None


@strawberry.type
class ProgressStatsType:
    total_workouts: int
    total_sets: int
    total_reps: int
    lifetime_volume_kg: float
    best_workout_volume_kg: float | None
    best_workout_session_id: int | None
    best_workout_at: datetime | None
    best_workout_name: str | None
    achievements_last_30_days: int


@strawberry.type
class ProgressOverviewType:
    unit: str
    stats: ProgressStatsType
    exercise_records: list[ExerciseRecordType]
    goals: list[GoalType]
    recent_achievements: list[AchievementType]


@strawberry.type
class SessionRecapType:
    session_id: int
    status: GQLWorkoutSessionStatus
    finished_at: datetime | None
    workout_name: str
    total_volume_kg: float
    completed_sets: int
    total_reps: int
    achievements: list[AchievementType]
    next_goals: list[GoalType]


@strawberry.input
class CreateGoalInput:
    kind: GQLGoalKind
    target_value: float
    unit: str = "lb"
    exercise_id: int | None = None
    target_reps: int = 1
    note: str | None = None


@strawberry.type
class GoalMutationResult:
    ok: bool
    message: str
    goal: GoalType | None


@strawberry.type
class WorkoutHistoryItemType:
    session_id: int
    plan_run_id: int | None
    finished_at: datetime | None
    plan_workout_name: str
    workout_sequence_index: int | None
    total_sets: int
    completed_sets: int
    total_volume_kg: float
    total_duration_seconds: int | None
    total_set_duration_seconds: int
    heart_rate_sample_count: int
    avg_heart_rate_bpm: int | None
    max_heart_rate_bpm: int | None
    strava_export_status: GQLWorkoutExportStatus | None
    strava_activity_id: str | None
    strava_activity_url: str | None
    exercises: list[WorkoutHistoryExerciseType]
    personal_records: list[PersonalRecordType]
    achievements: list[AchievementType]


@strawberry.type
class ExerciseProgressPointType:
    date: datetime
    top_weight_kg: float
    estimated_1rm_kg: float


@strawberry.type
class PlanExerciseType:
    id: int
    exercise_id: int
    exercise_name: str
    sets: int
    reps: int
    target_weight_kg: float
    progression_type: GQLProgressionType
    progression_protocol: GQLProgressionProtocol
    tier: GQLExerciseTier | None
    progression_value: float
    training_max_ratio: float
    amrap_last_set: bool
    equipment: GQLEquipmentType
    equipment_auto: GQLEquipmentType
    equipment_override: GQLEquipmentType | None
    weight_per_hand: bool
    weight_per_hand_auto: bool
    weight_per_hand_override: bool | None


@strawberry.type
class PlanWorkoutType:
    id: int
    name: str
    sequence_index: int
    exercises: list[PlanExerciseType]


@strawberry.type
class ActivePlanType:
    id: int
    name: str
    total_weeks: int | None
    days_per_week: int
    current_week: int
    current_workout_index: int
    workouts: list[PlanWorkoutType]


@strawberry.type
class PlanSummaryType:
    id: int
    name: str
    is_active: bool
    is_completed: bool
    total_weeks: int | None
    days_per_week: int
    exercise_count: int
    current_week: int | None
    current_workout_index: int | None
    completed_workout_count: int
    last_workout_at: datetime | None
    created_at: datetime


@strawberry.input
class SeedExerciseInput:
    name: str
    baseline_1rm_kg: float


@strawberry.input
class SeedPlanWorkoutExerciseInput:
    exercise_name: str
    sets: int = 3
    reps: int = 5
    target_weight_kg: float = 0.0
    progression_type: GQLProgressionType = GQLProgressionType.NONE
    progression_protocol: GQLProgressionProtocol = GQLProgressionProtocol.BASIC
    tier: GQLExerciseTier | None = None
    progression_value: float = 0.0
    training_max_ratio: float | None = None
    amrap_last_set: bool | None = None
    weight_increment_kg: float | None = None
    # None = auto-detect from the exercise name (and leave any earlier choice alone).
    equipment: GQLEquipmentType | None = None


@strawberry.input
class SeedPlanWorkoutInput:
    name: str
    sequence_index: int
    exercises: list[SeedPlanWorkoutExerciseInput]


@strawberry.input
class BaselineInput:
    exercise_id: int
    baseline_1rm_kg: float


@strawberry.input
class HeartRateSampleInput:
    recorded_at: datetime
    bpm: int
    source: str | None = None


@strawberry.input
class AddExerciseToActivePlanInput:
    workout_sequence_index: int
    exercise_name: str
    baseline_1rm_kg: float | None = None
    sets: int = 3
    reps: int = 10
    target_weight_kg: float = 0.0
    progression_type: GQLProgressionType = GQLProgressionType.LINEAR_KG
    progression_protocol: GQLProgressionProtocol = GQLProgressionProtocol.BASIC
    tier: GQLExerciseTier | None = None
    progression_value: float = 2.5
    training_max_ratio: float | None = None
    amrap_last_set: bool | None = None
    weight_increment_kg: float | None = None
    equipment: GQLEquipmentType | None = None


@strawberry.input
class LoggedSetInput:
    set_index: int
    target_reps: int | None = None
    is_amrap: bool = False
    reps_completed: int | None = None
    weight_kg: float | None = None
    duration_seconds: int | None = None
    completed: bool = False
    completed_at: datetime | None = None
    skipped: bool = False


@strawberry.input
class LoggedEntryInput:
    # Null for exercises added during the workout.
    plan_workout_exercise_id: int | None = None
    # Required when there's no plan exercise; if it differs from the plan exercise, it was swapped.
    exercise_name: str | None = None
    planned_sets: int
    planned_reps: int
    planned_weight_kg: float
    sets: list[LoggedSetInput]


@strawberry.input
class LogWorkoutInput:
    """A complete workout recorded on a client (possibly offline) and uploaded afterwards."""

    client_id: str
    # Null for ad-hoc workouts.
    plan_workout_id: int | None = None
    name: str | None = None
    started_at: datetime
    finished_at: datetime
    entries: list[LoggedEntryInput]
    heart_rate_samples: list[HeartRateSampleInput] = strawberry.field(default_factory=list)
    # Set when the client resumed a workout that was started on the server (e.g. from web).
    session_id: int | None = None
    # The client's IANA time zone (e.g. "America/New_York") and UTC offset in seconds when the
    # workout was completed. Optional for older clients.
    time_zone: str | None = None
    utc_offset_seconds: int | None = None


@strawberry.input
class SetEditInput:
    session_set_id: int
    reps_completed: int | None = None
    weight_kg: float | None = None
    completed: bool = True


@strawberry.type
class WorkoutEditResult:
    ok: bool
    message: str
    progression_recalculated: bool
    session: WorkoutSessionType | None = None


@strawberry.type
class AuthStatusType:
    auth_required: bool
    signed_in: bool
    username: str | None


@strawberry.type
class LoginResult:
    ok: bool
    message: str
    # Returned for native clients (sent back as a Bearer token). Browsers use the cookie instead.
    token: str | None = None
    username: str | None = None


@strawberry.type
class MutationResult:
    ok: bool
    message: str


@strawberry.type
class HeartRateIngestResult:
    ok: bool
    message: str
    inserted_count: int


@strawberry.type
class SeedResult:
    ok: bool
    plan_id: int
    plan_run_id: int


@strawberry.type
class ResetResult:
    ok: bool
    message: str
    updated_exercise_count: int


@strawberry.type
class StravaConnectionType:
    configured: bool
    connected: bool
    athlete_id: str | None
    athlete_username: str | None
    scope: str | None
    expires_at: datetime | None
    auto_send_on_finish: bool


@strawberry.type
class StravaAuthStartType:
    ok: bool
    auth_url: str
    message: str


@strawberry.type
class StravaSendResult:
    ok: bool
    message: str
    activity_id: str | None
    activity_url: str | None


@dataclass
class ActivePlanContext:
    plan: Plan
    run: PlanRun


def _now_utc() -> datetime:
    return datetime.utcnow()


def _map_status(status: WorkoutSessionStatus) -> GQLWorkoutSessionStatus:
    return GQLWorkoutSessionStatus(status.value)


def _protocol_default_ratio(protocol: ProgressionProtocol) -> float:
    if protocol == ProgressionProtocol.GZCLP_T1:
        return 0.85
    if protocol == ProgressionProtocol.GZCLP_T2:
        return 0.65
    return 1.0


def _protocol_default_amrap(protocol: ProgressionProtocol) -> bool:
    return protocol in (ProgressionProtocol.GZCLP_T1, ProgressionProtocol.GZCLP_T3)


def _protocol_default_tier(protocol: ProgressionProtocol) -> ExerciseTier | None:
    if protocol == ProgressionProtocol.GZCLP_T1:
        return ExerciseTier.T1
    if protocol == ProgressionProtocol.GZCLP_T2:
        return ExerciseTier.T2
    if protocol == ProgressionProtocol.GZCLP_T3:
        return ExerciseTier.T3
    return None


def _expected_rest_seconds(tier: ExerciseTier | None) -> int:
    return 180 if tier == ExerciseTier.T1 else 90


def _map_export_status(status: WorkoutExportStatus) -> GQLWorkoutExportStatus:
    return GQLWorkoutExportStatus(status.value)


def _format_elapsed(seconds: int) -> str:
    mins = max(0, seconds) // 60
    secs = max(0, seconds) % 60
    return f"{mins}:{secs:02d}"


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_utc_naive(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _session_heart_rate_stats(session, workout_session_id: int) -> tuple[int, int | None, int | None]:
    sample_count = int(
        session.scalar(
            select(func.count(HeartRateSample.id)).where(HeartRateSample.session_id == workout_session_id)
        )
        or 0
    )
    if sample_count == 0:
        return 0, None, None

    avg_bpm, max_bpm = session.execute(
        select(
            func.avg(HeartRateSample.bpm),
            func.max(HeartRateSample.bpm),
        ).where(HeartRateSample.session_id == workout_session_id)
    ).one()

    avg_value = int(round(float(avg_bpm))) if avg_bpm is not None else None
    max_value = int(max_bpm) if max_bpm is not None else None
    return sample_count, avg_value, max_value


def _strava_activity_url(activity_id: str) -> str:
    return f"https://www.strava.com/activities/{activity_id}"


def _is_strava_available() -> bool:
    return is_strava_configured() or STRAVA_DEV_FAKE_CONNECT


def _append_query_params(url: str, params: dict[str, str]) -> str:
    parts = urlsplit(url)
    existing = dict(parse_qsl(parts.query, keep_blank_values=True))
    existing.update(params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(existing), parts.fragment))


def _build_fake_strava_token_payload(code: str) -> dict:
    now = int(time.time())
    code_key = code.replace(" ", "-")[:24] or "dev"
    return {
        "access_token": f"dev-access-{code_key}",
        "refresh_token": f"dev-refresh-{code_key}",
        "token_type": "Bearer",
        "expires_at": now + 86400,
        "expires_in": 86400,
        "scope": STRAVA_SCOPES,
        "athlete": {
            "id": 99999999,
            "username": "dev-athlete",
        },
    }


def _get_or_create_user_preference(session, user_id: int) -> UserPreference:
    pref = session.scalar(select(UserPreference).where(UserPreference.user_id == user_id))
    if pref:
        return pref

    pref = UserPreference(user_id=user_id, strava_auto_send_on_finish=False)
    session.add(pref)
    session.flush()
    return pref


def _get_oauth_connection(
    session,
    user_id: int,
    provider: OAuthProvider = OAuthProvider.STRAVA,
) -> OAuthConnection | None:
    return session.scalar(
        select(OAuthConnection).where(
            and_(
                OAuthConnection.user_id == user_id,
                OAuthConnection.provider == provider,
            )
        )
    )


def _upsert_oauth_connection_from_token_payload(
    session,
    user_id: int,
    provider: OAuthProvider,
    payload: dict,
) -> OAuthConnection:
    access_token = str(payload.get("access_token") or "").strip()
    refresh_token_value = str(payload.get("refresh_token") or "").strip()
    if not access_token or not refresh_token_value:
        raise ValueError("Strava token response missing access_token or refresh_token")

    athlete = payload.get("athlete") or {}
    athlete_id = athlete.get("id")
    athlete_username = athlete.get("username")
    expires_at_raw = payload.get("expires_at")
    expires_at: datetime | None = None
    if expires_at_raw is not None:
        try:
            expires_at = datetime.utcfromtimestamp(int(expires_at_raw))
        except Exception:
            expires_at = None

    connection = _get_oauth_connection(session, user_id, provider)
    if not connection:
        connection = OAuthConnection(
            user_id=user_id,
            provider=provider,
            access_token=access_token,
            refresh_token=refresh_token_value,
        )
        session.add(connection)

    connection.access_token = access_token
    connection.refresh_token = refresh_token_value
    connection.provider_user_id = str(athlete_id) if athlete_id is not None else connection.provider_user_id
    connection.provider_username = str(athlete_username) if athlete_username else connection.provider_username
    connection.token_type = str(payload.get("token_type") or "") or None
    connection.scope = str(payload.get("scope") or "") or connection.scope
    connection.expires_at = expires_at
    return connection


def _create_oauth_state(session, user_id: int, provider: OAuthProvider) -> str:
    now = _now_utc()
    session.execute(
        delete(OAuthState).where(
            and_(
                OAuthState.user_id == user_id,
                OAuthState.provider == provider,
                or_(OAuthState.expires_at < now, OAuthState.consumed_at.is_not(None)),
            )
        )
    )

    state = secrets.token_urlsafe(32)
    session.add(
        OAuthState(
            user_id=user_id,
            provider=provider,
            state=state,
            expires_at=now + timedelta(minutes=15),
        )
    )
    return state


def _ensure_strava_access_token(session, user_id: int, connection: OAuthConnection) -> str:
    if connection.expires_at is None:
        return connection.access_token

    refresh_at = connection.expires_at - timedelta(seconds=90)
    if _now_utc() < refresh_at:
        return connection.access_token

    payload = refresh_access_token(connection.refresh_token)
    updated = _upsert_oauth_connection_from_token_payload(
        session,
        user_id=user_id,
        provider=OAuthProvider.STRAVA,
        payload=payload,
    )
    session.flush()
    return updated.access_token


def _sets_volume_kg(
    session,
    user_id: int,
    entries: list[SessionExerciseEntry],
    completed_sets: list[SessionSet],
) -> float:
    """Weight x reps, doubled for exercises whose weight is logged per hand."""
    exercise_by_entry = {e.id: e.exercise_id for e in entries}
    infos = rec.load_exercise_infos(session, user_id, set(exercise_by_entry.values()))
    total = 0.0
    for s in completed_sets:
        info = infos.get(exercise_by_entry.get(s.entry_id, -1))
        multiplier = info.load_multiplier if info else 1
        total += (s.weight_kg or 0.0) * float(s.reps_completed or 0) * multiplier
    return total


def _build_strava_activity_payload(
    session, workout_session: WorkoutSession, utc_offset_seconds: int = 0
) -> dict[str, object]:
    workout = _get_optional(session, PlanWorkout, workout_session.plan_workout_id)
    run = _get_optional(session, PlanRun, workout_session.plan_run_id)
    plan = session.get(Plan, run.plan_id) if run else None

    entry_rows = session.scalars(
        select(SessionExerciseEntry).where(SessionExerciseEntry.session_id == workout_session.id)
    ).all()
    set_rows = session.scalars(
        select(SessionSet)
        .join(SessionExerciseEntry, SessionExerciseEntry.id == SessionSet.entry_id)
        .where(SessionExerciseEntry.session_id == workout_session.id)
    ).all()

    completed_rows = [x for x in set_rows if x.completed]
    total_volume_kg = _sets_volume_kg(session, workout_session.user_id, entry_rows, completed_rows)
    total_set_duration_seconds = sum(int(x.duration_seconds or 0) for x in completed_rows)

    elapsed_seconds = 0
    if workout_session.finished_at is not None and workout_session.started_at is not None:
        elapsed_seconds = max(0, int((workout_session.finished_at - workout_session.started_at).total_seconds()))
    if elapsed_seconds <= 0:
        elapsed_seconds = max(1, total_set_duration_seconds)

    # Local wall-clock time with its offset, e.g. 2026-12-27T18:30:00-05:00.
    local_zone = timezone(timedelta(seconds=utc_offset_seconds))
    start_local = _ensure_utc(workout_session.started_at).astimezone(local_zone).isoformat(timespec="seconds")

    base_name = workout.name if workout else (workout_session.name or "Strength Workout")
    if plan and plan.name.strip():
        name = f"{plan.name} · {base_name}"
    else:
        name = base_name
    name = name[:140]

    summary_bits = [
        f"{len(completed_rows)}/{len(set_rows)} sets",
        f"{round(total_volume_kg, 1)} kg volume",
        f"{_format_elapsed(elapsed_seconds)} total",
    ]
    if total_set_duration_seconds > 0:
        summary_bits.append(f"{_format_elapsed(total_set_duration_seconds)} lifting")

    exercise_lines: list[str] = []
    for entry in entry_rows:
        exercise = session.get(Exercise, entry.exercise_id)
        exercise_name = exercise.name if exercise else f"Exercise {entry.exercise_id}"
        completed_for_entry = [x for x in completed_rows if x.entry_id == entry.id]
        if not completed_for_entry:
            continue
        exercise_lines.append(
            f"- {exercise_name}: {len(completed_for_entry)} sets, {sum(int(x.reps_completed or 0) for x in completed_for_entry)} reps"
        )

    description_parts = ["Logged with Workout App", " · ".join(summary_bits)]
    if exercise_lines:
        description_parts.append("\n".join(exercise_lines[:8]))

    description = "\n".join(description_parts)[:1800]

    return {
        "name": name,
        "sport_type": STRAVA_STRENGTH_SPORT_TYPE,
        "start_date_local": start_local,
        "elapsed_time": elapsed_seconds,
        "description": description,
        "trainer": 1,
        "commute": 0,
    }


def _iso_z(dt: datetime) -> str:
    return _ensure_utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


MAX_UTC_OFFSET_SECONDS = 14 * 3600


def _apply_client_time_zone(
    ws: WorkoutSession, time_zone: str | None, utc_offset_seconds: int | None
) -> None:
    """Record the client's time zone for a workout being completed.

    The name is stored even if this server's tz database doesn't know it (an offline upload
    shouldn't be rejected over that); the offset is then used instead when a local time is needed.
    """
    if utc_offset_seconds is not None:
        if abs(utc_offset_seconds) > MAX_UTC_OFFSET_SECONDS:
            raise ValueError("utc_offset_seconds must be within ±14 hours")
        ws.utc_offset_seconds = utc_offset_seconds
    name = (time_zone or "").strip()
    if name:
        if len(name) > 64:
            raise ValueError("time_zone must be at most 64 characters")
        ws.time_zone = name


def _zone_offset_seconds(time_zone: str | None, at: datetime) -> int | None:
    if not time_zone:
        return None
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    offset = _ensure_utc(at).astimezone(zone).utcoffset()
    return int(offset.total_seconds()) if offset is not None else None


def _session_utc_offset_seconds(session, ws: WorkoutSession) -> int:
    """UTC offset (seconds) in effect where and when the workout was started.

    Prefers the session's own zone (DST-correct for its start time), then the offset the client
    reported. Workouts logged before clients sent a zone borrow the user's most recent one.
    """
    candidates: list[tuple[str | None, int | None]] = [(ws.time_zone, ws.utc_offset_seconds)]
    latest = session.execute(
        select(WorkoutSession.time_zone, WorkoutSession.utc_offset_seconds)
        .where(
            WorkoutSession.user_id == ws.user_id,
            WorkoutSession.id != ws.id,
            or_(WorkoutSession.time_zone.is_not(None), WorkoutSession.utc_offset_seconds.is_not(None)),
        )
        .order_by(WorkoutSession.started_at.desc(), WorkoutSession.id.desc())
        .limit(1)
    ).first()
    if latest:
        candidates.append((latest[0], latest[1]))

    for zone_name, offset in candidates:
        resolved = _zone_offset_seconds(zone_name, ws.started_at)
        if resolved is None:
            resolved = offset
        if resolved is not None:
            return resolved
    return 0


STRAVA_STRENGTH_SPORT_TYPE = "WeightTraining"
STRAVA_CREATOR_NAME = "Workout App"


def _build_strava_strength_upload(
    session, workout_session: WorkoutSession, utc_offset_seconds: int
) -> dict | None:
    """Strava's JSON strength-training upload document, or None if there are no sets to send.

    Format: https://developers.strava.com/docs/uploads/ ("JSON - Strength Training").

    Sets are sent in the order they were completed. `duration`/`start_time` are deliberately
    omitted: the app's `duration_seconds` is the time since the previous set finished (rest
    included), not how long the set itself took.
    """
    entry_rows = session.scalars(
        select(SessionExerciseEntry)
        .where(SessionExerciseEntry.session_id == workout_session.id)
        .order_by(SessionExerciseEntry.id.asc())
    ).all()
    if not entry_rows:
        return None
    entry_order = {entry.id: position for position, entry in enumerate(entry_rows)}
    exercise_by_entry = {entry.id: entry.exercise_id for entry in entry_rows}

    set_rows = session.scalars(
        select(SessionSet).where(SessionSet.entry_id.in_(list(entry_order)))
    ).all()
    sendable = [s for s in set_rows if s.completed and (s.reps_completed or 0) > 0]
    if not sendable:
        return None

    # Each exercise is linked to the Strava type it's uploaded as; unlinked ones count as custom.
    strava_type_by_exercise = dict(
        session.execute(
            select(Exercise.id, ExerciseCatalogItem.source_exercise_id)
            .join(ExerciseCatalogItem, ExerciseCatalogItem.id == Exercise.catalog_item_id)
            .where(Exercise.id.in_(set(exercise_by_entry.values())))
        ).all()
    )

    def chronological(s: SessionSet) -> tuple:
        done = _to_utc_naive(s.completed_at) if s.completed_at else datetime.max
        return (done, entry_order[s.entry_id], s.set_index)

    sets: list[dict] = []
    for s in sorted(sendable, key=chronological):
        exercise_type = strava_type_by_exercise.get(exercise_by_entry[s.entry_id], CUSTOM_EXERCISE_TYPE)
        item: dict = {"exercise_type": exercise_type, "repetitions": int(s.reps_completed or 0)}
        if s.weight_kg and s.weight_kg > 0:
            # As logged: per implement for dumbbells/kettlebells done with one in each hand.
            item["weight"] = round(float(s.weight_kg), 2)
        sets.append(item)

    start = _to_utc_naive(workout_session.started_at)
    end = _to_utc_naive(workout_session.finished_at) if workout_session.finished_at else start
    elapsed_seconds = max(1, int((end - start).total_seconds()))

    doc: dict = {
        "version": "1.0",
        "start_time": _iso_z(start),
        "utc_offset": int(utc_offset_seconds),
        "elapsed_time": elapsed_seconds,
        "creator": {"name": STRAVA_CREATOR_NAME},
        "sets": sets,
    }

    hr_rows = session.scalars(
        select(HeartRateSample)
        .where(HeartRateSample.session_id == workout_session.id)
        .order_by(HeartRateSample.recorded_at.asc(), HeartRateSample.id.asc())
    ).all()
    times: list[int] = []
    bpms: list[int] = []
    for row in hr_rows:
        offset = int((_to_utc_naive(row.recorded_at) - start).total_seconds())
        if offset < 0 or offset > elapsed_seconds or row.bpm <= 0:
            continue
        if times and offset <= times[-1]:
            continue  # one sample per second, strictly increasing
        times.append(offset)
        bpms.append(int(row.bpm))
    if times:
        doc["streams"] = {"time": times, "heartrate": bpms}

    return doc


def _wait_for_strava_upload_activity_id(
    access_token: str,
    upload_id: int,
    timeout_seconds: int = 90,
) -> tuple[str, dict]:
    started = time.monotonic()
    last: dict = {}

    while True:
        status = get_upload(access_token, upload_id)
        last = status

        error = status.get("error")
        if error:
            raise StravaError(f"Strava upload failed: {error}")

        activity_id_raw = status.get("activity_id")
        if activity_id_raw is not None:
            return str(activity_id_raw), status

        if time.monotonic() - started >= timeout_seconds:
            raise StravaError("Timed out waiting for Strava upload to finish processing")

        time.sleep(2)


def _send_workout_to_strava_with_session(
    session,
    user_id: int,
    workout_session: WorkoutSession,
) -> StravaSendResult:
    if workout_session.status != WorkoutSessionStatus.COMPLETED:
        return StravaSendResult(
            ok=False,
            message="Workout session must be completed before export",
            activity_id=None,
            activity_url=None,
        )

    if not is_strava_configured():
        return StravaSendResult(
            ok=False,
            message="Strava is not configured on the server",
            activity_id=None,
            activity_url=None,
        )

    connection = _get_oauth_connection(session, user_id, OAuthProvider.STRAVA)
    if not connection:
        return StravaSendResult(
            ok=False,
            message="Strava is not connected",
            activity_id=None,
            activity_url=None,
        )

    export_row = session.scalar(
        select(WorkoutExport).where(
            and_(
                WorkoutExport.provider == OAuthProvider.STRAVA,
                WorkoutExport.session_id == workout_session.id,
            )
        )
    )
    if export_row and export_row.status == WorkoutExportStatus.SENT and export_row.remote_activity_id:
        return StravaSendResult(
            ok=True,
            message="Workout already sent to Strava",
            activity_id=export_row.remote_activity_id,
            activity_url=export_row.remote_activity_url,
        )

    if not export_row:
        export_row = WorkoutExport(
            user_id=user_id,
            session_id=workout_session.id,
            provider=OAuthProvider.STRAVA,
            status=WorkoutExportStatus.PENDING,
        )
        session.add(export_row)

    utc_offset_seconds = _session_utc_offset_seconds(session, workout_session)
    payload = _build_strava_activity_payload(session, workout_session, utc_offset_seconds)
    strength_doc = _build_strava_strength_upload(session, workout_session, utc_offset_seconds)
    upload_payload: dict | None = None

    try:
        access_token = _ensure_strava_access_token(session, user_id, connection)

        if strength_doc is not None:
            # Structured sets (and heart rate, if recorded) via Strava's JSON strength upload.
            filename = f"workout-session-{workout_session.id}.json"
            stream_points = len((strength_doc.get("streams") or {}).get("time") or [])
            upload_payload = {
                "mode": "json_upload",
                # The HR stream can be thousands of points; keep the record small.
                "file": {k: v for k, v in strength_doc.items() if k != "streams"},
                "hr_stream_points": stream_points,
            }
            upload_response = upload_activity(
                access_token,
                json.dumps(strength_doc, separators=(",", ":")).encode("utf-8"),
                data_type="json",
                filename=filename,
                content_type="application/json",
                sport_type=STRAVA_STRENGTH_SPORT_TYPE,
                name=str(payload.get("name") or "Strength Workout"),
                description=str(payload.get("description") or ""),
                trainer=int(payload.get("trainer") or 1),
                commute=int(payload.get("commute") or 0),
                external_id=filename,
            )
            upload_payload["upload_init"] = upload_response
            upload_id_raw = upload_response.get("id_str") or upload_response.get("id")
            if upload_id_raw is None:
                error = upload_response.get("error") or "missing upload id"
                raise StravaError(f"Strava upload init failed: {error}")

            activity_id, upload_status = _wait_for_strava_upload_activity_id(access_token, int(upload_id_raw))
            upload_payload["upload_final"] = upload_status
        else:
            # No completed sets to describe (the JSON format requires at least one).
            upload_payload = {"mode": "create_activity"}
            response = create_activity(access_token, payload)
            activity_id_raw = response.get("id_str") or response.get("id")
            if activity_id_raw is None:
                raise StravaError("Strava response missing activity id")
            activity_id = str(activity_id_raw)
            upload_payload["create_response"] = response
    except (StravaError, ValueError) as exc:
        export_row.status = WorkoutExportStatus.FAILED
        export_row.last_error = str(exc)[:780]
        export_row.payload_json = {
            "activity_payload": payload,
            "transport": upload_payload,
        }
        session.commit()
        return StravaSendResult(
            ok=False,
            message=f"Failed to send workout: {exc}",
            activity_id=None,
            activity_url=None,
        )

    export_row.status = WorkoutExportStatus.SENT
    export_row.remote_activity_id = activity_id
    export_row.remote_activity_url = _strava_activity_url(activity_id)
    export_row.payload_json = {
        "activity_payload": payload,
        "transport": upload_payload,
    }
    export_row.last_error = None
    session.commit()

    return StravaSendResult(
        ok=True,
        message="Workout sent to Strava",
        activity_id=activity_id,
        activity_url=export_row.remote_activity_url,
    )


def _get_default_user(session) -> User:
    user = session.get(User, DEFAULT_USER_ID)
    if user:
        return user

    user = User(id=DEFAULT_USER_ID, name=DEFAULT_USER_NAME)
    session.add(user)
    session.commit()
    return user


def _normalize_text(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[\-_/,]+", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value


def _exercise_name_key(name: str) -> str:
    return _normalize_text(name)


def _map_catalog_source(source: ExerciseCatalogSource) -> GQLExerciseCatalogSource:
    return GQLExerciseCatalogSource(source.value)


def _map_equipment_type(equipment: EquipmentType) -> GQLEquipmentType:
    return GQLEquipmentType(equipment.value)


def _catalog_item_type(item: ExerciseCatalogItem, aliases: list[str]) -> ExerciseCatalogItemType:
    return ExerciseCatalogItemType(
        id=item.id,
        source=_map_catalog_source(item.source),
        source_exercise_id=item.source_exercise_id,
        canonical_name=item.canonical_name,
        equipment_type=_map_equipment_type(item.equipment_type),
        movement_category=item.movement_category,
        primary_muscle=item.primary_muscle,
        aliases=aliases,
    )


def _get_or_create_exercise_by_name(session, exercise_name: str) -> Exercise:
    """Find an exercise by name (case-insensitive), or create it.

    New exercises are linked to the Strava catalog: a catalog name (e.g. "Barbell Back Squat")
    links to that type, anything else is a custom exercise linked to TOTAL_BODY_GENERIC.
    """
    name = exercise_name.strip()
    if not name:
        raise ValueError("exercise_name must not be empty")

    existing = session.scalar(
        select(Exercise)
        .where(func.lower(Exercise.name) == name.lower())
        .order_by(Exercise.id.asc())
    )
    if existing:
        if existing.catalog_item_id is None:
            catalog_item = catalog_item_for_new_exercise(session, existing.name)
            if catalog_item:
                existing.catalog_item_id = catalog_item.id
        return existing

    catalog_item = catalog_item_for_new_exercise(session, name)
    exercise = Exercise(name=name[:120], catalog_item_id=catalog_item.id if catalog_item else None)
    session.add(exercise)
    session.flush()
    return exercise


def _latest_active_run(session, plan_id: int) -> PlanRun | None:
    return session.scalar(
        select(PlanRun)
        .where(and_(PlanRun.plan_id == plan_id, PlanRun.status == PlanRunStatus.ACTIVE))
        .order_by(PlanRun.id.desc())
    )


def _active_plan_context(session, user_id: int) -> ActivePlanContext | None:
    plan = session.scalar(
        select(Plan)
        .where(and_(Plan.user_id == user_id, Plan.is_active.is_(True)))
        .order_by(Plan.id.desc())
    )
    if not plan:
        return None

    run = _latest_active_run(session, plan.id)
    if not run:
        return None
    return ActivePlanContext(plan=plan, run=run)


def _get_user_plan(session, user_id: int, plan_id: int) -> Plan | None:
    plan = session.get(Plan, plan_id)
    if not plan or plan.user_id != user_id:
        return None
    return plan


def _in_progress_session_plan(session, user_id: int) -> Plan | None:
    """Return the plan that owns the user's in-progress workout session, if any."""
    ws = session.scalar(
        select(WorkoutSession)
        .where(
            and_(
                WorkoutSession.user_id == user_id,
                WorkoutSession.status == WorkoutSessionStatus.IN_PROGRESS,
            )
        )
        .order_by(WorkoutSession.started_at.desc())
    )
    if not ws:
        return None
    run = session.get(PlanRun, ws.plan_run_id)
    if not run:
        return None
    return session.get(Plan, run.plan_id)


def _start_plan_run(session, user_id: int, plan_id: int) -> PlanRun:
    """Create a fresh run for a plan, snapshotting current 1RM baselines for reset support."""
    run = PlanRun(user_id=user_id, plan_id=plan_id, current_week=1, current_workout_index=0)
    session.add(run)
    session.flush()

    exercise_ids = set(
        session.scalars(
            select(PlanWorkoutExercise.exercise_id)
            .join(PlanWorkout, PlanWorkout.id == PlanWorkoutExercise.plan_workout_id)
            .where(PlanWorkout.plan_id == plan_id)
        ).all()
    )
    for exercise_id in exercise_ids:
        baseline = _get_baseline(session, user_id, exercise_id)
        if not baseline:
            continue
        _upsert_plan_run_baseline(
            session,
            plan_run_id=run.id,
            exercise_id=exercise_id,
            baseline_1rm_kg=baseline.baseline_1rm_kg,
        )
    return run


def _plan_summary_type(session, plan: Plan) -> PlanSummaryType:
    workouts = _get_workouts_in_plan(session, plan.id)
    workout_ids = [w.id for w in workouts]
    exercise_count = 0
    if workout_ids:
        exercise_count = int(
            session.scalar(
                select(func.count(PlanWorkoutExercise.id)).where(
                    PlanWorkoutExercise.plan_workout_id.in_(workout_ids)
                )
            )
            or 0
        )

    active_run = _latest_active_run(session, plan.id)
    latest_run = active_run or session.scalar(
        select(PlanRun).where(PlanRun.plan_id == plan.id).order_by(PlanRun.id.desc())
    )

    run_ids = session.scalars(select(PlanRun.id).where(PlanRun.plan_id == plan.id)).all()
    completed_count = 0
    last_workout_at = None
    if run_ids:
        completed_filter = and_(
            WorkoutSession.plan_run_id.in_(run_ids),
            WorkoutSession.status == WorkoutSessionStatus.COMPLETED,
        )
        completed_count = int(
            session.scalar(select(func.count(WorkoutSession.id)).where(completed_filter)) or 0
        )
        last_workout_at = session.scalar(
            select(func.max(WorkoutSession.finished_at)).where(completed_filter)
        )

    return PlanSummaryType(
        id=plan.id,
        name=plan.name,
        is_active=bool(plan.is_active),
        is_completed=latest_run is not None and active_run is None,
        total_weeks=plan.total_weeks,
        days_per_week=len(workouts),
        exercise_count=exercise_count,
        current_week=latest_run.current_week if latest_run else None,
        current_workout_index=latest_run.current_workout_index if latest_run else None,
        completed_workout_count=completed_count,
        last_workout_at=last_workout_at,
        created_at=plan.created_at,
    )


def _delete_plan_cascade(session, plan: Plan) -> None:
    run_ids = session.scalars(select(PlanRun.id).where(PlanRun.plan_id == plan.id)).all()

    session_ids = (
        session.scalars(
            select(WorkoutSession.id).where(WorkoutSession.plan_run_id.in_(run_ids))
        ).all()
        if run_ids
        else []
    )
    entry_ids = (
        session.scalars(
            select(SessionExerciseEntry.id).where(SessionExerciseEntry.session_id.in_(session_ids))
        ).all()
        if session_ids
        else []
    )

    if entry_ids:
        session.execute(delete(SessionSet).where(SessionSet.entry_id.in_(entry_ids)))
        session.execute(delete(SessionExerciseEntry).where(SessionExerciseEntry.id.in_(entry_ids)))

    if session_ids:
        session.execute(delete(HeartRateSample).where(HeartRateSample.session_id.in_(session_ids)))
        session.execute(delete(WorkoutExport).where(WorkoutExport.session_id.in_(session_ids)))
        session.execute(delete(WorkoutSession).where(WorkoutSession.id.in_(session_ids)))

    if run_ids:
        session.execute(delete(RunExerciseState).where(RunExerciseState.plan_run_id.in_(run_ids)))
        session.execute(delete(PlanRunBaseline).where(PlanRunBaseline.plan_run_id.in_(run_ids)))
        session.execute(delete(ResetEvent).where(ResetEvent.plan_run_id.in_(run_ids)))
        session.execute(delete(PlanRun).where(PlanRun.id.in_(run_ids)))

    workout_ids = session.scalars(
        select(PlanWorkout.id).where(PlanWorkout.plan_id == plan.id)
    ).all()
    if workout_ids:
        session.execute(
            delete(PlanWorkoutExercise).where(PlanWorkoutExercise.plan_workout_id.in_(workout_ids))
        )
        session.execute(delete(PlanWorkout).where(PlanWorkout.id.in_(workout_ids)))

    session.execute(delete(Plan).where(Plan.id == plan.id))


def _exercise_equipment(session, exercise: Exercise | None, user_id: int) -> GQLEquipmentType | None:
    """Equipment for plate math / warm-ups: the user's choice, else catalog or name detection.

    Null when genuinely unknown, so clients keep their fallback (T1/T2 lifts assumed barbell).
    """
    if not exercise:
        return None
    info = rec.load_exercise_infos(session, user_id, [exercise.id]).get(exercise.id)
    if info is None:
        return None
    if info.equipment_override is None and info.equipment_auto == EquipmentType.OTHER.value:
        return None
    return GQLEquipmentType(info.equipment)


def _personal_records_from_analysis(
    analysis: rec.Analysis, session_ids: set[int]
) -> dict[int, list[PersonalRecordType]]:
    """Heaviest-weight and est. 1RM PRs per session, taken from the shared records engine.

    The records engine replays every completed set chronologically, so web records, goals and
    these PRs always agree. An exercise's first-ever session is not a PR (nothing to beat).
    """
    kinds = {
        rec.PR_WEIGHT: GQLPersonalRecordKind.WEIGHT,
        rec.PR_E1RM: GQLPersonalRecordKind.ESTIMATED_1RM,
    }
    out: dict[int, list[PersonalRecordType]] = {sid: [] for sid in session_ids}
    for a in analysis.achievements:
        kind = kinds.get(a.kind)
        if kind is None or a.session_id not in out or a.exercise_id is None:
            continue
        out[a.session_id].append(
            PersonalRecordType(
                exercise_id=a.exercise_id,
                exercise_name=a.exercise_name or f"Exercise {a.exercise_id}",
                kind=kind,
                value_kg=round(a.value_kg or 0.0, 2),
                reps=int(a.reps or 0),
                previous_kg=round(a.previous_value_kg or 0.0, 2),
            )
        )
    return out


def _personal_records_for_sessions(
    session, user_id: int, session_ids: set[int]
) -> dict[int, list[PersonalRecordType]]:
    """Find PRs set in the given completed sessions (see `_personal_records_from_analysis`)."""
    if not session_ids:
        return {}
    return _personal_records_from_analysis(rec.build_analysis(session, user_id), session_ids)


def _build_session_type(session, workout_session: WorkoutSession) -> WorkoutSessionType:
    entries = session.scalars(
        select(SessionExerciseEntry)
        .where(SessionExerciseEntry.session_id == workout_session.id)
        .order_by(SessionExerciseEntry.id.asc())
    ).all()
    out_entries: list[SessionExerciseEntryType] = []
    infos = rec.load_exercise_infos(
        session, workout_session.user_id, {e.exercise_id for e in entries}
    )

    for entry in entries:
        sets = session.scalars(
            select(SessionSet)
            .where(SessionSet.entry_id == entry.id)
            .order_by(SessionSet.set_index.asc())
        ).all()
        exercise = session.get(Exercise, entry.exercise_id)
        template = _get_optional(session, PlanWorkoutExercise, entry.plan_workout_exercise_id)
        protocol = (
            GQLProgressionProtocol(template.progression_protocol.value)
            if template
            else GQLProgressionProtocol.BASIC
        )
        tier = GQLExerciseTier(template.tier.value) if template and template.tier else None
        expected_rest = _expected_rest_seconds(template.tier if template else None)

        out_entries.append(
            SessionExerciseEntryType(
                id=entry.id,
                plan_workout_exercise_id=entry.plan_workout_exercise_id,
                equipment_type=_exercise_equipment(session, exercise, workout_session.user_id),
                exercise_id=entry.exercise_id,
                exercise_name=exercise.name if exercise else f"Exercise {entry.exercise_id}",
                planned_sets=entry.planned_sets,
                planned_reps=entry.planned_reps,
                planned_weight_kg=entry.planned_weight_kg,
                progression_protocol=protocol,
                tier=tier,
                expected_rest_seconds=expected_rest,
                weight_per_hand=bool(
                    infos.get(entry.exercise_id) and infos[entry.exercise_id].weight_per_hand
                ),
                sets=[
                    _set_type(s)
                    for s in sets
                ],
            )
        )

    hr_count, hr_avg, hr_max = _session_heart_rate_stats(session, workout_session.id)
    export_row = session.scalar(
        select(WorkoutExport)
        .where(
            and_(
                WorkoutExport.session_id == workout_session.id,
                WorkoutExport.provider == OAuthProvider.STRAVA,
            )
        )
        .order_by(WorkoutExport.id.desc())
    )

    personal_records: list[PersonalRecordType] = []
    if workout_session.status == WorkoutSessionStatus.COMPLETED:
        personal_records = _personal_records_for_sessions(
            session, workout_session.user_id, {workout_session.id}
        )[workout_session.id]
    return WorkoutSessionType(
        id=workout_session.id,
        status=_map_status(workout_session.status),
        started_at=workout_session.started_at,
        finished_at=workout_session.finished_at,
        heart_rate_sample_count=hr_count,
        avg_heart_rate_bpm=hr_avg,
        max_heart_rate_bpm=hr_max,
        strava_export_status=_map_export_status(export_row.status) if export_row else None,
        strava_activity_id=export_row.remote_activity_id if export_row else None,
        strava_activity_url=export_row.remote_activity_url if export_row else None,
        strava_last_error=export_row.last_error if export_row else None,
        plan_workout_id=workout_session.plan_workout_id,
        plan_workout_name=_session_display_name(session, workout_session),
        entries=out_entries,
        personal_records=personal_records,
    )


def _get_workouts_in_plan(session, plan_id: int) -> list[PlanWorkout]:
    return session.scalars(
        select(PlanWorkout).where(PlanWorkout.plan_id == plan_id).order_by(PlanWorkout.sequence_index.asc())
    ).all()


def _get_plan_templates_for_workout(session, plan_workout_id: int) -> list[PlanWorkoutExercise]:
    return session.scalars(
        select(PlanWorkoutExercise)
        .where(PlanWorkoutExercise.plan_workout_id == plan_workout_id)
        .order_by(PlanWorkoutExercise.id.asc())
    ).all()


def _template_for_exercise_in_plan(
    session,
    plan_id: int,
    exercise_id: int,
) -> PlanWorkoutExercise | None:
    return session.scalar(
        select(PlanWorkoutExercise)
        .join(PlanWorkout, PlanWorkout.id == PlanWorkoutExercise.plan_workout_id)
        .where(and_(PlanWorkout.plan_id == plan_id, PlanWorkoutExercise.exercise_id == exercise_id))
        .order_by(PlanWorkout.sequence_index.asc(), PlanWorkoutExercise.id.asc())
    )


def _get_baseline(session, user_id: int, exercise_id: int) -> ExerciseBaseline | None:
    return session.scalar(
        select(ExerciseBaseline).where(
            and_(ExerciseBaseline.user_id == user_id, ExerciseBaseline.exercise_id == exercise_id)
        )
    )


def _get_plan_run_baseline(session, plan_run_id: int, exercise_id: int) -> PlanRunBaseline | None:
    return session.scalar(
        select(PlanRunBaseline).where(
            and_(PlanRunBaseline.plan_run_id == plan_run_id, PlanRunBaseline.exercise_id == exercise_id)
        )
    )


def _upsert_plan_run_baseline(
    session,
    plan_run_id: int,
    exercise_id: int,
    baseline_1rm_kg: float,
) -> PlanRunBaseline:
    row = _get_plan_run_baseline(session, plan_run_id, exercise_id)
    if row:
        row.baseline_1rm_kg = baseline_1rm_kg
        return row

    row = PlanRunBaseline(
        plan_run_id=plan_run_id,
        exercise_id=exercise_id,
        baseline_1rm_kg=baseline_1rm_kg,
    )
    session.add(row)
    session.flush()
    return row


def _get_or_create_run_state(
    session,
    plan_run_id: int,
    exercise_id: int,
    tier: ExerciseTier | None,
    default_weight: float,
) -> RunExerciseState:
    state = session.scalar(
        select(RunExerciseState).where(
            and_(
                RunExerciseState.plan_run_id == plan_run_id,
                RunExerciseState.exercise_id == exercise_id,
                RunExerciseState.tier == tier,
            )
        )
    )
    if state:
        return state

    state = RunExerciseState(
        plan_run_id=plan_run_id,
        exercise_id=exercise_id,
        tier=tier,
        current_weight_kg=default_weight,
        failure_count=0,
        needs_new_1rm=False,
    )
    session.add(state)
    session.flush()
    return state


def _days_since(reference: datetime | None) -> int | None:
    if reference is None:
        return None
    delta = _now_utc().date() - reference.date()
    return delta.days


def _exercise_label(exercise_name: str, tier: ExerciseTier | None) -> str:
    if tier is None:
        return exercise_name
    return f"{exercise_name} ({tier.value})"


def _round_to_increment(weight_kg: float, increment_kg: float) -> float:
    inc = increment_kg if increment_kg > 0 else DEFAULT_WEIGHT_INCREMENT_KG
    steps = int((max(0.0, weight_kg) / inc) + 0.5)
    return round(steps * inc, 3)


def _estimated_1rm_from_sets(session_sets: list[SessionSet]) -> float | None:
    estimates: list[float] = []
    for s in session_sets:
        if not s.completed:
            continue
        if s.reps_completed is None or s.reps_completed <= 0:
            continue
        if s.weight_kg is None or s.weight_kg <= 0:
            continue
        estimates.append(s.weight_kg * (1.0 + (s.reps_completed / 30.0)))

    if not estimates:
        return None
    return round(max(estimates), 2)


def _to_plan_exercise_type(
    session,
    row: PlanWorkoutExercise,
    equipment: dict[int, rec.ExerciseInfo] | None = None,
) -> PlanExerciseType:
    exercise = session.get(Exercise, row.exercise_id)
    tier = GQLExerciseTier(row.tier.value) if row.tier else None
    info = (equipment or {}).get(row.exercise_id)
    return PlanExerciseType(
        id=row.id,
        exercise_id=row.exercise_id,
        exercise_name=exercise.name if exercise else f"Exercise {row.exercise_id}",
        sets=row.sets,
        reps=row.reps,
        target_weight_kg=row.target_weight_kg,
        progression_type=GQLProgressionType(row.progression_type.value),
        progression_protocol=GQLProgressionProtocol(row.progression_protocol.value),
        tier=tier,
        progression_value=row.progression_value,
        training_max_ratio=row.training_max_ratio,
        amrap_last_set=row.amrap_last_set,
        equipment=GQLEquipmentType(info.equipment if info else EquipmentType.OTHER.value),
        equipment_auto=GQLEquipmentType(info.equipment_auto if info else EquipmentType.OTHER.value),
        equipment_override=(
            GQLEquipmentType(info.equipment_override) if info and info.equipment_override else None
        ),
        weight_per_hand=bool(info and info.weight_per_hand),
        weight_per_hand_auto=bool(info and info.weight_per_hand_auto),
        weight_per_hand_override=info.weight_per_hand_override if info else None,
    )


def _active_plan_type(session, user_id: int) -> ActivePlanType | None:
    ctx = _active_plan_context(session, user_id)
    if not ctx:
        return None

    workouts = _get_workouts_in_plan(session, ctx.plan.id)
    rows_by_workout = {w.id: _get_plan_templates_for_workout(session, w.id) for w in workouts}
    equipment = rec.load_exercise_infos(
        session,
        user_id,
        {row.exercise_id for rows in rows_by_workout.values() for row in rows},
    )
    out_workouts: list[PlanWorkoutType] = []
    for workout in workouts:
        exercise_rows = rows_by_workout[workout.id]
        out_workouts.append(
            PlanWorkoutType(
                id=workout.id,
                name=workout.name,
                sequence_index=workout.sequence_index,
                exercises=[_to_plan_exercise_type(session, row, equipment) for row in exercise_rows],
            )
        )

    return ActivePlanType(
        id=ctx.plan.id,
        name=ctx.plan.name,
        total_weeks=ctx.plan.total_weeks,
        days_per_week=len(out_workouts),
        current_week=ctx.run.current_week,
        current_workout_index=ctx.run.current_workout_index,
        workouts=out_workouts,
    )


@dataclass
class PreparedExercise:
    template: PlanWorkoutExercise
    state: RunExerciseState
    sets: int
    reps: int
    set_prescriptions: list


def _resolve_plan_workout(session, ctx: ActivePlanContext, plan_workout_id: int | None) -> PlanWorkout:
    workouts = _get_workouts_in_plan(session, ctx.plan.id)
    if not workouts:
        raise ValueError("Active plan has no workouts.")
    if plan_workout_id is not None:
        workout = session.get(PlanWorkout, plan_workout_id)
        if workout is None or workout.plan_id != ctx.plan.id:
            raise ValueError("plan_workout_id not in active plan")
        return workout
    workout_index = ctx.run.current_workout_index
    if workout_index >= len(workouts):
        workout_index = 0
    return workouts[workout_index]


def _prepare_workout(session, user_id: int, run: PlanRun, workout: PlanWorkout) -> list[PreparedExercise]:
    """Resolve run state and set prescriptions for every exercise in a plan workout.

    May create run states and apply pending 1RM resets; callers that only want a preview should
    not commit. Raises ValueError if an exercise needs a new 1RM that hasn't been provided.
    """
    templates = _get_plan_templates_for_workout(session, workout.id)
    prepared: list[PreparedExercise] = []
    needs_reset_exercises: list[str] = []

    for t in templates:
        baseline = _get_baseline(session, user_id, t.exercise_id)
        default_weight = initial_weight_for_template(t, baseline.baseline_1rm_kg if baseline else None)
        state = _get_or_create_run_state(
            session,
            plan_run_id=run.id,
            exercise_id=t.exercise_id,
            tier=t.tier,
            default_weight=default_weight,
        )
        if state.needs_new_1rm:
            if baseline is None:
                exercise = session.get(Exercise, t.exercise_id)
                exercise_name = exercise.name if exercise else f"Exercise {t.exercise_id}"
                needs_reset_exercises.append(_exercise_label(exercise_name, t.tier))
                continue
            state.current_weight_kg = initial_weight_for_template(t, baseline.baseline_1rm_kg)
            state.failure_count = 0
            state.needs_new_1rm = False

        prescription = exercise_prescription(t, state)
        prepared.append(
            PreparedExercise(
                template=t,
                state=state,
                sets=prescription.sets,
                reps=prescription.reps,
                set_prescriptions=prescription.set_prescriptions,
            )
        )

    if needs_reset_exercises:
        names = ", ".join(needs_reset_exercises)
        raise ValueError(
            f"Update 1RM before continuing for: {names}. "
            "Go to Settings and set the missing 1RM values, then start workout again."
        )
    return prepared


def _get_optional(session, model, ident):
    return session.get(model, ident) if ident is not None else None


def _session_display_name(session, ws: WorkoutSession) -> str:
    if ws.name:
        return ws.name
    workout = _get_optional(session, PlanWorkout, ws.plan_workout_id)
    return workout.name if workout else "Workout"


def _prescribed_sets(entry: SessionExerciseEntry, sets: list[SessionSet]) -> list[SessionSet]:
    """Sets that count for progression: the prescribed ones, not extras added mid-workout."""
    return [s for s in sets if s.set_index <= entry.planned_sets]


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _from_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _apply_finish(session, ws: WorkoutSession, finished_at: datetime) -> None:
    """Mark a session completed, update 1RMs, run progression, and advance the plan run.

    Records a snapshot of everything it changes on `ws.progression_snapshot` so the effect can be
    undone if this workout is later edited or deleted. Does not commit.

    Progression rules:
    - Only plan exercises performed as planned (not swapped, not added) progress.
    - An exercise with no completed sets (skipped) leaves its progression untouched.
    - Only the prescribed sets count; extra sets added mid-workout don't affect pass/fail.
    """
    ws.status = WorkoutSessionStatus.COMPLETED
    ws.finished_at = finished_at
    run = _get_optional(session, PlanRun, ws.plan_run_id)

    snapshot: dict = {"baselines": {}, "states": [], "run": None}
    if run is not None:
        snapshot["run"] = {
            "id": run.id,
            "current_week": run.current_week,
            "current_workout_index": run.current_workout_index,
            "status": run.status.value,
            "completed_at": _iso(run.completed_at),
        }

    entries = session.scalars(
        select(SessionExerciseEntry).where(SessionExerciseEntry.session_id == ws.id)
    ).all()

    for entry in entries:
        sets = session.scalars(
            select(SessionSet)
            .where(SessionSet.entry_id == entry.id)
            .order_by(SessionSet.set_index.asc())
        ).all()

        baseline = _get_baseline(session, ws.user_id, entry.exercise_id)
        key = str(entry.exercise_id)
        if key not in snapshot["baselines"]:
            snapshot["baselines"][key] = baseline.baseline_1rm_kg if baseline else None

        estimated_1rm = _estimated_1rm_from_sets(sets)
        if estimated_1rm is not None:
            if baseline is None:
                baseline = ExerciseBaseline(
                    user_id=ws.user_id,
                    exercise_id=entry.exercise_id,
                    baseline_1rm_kg=estimated_1rm,
                )
                session.add(baseline)
            elif estimated_1rm > baseline.baseline_1rm_kg:
                baseline.baseline_1rm_kg = estimated_1rm

        template = _get_optional(session, PlanWorkoutExercise, entry.plan_workout_exercise_id)
        if run is None or template is None or template.exercise_id != entry.exercise_id:
            continue
        if not any(s.completed for s in sets):
            continue  # skipped entirely

        existing_state = session.scalar(
            select(RunExerciseState).where(
                and_(
                    RunExerciseState.plan_run_id == run.id,
                    RunExerciseState.exercise_id == entry.exercise_id,
                    RunExerciseState.tier.is_(None) if template.tier is None else RunExerciseState.tier == template.tier,
                )
            )
        )
        snapshot["states"].append(
            {
                "exercise_id": entry.exercise_id,
                "tier": template.tier.value if template.tier else None,
                "existed": existing_state is not None,
                "current_weight_kg": existing_state.current_weight_kg if existing_state else None,
                "failure_count": existing_state.failure_count if existing_state else None,
                "needs_new_1rm": existing_state.needs_new_1rm if existing_state else None,
                "last_completed_at": _iso(existing_state.last_completed_at) if existing_state else None,
            }
        )

        baseline_1rm_kg = baseline.baseline_1rm_kg if baseline else None
        state = _get_or_create_run_state(
            session,
            plan_run_id=run.id,
            exercise_id=entry.exercise_id,
            tier=template.tier,
            default_weight=entry.planned_weight_kg,
        )

        result = evaluate_progression(
            template=template,
            state=state,
            baseline_1rm_kg=baseline_1rm_kg,
            session_sets=_prescribed_sets(entry, sets),
        )

        if result.needs_new_1rm and baseline_1rm_kg is not None:
            state.current_weight_kg = initial_weight_for_template(template, baseline_1rm_kg)
            state.failure_count = 0
            state.needs_new_1rm = False
        else:
            state.current_weight_kg = result.next_weight_kg
            state.failure_count = result.failure_count
            state.needs_new_1rm = result.needs_new_1rm

        state.last_completed_at = finished_at

    if run is not None:
        plan = session.get(Plan, run.plan_id)
        workouts = _get_workouts_in_plan(session, run.plan_id)
        if workouts:
            run.current_workout_index += 1
            if run.current_workout_index >= len(workouts):
                run.current_workout_index = 0
                run.current_week += 1

                if plan and plan.total_weeks is not None and run.current_week > plan.total_weeks:
                    run.status = PlanRunStatus.COMPLETED
                    run.completed_at = _now_utc()

    ws.progression_snapshot = snapshot


def _is_latest_completed_workout(session, ws: WorkoutSession) -> bool:
    latest = session.scalar(
        select(WorkoutSession)
        .where(
            and_(
                WorkoutSession.user_id == ws.user_id,
                WorkoutSession.status == WorkoutSessionStatus.COMPLETED,
            )
        )
        .order_by(WorkoutSession.finished_at.desc(), WorkoutSession.id.desc())
    )
    return latest is not None and latest.id == ws.id


def _can_recalculate(session, ws: WorkoutSession) -> bool:
    """Undoing a workout's effect is only safe for the most recent one with a snapshot.

    Anything later may have built on its 1RMs/run state, so older workouts are edited as history only.
    """
    return bool(ws.progression_snapshot) and _is_latest_completed_workout(session, ws)


def _restore_snapshot(session, ws: WorkoutSession) -> None:
    """Undo the progression effects recorded by `_apply_finish`. Does not commit."""
    snapshot = ws.progression_snapshot or {}

    for key, value in (snapshot.get("baselines") or {}).items():
        baseline = _get_baseline(session, ws.user_id, int(key))
        if value is None:
            if baseline is not None:
                session.delete(baseline)
        elif baseline is not None:
            baseline.baseline_1rm_kg = value
        else:
            session.add(ExerciseBaseline(user_id=ws.user_id, exercise_id=int(key), baseline_1rm_kg=value))

    run_snapshot = snapshot.get("run")
    run = session.get(PlanRun, run_snapshot["id"]) if run_snapshot else None
    if run is not None:
        for item in snapshot.get("states") or []:
            tier = ExerciseTier(item["tier"]) if item["tier"] else None
            state = session.scalar(
                select(RunExerciseState).where(
                    and_(
                        RunExerciseState.plan_run_id == run.id,
                        RunExerciseState.exercise_id == item["exercise_id"],
                        RunExerciseState.tier.is_(None) if tier is None else RunExerciseState.tier == tier,
                    )
                )
            )
            if not item["existed"]:
                if state is not None:
                    session.delete(state)
                continue
            if state is None:
                continue
            state.current_weight_kg = item["current_weight_kg"]
            state.failure_count = item["failure_count"]
            state.needs_new_1rm = item["needs_new_1rm"]
            state.last_completed_at = _from_iso(item["last_completed_at"])

        run.current_week = run_snapshot["current_week"]
        run.current_workout_index = run_snapshot["current_workout_index"]
        run.status = PlanRunStatus(run_snapshot["status"])
        run.completed_at = _from_iso(run_snapshot["completed_at"])

    ws.progression_snapshot = None
    session.flush()


def _delete_session_rows(session, ws: WorkoutSession) -> None:
    entry_ids = session.scalars(
        select(SessionExerciseEntry.id).where(SessionExerciseEntry.session_id == ws.id)
    ).all()
    if entry_ids:
        session.execute(delete(SessionSet).where(SessionSet.entry_id.in_(entry_ids)))
        session.execute(delete(SessionExerciseEntry).where(SessionExerciseEntry.id.in_(entry_ids)))
    session.execute(delete(HeartRateSample).where(HeartRateSample.session_id == ws.id))
    session.execute(delete(WorkoutExport).where(WorkoutExport.session_id == ws.id))
    session.execute(delete(WorkoutSession).where(WorkoutSession.id == ws.id))


def _in_progress_entry(session, user_id: int, entry_id: int) -> tuple[SessionExerciseEntry, WorkoutSession]:
    entry = session.get(SessionExerciseEntry, entry_id)
    ws = session.get(WorkoutSession, entry.session_id) if entry else None
    if not entry or not ws or ws.user_id != user_id:
        raise ValueError("Exercise not found in workout")
    if ws.status != WorkoutSessionStatus.IN_PROGRESS:
        raise ValueError("The workout is no longer in progress")
    return entry, ws


def _entry_sets(session, entry_id: int) -> list[SessionSet]:
    return list(
        session.scalars(
            select(SessionSet).where(SessionSet.entry_id == entry_id).order_by(SessionSet.set_index.asc())
        ).all()
    )


def _add_ad_hoc_entry(
    session, ws: WorkoutSession, exercise_name: str, sets: int, reps: int, weight_kg: float
) -> SessionExerciseEntry:
    name = exercise_name.strip()
    if not name:
        raise ValueError("Exercise name is required")
    if sets <= 0 or sets > 20 or reps <= 0 or weight_kg < 0:
        raise ValueError("Use 1-20 sets, reps > 0 and a weight >= 0")
    exercise = _get_or_create_exercise_by_name(session, name)
    entry = SessionExerciseEntry(
        session_id=ws.id,
        plan_workout_exercise_id=None,
        exercise_id=exercise.id,
        planned_sets=sets,
        planned_reps=reps,
        planned_weight_kg=weight_kg,
    )
    session.add(entry)
    session.flush()
    for index in range(1, sets + 1):
        session.add(SessionSet(entry_id=entry.id, set_index=index, target_reps=reps, weight_kg=weight_kg))
    return entry


def _maybe_auto_send_to_strava(session, ws: WorkoutSession) -> None:
    pref = session.scalar(select(UserPreference).where(UserPreference.user_id == ws.user_id))
    if pref and pref.strava_auto_send_on_finish:
        _send_workout_to_strava_with_session(session, user_id=ws.user_id, workout_session=ws)


def _insert_heart_rate_samples(session, workout_session_id: int, samples: list[HeartRateSampleInput]) -> int:
    """Insert samples, skipping timestamps already stored so client retries are safe."""
    for item in samples:
        bpm = int(item.bpm)
        if bpm < 20 or bpm > 255:
            raise ValueError(f"Invalid bpm value {bpm}. Expected range: 20-255")

    existing = set(
        session.scalars(
            select(HeartRateSample.recorded_at).where(HeartRateSample.session_id == workout_session_id)
        ).all()
    )
    inserted = 0
    for item in samples:
        recorded_at = _to_utc_naive(item.recorded_at)
        if recorded_at in existing:
            continue
        existing.add(recorded_at)
        session.add(
            HeartRateSample(
                session_id=workout_session_id,
                recorded_at=recorded_at,
                bpm=int(item.bpm),
                source=(item.source or "BLE")[:40],
            )
        )
        inserted += 1
    return inserted


def _get_user_session(session, user_id: int, session_id: int) -> WorkoutSession:
    ws = session.get(WorkoutSession, session_id)
    if not ws or ws.user_id != user_id:
        raise ValueError("session_id not found")
    return ws


def _set_type(sset: SessionSet) -> SessionSetType:
    return SessionSetType(
        id=sset.id,
        set_index=sset.set_index,
        target_reps=sset.target_reps,
        is_amrap=sset.is_amrap,
        reps_completed=sset.reps_completed,
        weight_kg=sset.weight_kg,
        duration_seconds=sset.duration_seconds,
        completed=sset.completed,
        completed_at=sset.completed_at,
        skipped=bool(sset.skipped),
    )


def _in_progress_set(session, user_id: int, session_set_id: int) -> SessionSet:
    sset = session.get(SessionSet, session_set_id)
    if not sset:
        raise ValueError("session_set_id not found")
    entry = session.get(SessionExerciseEntry, sset.entry_id)
    ws = session.get(WorkoutSession, entry.session_id) if entry else None
    if not ws or ws.user_id != user_id:
        raise ValueError("session_set_id not found")
    if ws.status != WorkoutSessionStatus.IN_PROGRESS:
        raise ValueError("Sets can only be changed while the workout is in progress")
    return sset
REP_MAX_TARGETS = (1, 3, 5, 8, 10)
NEXT_GOAL_LIMIT = 5


def _to_achievement_type(a: rec.Achievement) -> AchievementType:
    return AchievementType(
        key=a.key,
        kind=a.kind,
        session_id=a.session_id,
        achieved_at=a.achieved_at,
        title=a.title,
        detail=a.detail,
        exercise_id=a.exercise_id,
        exercise_name=a.exercise_name,
        value_kg=round(a.value_kg, 3) if a.value_kg is not None else None,
        previous_value_kg=round(a.previous_value_kg, 3) if a.previous_value_kg is not None else None,
        reps=a.reps,
        goal_key=a.goal_key,
    )


def _to_goal_type(g: rec.GoalStatus) -> GoalType:
    return GoalType(
        key=g.key,
        source=g.source,
        kind=GQLGoalKind(g.kind),
        category=g.category,
        title=g.title,
        unit=g.unit,
        target_value=g.target_value,
        target_kg=round(g.target_kg, 3),
        target_reps=g.target_reps,
        current_value=g.current_value,
        progress=round(g.progress, 4),
        achieved=g.achieved,
        achieved_at=g.achieved_at,
        achieved_session_id=g.achieved_session_id,
        exercise_id=g.exercise_id,
        exercise_name=g.exercise_name,
        custom_goal_id=g.custom_goal_id,
        note=g.note,
        created_at=g.created_at,
    )


def _to_lift_record_type(r: rec.LiftRecord | None) -> LiftRecordType | None:
    if r is None:
        return None
    return LiftRecordType(
        value_kg=round(r.value_kg, 3),
        weight_kg=round(r.weight_kg, 3),
        reps=r.reps,
        session_id=r.session_id,
        achieved_at=r.achieved_at,
    )


def _to_exercise_record_type(st: rec.ExerciseStats) -> ExerciseRecordType:
    rep_maxes: list[RepMaxType] = []
    for reps in REP_MAX_TARGETS:
        weight = st.best_weight_for_reps(reps)
        if weight is not None:
            rep_maxes.append(RepMaxType(reps=reps, weight_kg=round(weight, 3)))
    return ExerciseRecordType(
        exercise_id=st.info.exercise_id,
        exercise_name=st.info.name,
        equipment=GQLEquipmentType(st.info.equipment),
        equipment_auto=GQLEquipmentType(st.info.equipment_auto),
        equipment_override=(
            GQLEquipmentType(st.info.equipment_override) if st.info.equipment_override else None
        ),
        is_barbell=st.info.is_barbell,
        weight_per_hand=st.info.weight_per_hand,
        weight_per_hand_auto=st.info.weight_per_hand_auto,
        weight_per_hand_override=st.info.weight_per_hand_override,
        heaviest=_to_lift_record_type(st.heaviest),
        best_estimated_1rm=_to_lift_record_type(st.best_e1rm),
        best_workout_volume=_to_lift_record_type(st.best_session_volume),
        rep_maxes=rep_maxes,
        total_sets=st.total_sets,
        total_reps=st.total_reps,
        total_volume_kg=round(st.total_volume_kg, 2),
        workout_count=st.session_count,
        first_at=st.first_at,
        last_at=st.last_at,
    )


def _next_goals_for_exercises(
    analysis: rec.Analysis,
    exercise_ids: set[int],
    limit: int = NEXT_GOAL_LIMIT,
) -> list[GoalType]:
    candidates = [
        g
        for g in analysis.goals
        if not g.achieved and (g.exercise_id is None or g.exercise_id in exercise_ids)
    ]
    # Custom goals first (the user picked them), then whatever is closest to done.
    candidates.sort(key=lambda g: (g.source != "CUSTOM", -g.progress, g.title))
    return [_to_goal_type(g) for g in candidates[:limit]]


@strawberry.type
class Query:
    @strawberry.field
    def exercises(self) -> list[ExerciseType]:
        with db_session() as session:
            rows = session.execute(
                select(Exercise, ExerciseCatalogItem)
                .outerjoin(ExerciseCatalogItem, ExerciseCatalogItem.id == Exercise.catalog_item_id)
                .order_by(Exercise.name.asc())
            ).all()
            return [
                ExerciseType(
                    id=exercise.id,
                    name=exercise.name,
                    strava_exercise_type=item.source_exercise_id if item else None,
                    strava_name=item.canonical_name if item else None,
                    strava_label=exercise_strava_label(exercise.name, item.canonical_name if item else None),
                )
                for exercise, item in rows
            ]

    @strawberry.field
    def exercise_catalog(self) -> list[ExerciseCatalogItemType]:
        """Every exercise that can be picked: Strava's strength-training exercise types, in
        Strava's order (grouped by `movementCategory`). Small enough (~650) to cache on clients."""
        with db_session() as session:
            items = session.scalars(
                select(ExerciseCatalogItem)
                .where(ExerciseCatalogItem.is_active.is_(True))
                .order_by(ExerciseCatalogItem.id.asc())
            ).all()
            aliases: dict[int, list[str]] = defaultdict(list)
            for alias in session.scalars(
                select(ExerciseCatalogAlias)
                .where(ExerciseCatalogAlias.is_active.is_(True))
                .order_by(ExerciseCatalogAlias.id.asc())
            ).all():
                aliases[alias.catalog_item_id].append(alias.alias)
            return [_catalog_item_type(item, aliases.get(item.id, [])) for item in items]

    @strawberry.field
    def exercise_catalog_item(self, catalog_item_id: int) -> ExerciseCatalogItemType | None:
        with db_session() as session:
            row = session.get(ExerciseCatalogItem, catalog_item_id)
            if not row or not row.is_active:
                return None
            aliases = session.scalars(
                select(ExerciseCatalogAlias.alias).where(
                    ExerciseCatalogAlias.catalog_item_id == row.id, ExerciseCatalogAlias.is_active.is_(True)
                )
            ).all()
            return _catalog_item_type(row, list(aliases))

    @strawberry.field
    def exercise_catalog_search(self, query: str, limit: int = 12) -> list[ExerciseCatalogMatchType]:
        key = _exercise_name_key(query)
        if not key:
            return []

        result_limit = max(1, min(limit, 50))
        like_value = f"%{key}%"

        with db_session() as session:
            rows = session.execute(
                select(ExerciseCatalogAlias, ExerciseCatalogItem)
                .join(ExerciseCatalogItem, ExerciseCatalogItem.id == ExerciseCatalogAlias.catalog_item_id)
                .where(
                    and_(
                        ExerciseCatalogAlias.is_active.is_(True),
                        ExerciseCatalogItem.is_active.is_(True),
                        or_(
                            ExerciseCatalogAlias.alias_normalized.like(like_value),
                            ExerciseCatalogItem.name_normalized.like(like_value),
                        ),
                    )
                )
                .order_by(ExerciseCatalogAlias.id.asc())
                .limit(max(result_limit * 12, 80))
            ).all()

            scored: dict[int, tuple[tuple[int, int, str], ExerciseCatalogMatchType]] = {}

            for alias, item in rows:
                alias_key = alias.alias_normalized
                name_key = item.name_normalized

                if alias_key == key or name_key == key:
                    score = 0
                elif alias_key.startswith(key) or name_key.startswith(key):
                    score = 1
                elif f" {key}" in alias_key or f" {key}" in name_key:
                    score = 2
                else:
                    score = 3

                match = ExerciseCatalogMatchType(
                    catalog_item_id=item.id,
                    canonical_name=item.canonical_name,
                    equipment_type=_map_equipment_type(item.equipment_type),
                    matched_alias=alias.alias,
                    source=_map_catalog_source(item.source),
                )
                rank = (score, len(alias.alias), item.canonical_name.lower())
                previous = scored.get(item.id)
                if previous is None or rank < previous[0]:
                    scored[item.id] = (rank, match)

            if len(scored) < result_limit:
                fallback_items = session.scalars(
                    select(ExerciseCatalogItem)
                    .where(
                        and_(
                            ExerciseCatalogItem.is_active.is_(True),
                            ExerciseCatalogItem.name_normalized.like(like_value),
                        )
                    )
                    .order_by(ExerciseCatalogItem.canonical_name.asc())
                    .limit(result_limit * 2)
                ).all()
                for item in fallback_items:
                    if item.id in scored:
                        continue
                    score = 1 if item.name_normalized.startswith(key) else 3
                    match = ExerciseCatalogMatchType(
                        catalog_item_id=item.id,
                        canonical_name=item.canonical_name,
                        equipment_type=_map_equipment_type(item.equipment_type),
                        matched_alias=item.canonical_name,
                        source=_map_catalog_source(item.source),
                    )
                    rank = (score, len(item.canonical_name), item.canonical_name.lower())
                    scored[item.id] = (rank, match)

            ordered = [pair[1] for pair in sorted(scored.values(), key=lambda x: x[0])]
            return ordered[:result_limit]

    @strawberry.field
    def active_plan(self) -> ActivePlanType | None:
        with db_session() as session:
            user = _get_default_user(session)
            return _active_plan_type(session, user.id)

    @strawberry.field
    def auth_status(self, info: Info) -> AuthStatusType:
        ctx = info.context if isinstance(info.context, dict) else {}
        return AuthStatusType(
            auth_required=bool(ctx.get("auth_required")),
            signed_in=ctx.get("user_id") is not None,
            username=ctx.get("username"),
        )

    @strawberry.field
    def workout_session(self, session_id: int) -> WorkoutSessionType | None:
        with db_session() as session:
            user = _get_default_user(session)
            ws = session.get(WorkoutSession, session_id)
            if not ws or ws.user_id != user.id:
                return None
            return _build_session_type(session, ws)

    @strawberry.field
    def workout_prescription(self, plan_workout_id: int | None = None) -> WorkoutPrescriptionType | None:
        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return None
            workout = _resolve_plan_workout(session, ctx, plan_workout_id)

            blocked_reason: str | None = None
            entries: list[PrescribedEntryType] = []
            try:
                prepared = _prepare_workout(session, user.id, ctx.run, workout)
            except ValueError as exc:
                blocked_reason = str(exc)
                prepared = []

            for item in prepared:
                t = item.template
                exercise = session.get(Exercise, t.exercise_id)
                weight = item.state.current_weight_kg
                entries.append(
                    PrescribedEntryType(
                        plan_workout_exercise_id=t.id,
                        exercise_id=t.exercise_id,
                        exercise_name=exercise.name if exercise else f"Exercise {t.exercise_id}",
                        planned_sets=item.sets,
                        planned_reps=item.reps,
                        planned_weight_kg=weight,
                        progression_protocol=GQLProgressionProtocol(t.progression_protocol.value),
                        tier=GQLExerciseTier(t.tier.value) if t.tier else None,
                        equipment_type=_exercise_equipment(session, exercise, user.id),
                        expected_rest_seconds=_expected_rest_seconds(t.tier),
                        sets=[
                            PrescribedSetType(
                                set_index=index,
                                target_reps=rx.target_reps,
                                is_amrap=rx.is_amrap,
                                weight_kg=weight,
                            )
                            for index, rx in enumerate(item.set_prescriptions, start=1)
                        ],
                    )
                )

            result = WorkoutPrescriptionType(
                plan_id=ctx.plan.id,
                plan_name=ctx.plan.name,
                plan_workout_id=workout.id,
                workout_name=workout.name,
                sequence_index=workout.sequence_index,
                week=ctx.run.current_week,
                blocked_reason=blocked_reason,
                entries=entries,
            )
            # Preview only: discard any run-state rows created while preparing.
            session.rollback()
            return result

    @strawberry.field
    def plans(self) -> list[PlanSummaryType]:
        with db_session() as session:
            user = _get_default_user(session)
            rows = session.scalars(
                select(Plan)
                .where(Plan.user_id == user.id)
                .order_by(Plan.is_active.desc(), Plan.created_at.desc(), Plan.id.desc())
            ).all()
            return [_plan_summary_type(session, plan) for plan in rows]

    @strawberry.field
    def strava_connection(self) -> StravaConnectionType:
        with db_session() as session:
            user = _get_default_user(session)
            row = _get_oauth_connection(session, user.id, OAuthProvider.STRAVA)
            pref = session.scalar(select(UserPreference).where(UserPreference.user_id == user.id))
            return StravaConnectionType(
                configured=_is_strava_available(),
                connected=row is not None,
                athlete_id=row.provider_user_id if row else None,
                athlete_username=row.provider_username if row else None,
                scope=row.scope if row else None,
                expires_at=row.expires_at if row else None,
                auto_send_on_finish=bool(pref and pref.strava_auto_send_on_finish),
            )

    @strawberry.field
    def dashboard(self) -> DashboardType:
        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)

            baseline_rows = session.scalars(
                select(ExerciseBaseline)
                .where(ExerciseBaseline.user_id == user.id)
                .order_by(ExerciseBaseline.exercise_id.asc())
            ).all()
            baselines: list[BaselineType] = []
            for b in baseline_rows:
                exercise = session.get(Exercise, b.exercise_id)
                baselines.append(
                    BaselineType(
                        exercise_id=b.exercise_id,
                        exercise_name=exercise.name if exercise else f"Exercise {b.exercise_id}",
                        baseline_1rm_kg=b.baseline_1rm_kg,
                    )
                )

            if not ctx:
                return DashboardType(status=None, baselines=baselines, reset_baselines=[])

            workouts = _get_workouts_in_plan(session, ctx.plan.id)

            reset_exercise_ids: set[int] = set()
            for workout in workouts:
                templates = _get_plan_templates_for_workout(session, workout.id)
                for t in templates:
                    reset_exercise_ids.add(t.exercise_id)

            reset_baselines: list[BaselineType] = []
            for exercise_id in sorted(reset_exercise_ids):
                run_baseline = _get_plan_run_baseline(session, ctx.run.id, exercise_id)
                baseline_value = run_baseline.baseline_1rm_kg if run_baseline else None
                if baseline_value is None:
                    baseline = _get_baseline(session, user.id, exercise_id)
                    baseline_value = baseline.baseline_1rm_kg if baseline else None
                if baseline_value is None:
                    continue
                exercise = session.get(Exercise, exercise_id)
                reset_baselines.append(
                    BaselineType(
                        exercise_id=exercise_id,
                        exercise_name=exercise.name if exercise else f"Exercise {exercise_id}",
                        baseline_1rm_kg=baseline_value,
                    )
                )

            reset_baselines.sort(key=lambda b: b.exercise_name.lower())
            workout_index = min(ctx.run.current_workout_index, max(len(workouts) - 1, 0))

            last_workout = session.scalar(
                select(WorkoutSession)
                .where(
                    and_(
                        WorkoutSession.user_id == user.id,
                        WorkoutSession.status == WorkoutSessionStatus.COMPLETED,
                    )
                )
                .order_by(WorkoutSession.finished_at.desc())
            )

            needs_reset_rows = session.scalars(
                select(RunExerciseState).where(
                    and_(
                        RunExerciseState.plan_run_id == ctx.run.id,
                        RunExerciseState.needs_new_1rm.is_(True),
                    )
                )
            ).all()
            needs_reset_names: list[str] = []
            for row in needs_reset_rows:
                exercise = session.get(Exercise, row.exercise_id)
                exercise_name = exercise.name if exercise else f"Exercise {row.exercise_id}"
                needs_reset_names.append(_exercise_label(exercise_name, row.tier))

            status = CurrentStatusType(
                plan_run_id=ctx.run.id,
                plan_name=ctx.plan.name,
                week=ctx.run.current_week,
                workout_index=workout_index,
                last_workout_at=last_workout.finished_at if last_workout else None,
                days_since_last_workout=_days_since(last_workout.finished_at if last_workout else None),
                needs_new_1rm_exercises=needs_reset_names,
            )
            return DashboardType(status=status, baselines=baselines, reset_baselines=reset_baselines)

    @strawberry.field
    def active_workout_session(self) -> WorkoutSessionType | None:
        with db_session() as session:
            user = _get_default_user(session)
            ws = session.scalar(
                select(WorkoutSession)
                .where(
                    and_(
                        WorkoutSession.user_id == user.id,
                        WorkoutSession.status == WorkoutSessionStatus.IN_PROGRESS,
                    )
                )
                .order_by(WorkoutSession.started_at.desc())
            )
            if not ws:
                return None
            return _build_session_type(session, ws)

    @strawberry.field
    def session_heart_rate_samples(
        self,
        session_id: int,
        limit: int = 1200,
    ) -> list[HeartRateSampleType]:
        with db_session() as session:
            user = _get_default_user(session)
            workout_session = session.get(WorkoutSession, session_id)
            if not workout_session or workout_session.user_id != user.id:
                return []

            safe_limit = max(1, min(limit, 5000))
            rows = session.scalars(
                select(HeartRateSample)
                .where(HeartRateSample.session_id == session_id)
                .order_by(HeartRateSample.recorded_at.asc(), HeartRateSample.id.asc())
                .limit(safe_limit)
            ).all()

            return [
                HeartRateSampleType(
                    id=row.id,
                    session_id=row.session_id,
                    recorded_at=row.recorded_at,
                    bpm=row.bpm,
                    source=row.source,
                )
                for row in rows
            ]

    @strawberry.field
    def workout_history(self, limit: int = 20, unit: str = "lb") -> list[WorkoutHistoryItemType]:
        with db_session() as session:
            user = _get_default_user(session)
            analysis = rec.build_analysis(session, user.id, unit=rec.normalize_unit(unit))
            achievements_by_session: dict[int, list[AchievementType]] = defaultdict(list)
            for achievement in analysis.achievements:
                achievements_by_session[achievement.session_id].append(
                    _to_achievement_type(achievement)
                )
            sessions = session.scalars(
                select(WorkoutSession)
                .where(
                    and_(
                        WorkoutSession.user_id == user.id,
                        WorkoutSession.status == WorkoutSessionStatus.COMPLETED,
                    )
                )
                .order_by(WorkoutSession.finished_at.desc())
                .limit(limit)
            ).all()

            records_by_session = _personal_records_from_analysis(
                analysis, {s.id for s in sessions}
            )
            out: list[WorkoutHistoryItemType] = []
            for s in sessions:
                workout = _get_optional(session, PlanWorkout, s.plan_workout_id)
                entry_rows = session.scalars(
                    select(SessionExerciseEntry).where(SessionExerciseEntry.session_id == s.id)
                ).all()
                set_rows = session.scalars(
                    select(SessionSet)
                    .join(SessionExerciseEntry, SessionExerciseEntry.id == SessionSet.entry_id)
                    .where(SessionExerciseEntry.session_id == s.id)
                ).all()
                completed_rows = [x for x in set_rows if x.completed]
                # Same computation as records (per-hand dumbbell weights count twice).
                total_volume_kg = analysis.session_volume_kg.get(s.id, 0.0)
                total_set_duration_seconds = sum(int(x.duration_seconds or 0) for x in completed_rows)
                total_duration_seconds = None
                if s.finished_at is not None and s.started_at is not None:
                    total_duration_seconds = max(0, int((s.finished_at - s.started_at).total_seconds()))

                exercise_items: list[WorkoutHistoryExerciseType] = []
                for entry in entry_rows:
                    entry_sets = [row for row in completed_rows if row.entry_id == entry.id]
                    if not entry_sets:
                        continue
                    exercise = session.get(Exercise, entry.exercise_id)
                    total_reps = sum(int(row.reps_completed or 0) for row in entry_sets)
                    top_weight_kg = max((row.weight_kg or entry.planned_weight_kg) for row in entry_sets)
                    ex_stats = analysis.exercises.get(entry.exercise_id)
                    per_hand = bool(ex_stats and ex_stats.info.weight_per_hand)
                    entry_volume_kg = sum(
                        (row.weight_kg if row.weight_kg is not None else entry.planned_weight_kg)
                        * float(row.reps_completed or 0)
                        for row in entry_sets
                    ) * (2 if per_hand else 1)
                    exercise_items.append(
                        WorkoutHistoryExerciseType(
                            exercise_id=entry.exercise_id,
                            exercise_name=exercise.name if exercise else f"Exercise {entry.exercise_id}",
                            completed_sets=len(entry_sets),
                            total_reps=total_reps,
                            top_weight_kg=round(float(top_weight_kg), 2),
                            weight_per_hand=per_hand,
                            volume_kg=round(entry_volume_kg, 2),
                        )
                    )

                hr_count, hr_avg, hr_max = _session_heart_rate_stats(session, s.id)

                export_row = session.scalar(
                    select(WorkoutExport)
                    .where(
                        and_(
                            WorkoutExport.session_id == s.id,
                            WorkoutExport.provider == OAuthProvider.STRAVA,
                        )
                    )
                    .order_by(WorkoutExport.id.desc())
                )

                out.append(
                    WorkoutHistoryItemType(
                        session_id=s.id,
                        plan_run_id=s.plan_run_id,
                        finished_at=s.finished_at,
                        plan_workout_name=_session_display_name(session, s),
                        workout_sequence_index=workout.sequence_index if workout else None,
                        total_sets=len(set_rows),
                        completed_sets=len(completed_rows),
                        total_volume_kg=round(total_volume_kg, 2),
                        total_duration_seconds=total_duration_seconds,
                        total_set_duration_seconds=total_set_duration_seconds,
                        heart_rate_sample_count=hr_count,
                        avg_heart_rate_bpm=hr_avg,
                        max_heart_rate_bpm=hr_max,
                        strava_export_status=(
                            _map_export_status(export_row.status) if export_row else None
                        ),
                        strava_activity_id=export_row.remote_activity_id if export_row else None,
                        strava_activity_url=export_row.remote_activity_url if export_row else None,
                        exercises=exercise_items,
                        personal_records=records_by_session.get(s.id, []),
                        achievements=achievements_by_session.get(s.id, []),
                    )
                )

            return out

    @strawberry.field
    def progress_overview(self, unit: str = "lb", recent_limit: int = 40) -> ProgressOverviewType:
        with db_session() as session:
            user = _get_default_user(session)
            analysis = rec.build_analysis(session, user.id, unit=rec.normalize_unit(unit))

            exercise_records = [
                _to_exercise_record_type(st)
                for st in analysis.exercises.values()
                if st.heaviest is not None
            ]
            exercise_records.sort(
                key=lambda r: (-(r.workout_count), r.exercise_name.lower())
            )

            cutoff = _now_utc() - timedelta(days=30)
            recent_count = sum(1 for a in analysis.achievements if a.achieved_at >= cutoff)
            limit = max(1, min(recent_limit, 500))
            recent = [_to_achievement_type(a) for a in reversed(analysis.achievements)][:limit]

            best = analysis.best_workout
            stats = ProgressStatsType(
                total_workouts=analysis.total_sessions,
                total_sets=analysis.total_sets,
                total_reps=analysis.total_reps,
                lifetime_volume_kg=round(analysis.lifetime_volume_kg, 2),
                best_workout_volume_kg=round(best.volume_kg, 2) if best else None,
                best_workout_session_id=best.session_id if best else None,
                best_workout_at=best.achieved_at if best else None,
                best_workout_name=best.name if best else None,
                achievements_last_30_days=recent_count,
            )

            return ProgressOverviewType(
                unit=analysis.unit,
                stats=stats,
                exercise_records=exercise_records,
                goals=[_to_goal_type(g) for g in analysis.goals],
                recent_achievements=recent,
            )

    @strawberry.field
    def session_recap(self, session_id: int, unit: str = "lb") -> SessionRecapType | None:
        """Achievements for one workout. Works mid-workout too (for live PR notifications)."""
        with db_session() as session:
            user = _get_default_user(session)
            ws = session.get(WorkoutSession, session_id)
            if not ws or ws.user_id != user.id:
                return None

            analysis = rec.build_analysis(
                session,
                user.id,
                unit=rec.normalize_unit(unit),
                include_session_id=ws.id if ws.status == WorkoutSessionStatus.IN_PROGRESS else None,
            )

            set_rows = session.execute(
                select(SessionExerciseEntry.exercise_id, SessionSet.reps_completed)
                .join(SessionExerciseEntry, SessionExerciseEntry.id == SessionSet.entry_id)
                .where(
                    and_(
                        SessionExerciseEntry.session_id == ws.id,
                        SessionSet.completed.is_(True),
                    )
                )
            ).all()
            exercise_ids = {
                row[0]
                for row in session.execute(
                    select(SessionExerciseEntry.exercise_id).where(
                        SessionExerciseEntry.session_id == ws.id
                    )
                ).all()
            }

            return SessionRecapType(
                session_id=ws.id,
                status=_map_status(ws.status),
                finished_at=ws.finished_at,
                workout_name=_session_display_name(session, ws),
                total_volume_kg=round(analysis.session_volume_kg.get(ws.id, 0.0), 2),
                completed_sets=len(set_rows),
                total_reps=sum(int(r[1] or 0) for r in set_rows),
                achievements=[
                    _to_achievement_type(a) for a in analysis.achievements_for_session(ws.id)
                ],
                next_goals=_next_goals_for_exercises(analysis, exercise_ids),
            )

    @strawberry.field
    def exercise_progress(self, exercise_id: int, limit: int = 50) -> list[ExerciseProgressPointType]:
        with db_session() as session:
            user = _get_default_user(session)
            rows = session.execute(
                select(SessionSet, WorkoutSession)
                .join(SessionExerciseEntry, SessionExerciseEntry.id == SessionSet.entry_id)
                .join(WorkoutSession, WorkoutSession.id == SessionExerciseEntry.session_id)
                .where(
                    and_(
                        WorkoutSession.user_id == user.id,
                        SessionExerciseEntry.exercise_id == exercise_id,
                        SessionSet.completed.is_(True),
                        WorkoutSession.status == WorkoutSessionStatus.COMPLETED,
                    )
                )
                .order_by(WorkoutSession.finished_at.asc())
            ).all()

            grouped: dict[datetime, list[SessionSet]] = defaultdict(list)
            for set_row, workout in rows:
                when = workout.finished_at or workout.started_at
                grouped[when].append(set_row)

            points: list[ExerciseProgressPointType] = []
            for when, sets in grouped.items():
                top = max((s.weight_kg or 0.0) for s in sets)
                best_est_1rm = max(
                    ((s.weight_kg or 0.0) * (1.0 + ((s.reps_completed or 0) / 30.0))) for s in sets
                )
                points.append(
                    ExerciseProgressPointType(
                        date=when,
                        top_weight_kg=round(top, 2),
                        estimated_1rm_kg=round(best_est_1rm, 2),
                    )
                )

            return points[-limit:]


def _client_key(info: Info) -> str:
    request = info.context.get("request") if isinstance(info.context, dict) else None
    return request.client.host if request is not None and request.client else "unknown"


def _is_https(request) -> bool:
    if request is None:
        return False
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"


@strawberry.type
class Mutation:
    @strawberry.mutation
    def login(self, info: Info, username: str, password: str) -> LoginResult:
        key = _client_key(info)
        wait = auth.login_throttle.retry_after(key)
        if wait:
            minutes = max(1, (wait + 59) // 60)
            return LoginResult(ok=False, message=f"Too many failed attempts. Try again in {minutes} min.")

        with db_session() as session:
            user = auth.authenticate(session, username, password)
            if user is None:
                auth.login_throttle.record_failure(key)
                return LoginResult(ok=False, message="Incorrect username or password")
            auth.login_throttle.reset(key)

            ctx = info.context if isinstance(info.context, dict) else {}
            request = ctx.get("request")
            user_agent = request.headers.get("user-agent") if request is not None else None
            token = auth.create_session(session, user, user_agent)
            session.commit()

            response = ctx.get("response")
            if response is not None:
                response.set_cookie(
                    auth.SESSION_COOKIE,
                    token,
                    max_age=auth.COOKIE_MAX_AGE_SECONDS,
                    httponly=True,
                    samesite="lax",
                    secure=_is_https(request),
                    path="/",
                )
            return LoginResult(ok=True, message="Signed in", token=token, username=user.name)

    @strawberry.mutation
    def logout(self, info: Info) -> MutationResult:
        ctx = info.context if isinstance(info.context, dict) else {}
        with db_session() as session:
            auth.revoke_session(session, ctx.get("session_token"))
            session.commit()
        response = ctx.get("response")
        if response is not None:
            response.delete_cookie(auth.SESSION_COOKIE, path="/")
        return MutationResult(ok=True, message="Signed out")

    @strawberry.mutation
    def append_heart_rate_samples(
        self,
        session_id: int,
        samples: list[HeartRateSampleInput],
    ) -> HeartRateIngestResult:
        if not samples:
            return HeartRateIngestResult(ok=True, message="No samples provided", inserted_count=0)
        if len(samples) > 5000:
            return HeartRateIngestResult(
                ok=False,
                message="Too many samples in one request (max 5000)",
                inserted_count=0,
            )

        with db_session() as session:
            user = _get_default_user(session)
            workout_session = session.get(WorkoutSession, session_id)
            if not workout_session or workout_session.user_id != user.id:
                return HeartRateIngestResult(
                    ok=False,
                    message="Workout session not found",
                    inserted_count=0,
                )
            if workout_session.status == WorkoutSessionStatus.CANCELLED:
                return HeartRateIngestResult(
                    ok=False,
                    message="Cannot attach heart-rate samples to cancelled workout",
                    inserted_count=0,
                )

            try:
                inserted_count = _insert_heart_rate_samples(session, workout_session.id, samples)
            except ValueError as exc:
                return HeartRateIngestResult(ok=False, message=str(exc), inserted_count=0)

            session.commit()
            return HeartRateIngestResult(
                ok=True,
                message="Heart-rate samples saved",
                inserted_count=inserted_count,
            )

    @strawberry.mutation
    def start_strava_auth(self) -> StravaAuthStartType:
        if not _is_strava_available():
            return StravaAuthStartType(
                ok=False,
                auth_url="",
                message="Strava is not configured on the server",
            )

        with db_session() as session:
            user = _get_default_user(session)
            state = _create_oauth_state(session, user.id, OAuthProvider.STRAVA)

            if STRAVA_DEV_FAKE_CONNECT:
                redirect_uri = STRAVA_REDIRECT_URI or "http://127.0.0.1:5173/settings"
                auth_url = _append_query_params(
                    redirect_uri,
                    {
                        "code": "dev-mock-code",
                        "state": state,
                        "scope": STRAVA_SCOPES,
                    },
                )
            else:
                try:
                    auth_url = build_authorize_url(state)
                except StravaError as exc:
                    return StravaAuthStartType(ok=False, auth_url="", message=str(exc))

            session.commit()
            return StravaAuthStartType(ok=True, auth_url=auth_url, message="Open URL to connect Strava")

    @strawberry.mutation
    def connect_strava(self, code: str, state: str) -> MutationResult:
        if not _is_strava_available():
            return MutationResult(ok=False, message="Strava is not configured on the server")

        clean_code = code.strip()
        clean_state = state.strip()
        if not clean_code or not clean_state:
            return MutationResult(ok=False, message="Missing OAuth code/state")

        with db_session() as session:
            user = _get_default_user(session)
            valid_state = session.scalar(
                select(OAuthState).where(
                    and_(
                        OAuthState.user_id == user.id,
                        OAuthState.provider == OAuthProvider.STRAVA,
                        OAuthState.state == clean_state,
                        OAuthState.consumed_at.is_(None),
                        OAuthState.expires_at >= _now_utc(),
                    )
                )
            )
            if not valid_state:
                return MutationResult(ok=False, message="Invalid or expired Strava OAuth state")

            try:
                if STRAVA_DEV_FAKE_CONNECT and clean_code.startswith("dev-mock"):
                    payload = _build_fake_strava_token_payload(clean_code)
                else:
                    payload = exchange_code_for_token(clean_code)

                _upsert_oauth_connection_from_token_payload(
                    session,
                    user_id=user.id,
                    provider=OAuthProvider.STRAVA,
                    payload=payload,
                )
            except (StravaError, ValueError) as exc:
                return MutationResult(ok=False, message=f"Strava connect failed: {exc}")

            valid_state.consumed_at = _now_utc()
            session.commit()
            return MutationResult(ok=True, message="Connected Strava")

    @strawberry.mutation
    def disconnect_strava(self) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            connection = _get_oauth_connection(session, user.id, OAuthProvider.STRAVA)
            if not connection:
                return MutationResult(ok=True, message="Strava already disconnected")

            try:
                deauthorize(connection.access_token)
            except StravaError:
                pass

            session.execute(delete(OAuthConnection).where(OAuthConnection.id == connection.id))
            session.commit()
            return MutationResult(ok=True, message="Disconnected Strava")

    @strawberry.mutation
    def set_strava_auto_send_on_finish(self, enabled: bool) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            pref = _get_or_create_user_preference(session, user.id)
            pref.strava_auto_send_on_finish = enabled
            session.commit()
            return MutationResult(
                ok=True,
                message=(
                    "Strava auto-send enabled"
                    if enabled
                    else "Strava auto-send disabled"
                ),
            )

    @strawberry.mutation
    def send_workout_to_strava(self, session_id: int) -> StravaSendResult:
        with db_session() as session:
            user = _get_default_user(session)
            workout_session = session.get(WorkoutSession, session_id)
            if not workout_session or workout_session.user_id != user.id:
                return StravaSendResult(
                    ok=False,
                    message="Workout session not found",
                    activity_id=None,
                    activity_url=None,
                )

            return _send_workout_to_strava_with_session(
                session,
                user_id=user.id,
                workout_session=workout_session,
            )

    @strawberry.mutation
    def link_exercise_to_catalog(
        self,
        exercise_id: int,
        catalog_item_id: int | None,
    ) -> MutationResult:
        with db_session() as session:
            exercise = session.get(Exercise, exercise_id)
            if not exercise:
                return MutationResult(ok=False, message="exercise_id not found")

            if catalog_item_id is None:
                exercise.catalog_item_id = None
                session.commit()
                return MutationResult(ok=True, message=f"Unlinked catalog item from {exercise.name}")

            catalog_item = session.get(ExerciseCatalogItem, catalog_item_id)
            if not catalog_item or not catalog_item.is_active:
                return MutationResult(ok=False, message="catalog_item_id not found or inactive")

            exercise.catalog_item_id = catalog_item.id
            session.commit()
            return MutationResult(ok=True, message=f"Linked {exercise.name} to {catalog_item.canonical_name}")

    @strawberry.mutation
    def seed_plan(
        self,
        plan_name: str,
        total_weeks: int | None,
        workouts: list[SeedPlanWorkoutInput],
        exercises: list[SeedExerciseInput],
        days_per_week: int | None = None,
        activate: bool = True,
    ) -> SeedResult:
        with db_session() as session:
            user = _get_default_user(session)

            if activate and _in_progress_session_plan(session, user.id) is not None:
                raise ValueError(
                    "Finish the in-progress workout before creating a new active plan, "
                    "or create this plan as inactive."
                )

            by_name: dict[str, Exercise] = {}
            baseline_by_name: dict[str, float] = {}

            for ex in exercises:
                key = _exercise_name_key(ex.name)
                if key in baseline_by_name and baseline_by_name[key] != ex.baseline_1rm_kg:
                    raise ValueError(
                        f"exercise '{ex.name.strip()}' has conflicting baseline_1rm_kg values"
                    )

                baseline_by_name[key] = ex.baseline_1rm_kg
                exercise = _get_or_create_exercise_by_name(session, ex.name)
                by_name[key] = exercise

                baseline = _get_baseline(session, user.id, exercise.id)
                if baseline:
                    baseline.baseline_1rm_kg = ex.baseline_1rm_kg
                else:
                    session.add(
                        ExerciseBaseline(
                            user_id=user.id,
                            exercise_id=exercise.id,
                            baseline_1rm_kg=ex.baseline_1rm_kg,
                        )
                    )

            if days_per_week is not None and days_per_week <= 0:
                raise ValueError("days_per_week must be > 0")

            if days_per_week is None:
                days_per_week = len(workouts) if workouts else 1

            if len(workouts) > days_per_week:
                raise ValueError("days_per_week cannot be smaller than number of workouts provided")

            sequence_indexes = [w.sequence_index for w in workouts]
            if len(set(sequence_indexes)) != len(sequence_indexes):
                raise ValueError("workout sequence_index values must be unique")

            if any(idx < 0 for idx in sequence_indexes):
                raise ValueError("workout sequence_index must be >= 0")

            if any(idx >= days_per_week for idx in sequence_indexes):
                raise ValueError("workout sequence_index must be < days_per_week")

            if activate:
                session.execute(
                    update(Plan)
                    .where(and_(Plan.user_id == user.id, Plan.is_active.is_(True)))
                    .values(is_active=False)
                )

            plan = Plan(user_id=user.id, name=plan_name, total_weeks=total_weeks, is_active=activate)
            session.add(plan)
            session.flush()

            workout_by_index = {w.sequence_index: w for w in workouts}
            used_exercise_ids: set[int] = set()

            for index in range(days_per_week):
                w = workout_by_index.get(index)
                name = w.name if w and w.name.strip() else f"Day {index + 1}"
                pw = PlanWorkout(plan_id=plan.id, name=name, sequence_index=index)
                session.add(pw)
                session.flush()

                if not w:
                    continue

                for wex in w.exercises:
                    key = _exercise_name_key(wex.exercise_name)
                    ex_model = by_name.get(key)
                    if not ex_model:
                        ex_model = _get_or_create_exercise_by_name(session, wex.exercise_name)
                        by_name[key] = ex_model

                    protocol = ProgressionProtocol(wex.progression_protocol.value)
                    tier = ExerciseTier(wex.tier.value) if wex.tier else _protocol_default_tier(protocol)
                    amrap_last_set = (
                        _protocol_default_amrap(protocol)
                        if wex.amrap_last_set is None
                        else wex.amrap_last_set
                    )
                    training_max_ratio = (
                        _protocol_default_ratio(protocol)
                        if wex.training_max_ratio is None
                        else wex.training_max_ratio
                    )
                    weight_increment_kg = (
                        DEFAULT_WEIGHT_INCREMENT_KG
                        if wex.weight_increment_kg is None
                        else wex.weight_increment_kg
                    )
                    if weight_increment_kg <= 0:
                        raise ValueError("weight_increment_kg must be > 0")

                    target_weight_kg = wex.target_weight_kg
                    if protocol in (ProgressionProtocol.GZCLP_T1, ProgressionProtocol.GZCLP_T2):
                        baseline_1rm = baseline_by_name.get(key)
                        if baseline_1rm is None:
                            existing_baseline = _get_baseline(session, user.id, ex_model.id)
                            baseline_1rm = existing_baseline.baseline_1rm_kg if existing_baseline else None
                        if baseline_1rm is None:
                            raise ValueError(
                                f"baseline_1rm_kg required for {wex.exercise_name} when using {protocol.value}"
                            )
                        target_weight_kg = max(0.0, baseline_1rm * training_max_ratio)

                    target_weight_kg = _round_to_increment(target_weight_kg, weight_increment_kg)

                    session.add(
                        PlanWorkoutExercise(
                            plan_workout_id=pw.id,
                            exercise_id=ex_model.id,
                            sets=wex.sets,
                            reps=wex.reps,
                            target_weight_kg=target_weight_kg,
                            progression_type=ProgressionType(wex.progression_type.value),
                            progression_protocol=protocol,
                            tier=tier,
                            progression_value=wex.progression_value,
                            training_max_ratio=training_max_ratio,
                            amrap_last_set=amrap_last_set,
                            progression_meta={"weight_increment_kg": weight_increment_kg},
                        )
                    )
                    if wex.equipment is not None:
                        rec.set_exercise_equipment(
                            session, user.id, ex_model.id, EquipmentType(wex.equipment.value)
                        )
                    used_exercise_ids.add(ex_model.id)

            run = _start_plan_run(session, user.id, plan.id)
            session.commit()

            return SeedResult(ok=True, plan_id=plan.id, plan_run_id=run.id)

    @strawberry.mutation
    def set_active_plan(self, plan_id: int) -> MutationResult:
        """Mark a plan as the single active plan; all other plans become inactive.

        Progress is kept per plan: switching back to a plan resumes its existing run. If the
        plan has no active run (never started or completed), a fresh run is started.
        """
        with db_session() as session:
            user = _get_default_user(session)
            plan = _get_user_plan(session, user.id, plan_id)
            if not plan:
                return MutationResult(ok=False, message="Plan not found")

            in_progress_plan = _in_progress_session_plan(session, user.id)
            if in_progress_plan is not None and in_progress_plan.id != plan.id:
                return MutationResult(
                    ok=False,
                    message=f"Finish the in-progress workout for '{in_progress_plan.name}' before switching plans",
                )

            run = _latest_active_run(session, plan.id)
            if plan.is_active and run is not None:
                return MutationResult(ok=True, message=f"'{plan.name}' is already active")

            session.execute(
                update(Plan)
                .where(and_(Plan.user_id == user.id, Plan.id != plan.id, Plan.is_active.is_(True)))
                .values(is_active=False)
            )
            plan.is_active = True

            restarted = run is None
            if restarted:
                _start_plan_run(session, user.id, plan.id)

            session.commit()
            suffix = " (started from week 1)" if restarted else ""
            return MutationResult(ok=True, message=f"'{plan.name}' is now the active plan{suffix}")

    @strawberry.mutation
    def deactivate_plan(self, plan_id: int) -> MutationResult:
        """Mark a plan inactive. Its progress is kept and resumes if it is reactivated."""
        with db_session() as session:
            user = _get_default_user(session)
            plan = _get_user_plan(session, user.id, plan_id)
            if not plan:
                return MutationResult(ok=False, message="Plan not found")
            if not plan.is_active:
                return MutationResult(ok=True, message=f"'{plan.name}' is already inactive")

            in_progress_plan = _in_progress_session_plan(session, user.id)
            if in_progress_plan is not None and in_progress_plan.id == plan.id:
                return MutationResult(
                    ok=False,
                    message="Finish the in-progress workout before deactivating this plan",
                )

            plan.is_active = False
            session.commit()
            return MutationResult(ok=True, message=f"'{plan.name}' is now inactive")

    @strawberry.mutation
    def delete_plan(self, plan_id: int) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            plan = _get_user_plan(session, user.id, plan_id)
            if not plan:
                return MutationResult(ok=False, message="Plan not found")

            in_progress_plan = _in_progress_session_plan(session, user.id)
            if in_progress_plan is not None and in_progress_plan.id == plan.id:
                return MutationResult(
                    ok=False,
                    message="Finish the in-progress workout before deleting this plan",
                )

            name = plan.name
            _delete_plan_cascade(session, plan)
            session.commit()
            return MutationResult(ok=True, message=f"Deleted plan '{name}'")

    @strawberry.mutation
    def add_exercise_to_active_plan(self, input: AddExerciseToActivePlanInput) -> MutationResult:
        if input.sets <= 0 or input.reps <= 0:
            return MutationResult(ok=False, message="sets and reps must be > 0")
        if input.target_weight_kg < 0 or input.progression_value < 0:
            return MutationResult(ok=False, message="weights/progression must be >= 0")

        protocol = ProgressionProtocol(input.progression_protocol.value)
        requires_baseline = protocol in (ProgressionProtocol.GZCLP_T1, ProgressionProtocol.GZCLP_T2)
        if requires_baseline and (input.baseline_1rm_kg is None or input.baseline_1rm_kg <= 0):
            return MutationResult(ok=False, message="baseline_1rm_kg must be > 0 for GZCLP T1/T2")
        if input.baseline_1rm_kg is not None and input.baseline_1rm_kg <= 0:
            return MutationResult(ok=False, message="baseline_1rm_kg must be > 0")

        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return MutationResult(ok=False, message="No active plan. Create one first.")

            workout = session.scalar(
                select(PlanWorkout).where(
                    and_(
                        PlanWorkout.plan_id == ctx.plan.id,
                        PlanWorkout.sequence_index == input.workout_sequence_index,
                    )
                )
            )
            if not workout:
                return MutationResult(
                    ok=False,
                    message=f"Workout with sequence index {input.workout_sequence_index} not found in active plan",
                )

            tier = ExerciseTier(input.tier.value) if input.tier else _protocol_default_tier(protocol)
            amrap_last_set = (
                _protocol_default_amrap(protocol)
                if input.amrap_last_set is None
                else input.amrap_last_set
            )
            training_max_ratio = (
                _protocol_default_ratio(protocol)
                if input.training_max_ratio is None
                else input.training_max_ratio
            )
            weight_increment_kg = (
                DEFAULT_WEIGHT_INCREMENT_KG
                if input.weight_increment_kg is None
                else input.weight_increment_kg
            )
            if weight_increment_kg <= 0:
                return MutationResult(ok=False, message="weight_increment_kg must be > 0")

            exercise = _get_or_create_exercise_by_name(session, input.exercise_name)
            if input.equipment is not None:
                rec.set_exercise_equipment(
                    session, user.id, exercise.id, EquipmentType(input.equipment.value)
                )

            baseline = _get_baseline(session, user.id, exercise.id)
            if input.baseline_1rm_kg is not None:
                if baseline:
                    baseline.baseline_1rm_kg = input.baseline_1rm_kg
                else:
                    baseline = ExerciseBaseline(
                        user_id=user.id,
                        exercise_id=exercise.id,
                        baseline_1rm_kg=input.baseline_1rm_kg,
                    )
                    session.add(baseline)

            target_weight_kg = input.target_weight_kg
            if requires_baseline:
                baseline_value = float(input.baseline_1rm_kg or 0)
                target_weight_kg = max(0.0, baseline_value * training_max_ratio)
            target_weight_kg = _round_to_increment(target_weight_kg, weight_increment_kg)

            session.add(
                PlanWorkoutExercise(
                    plan_workout_id=workout.id,
                    exercise_id=exercise.id,
                    sets=input.sets,
                    reps=input.reps,
                    target_weight_kg=target_weight_kg,
                    progression_type=ProgressionType(input.progression_type.value),
                    progression_protocol=protocol,
                    tier=tier,
                    progression_value=input.progression_value,
                    training_max_ratio=training_max_ratio,
                    amrap_last_set=amrap_last_set,
                    progression_meta={"weight_increment_kg": weight_increment_kg},
                )
            )

            _get_or_create_run_state(
                session,
                plan_run_id=ctx.run.id,
                exercise_id=exercise.id,
                tier=tier,
                default_weight=target_weight_kg,
            )

            if not _get_plan_run_baseline(session, ctx.run.id, exercise.id):
                baseline_value = baseline.baseline_1rm_kg if baseline else None
                if baseline_value is not None:
                    _upsert_plan_run_baseline(
                        session,
                        plan_run_id=ctx.run.id,
                        exercise_id=exercise.id,
                        baseline_1rm_kg=baseline_value,
                    )

            session.commit()
            return MutationResult(ok=True, message=f"Added {exercise.name} to workout '{workout.name}'")

    @strawberry.mutation
    def add_day_to_active_plan(self, day_name: str | None = None) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return MutationResult(ok=False, message="No active plan. Create one first.")

            workouts = _get_workouts_in_plan(session, ctx.plan.id)
            next_index = len(workouts)
            name = day_name.strip() if day_name and day_name.strip() else f"Day {next_index + 1}"

            session.add(PlanWorkout(plan_id=ctx.plan.id, name=name, sequence_index=next_index))
            session.commit()
            return MutationResult(ok=True, message=f"Added {name}")

    @strawberry.mutation
    def remove_day_from_active_plan(self, sequence_index: int) -> MutationResult:
        if sequence_index < 0:
            return MutationResult(ok=False, message="sequence_index must be >= 0")

        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return MutationResult(ok=False, message="No active plan. Create one first.")

            workouts = _get_workouts_in_plan(session, ctx.plan.id)
            if len(workouts) <= 1:
                return MutationResult(ok=False, message="Plan must keep at least one day")

            workout = session.scalar(
                select(PlanWorkout).where(
                    and_(
                        PlanWorkout.plan_id == ctx.plan.id,
                        PlanWorkout.sequence_index == sequence_index,
                    )
                )
            )
            if not workout:
                return MutationResult(ok=False, message=f"Day {sequence_index} not found")

            has_exercises = session.scalar(
                select(PlanWorkoutExercise.id).where(PlanWorkoutExercise.plan_workout_id == workout.id)
            )
            if has_exercises:
                return MutationResult(
                    ok=False,
                    message="Day has exercises. Move them to another day before removing this day.",
                )

            removed_name = workout.name
            session.execute(delete(PlanWorkout).where(PlanWorkout.id == workout.id))

            remaining = session.scalars(
                select(PlanWorkout)
                .where(
                    and_(
                        PlanWorkout.plan_id == ctx.plan.id,
                        PlanWorkout.sequence_index > sequence_index,
                    )
                )
                .order_by(PlanWorkout.sequence_index.asc())
            ).all()
            for row in remaining:
                row.sequence_index -= 1

            run = ctx.run
            if run.current_workout_index > sequence_index:
                run.current_workout_index -= 1
            elif run.current_workout_index == sequence_index:
                run.current_workout_index = max(0, run.current_workout_index - 1)

            session.commit()
            return MutationResult(ok=True, message=f"Removed {removed_name}")

    @strawberry.mutation
    def move_exercise_to_day(
        self,
        plan_exercise_id: int,
        target_workout_sequence_index: int,
    ) -> MutationResult:
        if target_workout_sequence_index < 0:
            return MutationResult(ok=False, message="target_workout_sequence_index must be >= 0")

        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return MutationResult(ok=False, message="No active plan. Create one first.")

            row = session.get(PlanWorkoutExercise, plan_exercise_id)
            if not row:
                return MutationResult(ok=False, message="plan_exercise_id not found")

            source_workout = session.get(PlanWorkout, row.plan_workout_id)
            if not source_workout or source_workout.plan_id != ctx.plan.id:
                return MutationResult(ok=False, message="Exercise does not belong to active plan")

            target_workout = session.scalar(
                select(PlanWorkout).where(
                    and_(
                        PlanWorkout.plan_id == ctx.plan.id,
                        PlanWorkout.sequence_index == target_workout_sequence_index,
                    )
                )
            )
            if not target_workout:
                return MutationResult(
                    ok=False,
                    message=f"Target day {target_workout_sequence_index} not found",
                )

            if target_workout.id == source_workout.id:
                return MutationResult(ok=True, message="Exercise already on selected day")

            row.plan_workout_id = target_workout.id
            session.commit()
            return MutationResult(
                ok=True,
                message=f"Moved exercise to {target_workout.name}",
            )

    @strawberry.mutation
    def remove_exercise_from_active_plan(self, plan_exercise_id: int) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return MutationResult(ok=False, message="No active plan. Create one first.")

            row = session.get(PlanWorkoutExercise, plan_exercise_id)
            if not row:
                return MutationResult(ok=False, message="plan_exercise_id not found")

            workout = session.get(PlanWorkout, row.plan_workout_id)
            if not workout or workout.plan_id != ctx.plan.id:
                return MutationResult(ok=False, message="Exercise does not belong to active plan")

            exercise = session.get(Exercise, row.exercise_id)
            exercise_name = exercise.name if exercise else f"Exercise {row.exercise_id}"

            same_tier_filter = (
                PlanWorkoutExercise.tier.is_(None)
                if row.tier is None
                else PlanWorkoutExercise.tier == row.tier
            )
            state_tier_filter = (
                RunExerciseState.tier.is_(None)
                if row.tier is None
                else RunExerciseState.tier == row.tier
            )

            remaining_same_tier = session.scalar(
                select(PlanWorkoutExercise.id)
                .join(PlanWorkout, PlanWorkout.id == PlanWorkoutExercise.plan_workout_id)
                .where(
                    and_(
                        PlanWorkout.plan_id == ctx.plan.id,
                        PlanWorkoutExercise.exercise_id == row.exercise_id,
                        PlanWorkoutExercise.id != row.id,
                        same_tier_filter,
                    )
                )
            )
            remaining_any = session.scalar(
                select(PlanWorkoutExercise.id)
                .join(PlanWorkout, PlanWorkout.id == PlanWorkoutExercise.plan_workout_id)
                .where(
                    and_(
                        PlanWorkout.plan_id == ctx.plan.id,
                        PlanWorkoutExercise.exercise_id == row.exercise_id,
                        PlanWorkoutExercise.id != row.id,
                    )
                )
            )

            session.execute(delete(PlanWorkoutExercise).where(PlanWorkoutExercise.id == row.id))

            if not remaining_same_tier:
                session.execute(
                    delete(RunExerciseState).where(
                        and_(
                            RunExerciseState.plan_run_id == ctx.run.id,
                            RunExerciseState.exercise_id == row.exercise_id,
                            state_tier_filter,
                        )
                    )
                )

            if not remaining_any:
                session.execute(
                    delete(PlanRunBaseline).where(
                        and_(
                            PlanRunBaseline.plan_run_id == ctx.run.id,
                            PlanRunBaseline.exercise_id == row.exercise_id,
                        )
                    )
                )

            session.commit()
            return MutationResult(ok=True, message=f"Removed {exercise_name} from active plan")

    @strawberry.mutation
    def delete_active_plan(self) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return MutationResult(ok=False, message="No active plan to delete")

            name = ctx.plan.name
            _delete_plan_cascade(session, ctx.plan)
            session.commit()
            return MutationResult(ok=True, message=f"Deleted plan '{name}'")

    @strawberry.mutation
    def start_workout(self, plan_workout_id: int | None = None) -> WorkoutSessionType:
        with db_session() as session:
            user = _get_default_user(session)

            existing = session.scalar(
                select(WorkoutSession)
                .where(
                    and_(
                        WorkoutSession.user_id == user.id,
                        WorkoutSession.status == WorkoutSessionStatus.IN_PROGRESS,
                    )
                )
                .order_by(WorkoutSession.started_at.desc())
            )
            if existing:
                return _build_session_type(session, existing)

            ctx = _active_plan_context(session, user.id)
            if not ctx:
                raise ValueError("No active plan run found. Seed a plan first.")

            workout = _resolve_plan_workout(session, ctx, plan_workout_id)
            prepared = _prepare_workout(session, user.id, ctx.run, workout)

            ws = WorkoutSession(
                user_id=user.id,
                plan_run_id=ctx.run.id,
                plan_workout_id=workout.id,
                status=WorkoutSessionStatus.IN_PROGRESS,
            )
            session.add(ws)
            session.flush()

            for item in prepared:
                entry = SessionExerciseEntry(
                    session_id=ws.id,
                    plan_workout_exercise_id=item.template.id,
                    exercise_id=item.template.exercise_id,
                    planned_sets=item.sets,
                    planned_reps=item.reps,
                    planned_weight_kg=item.state.current_weight_kg,
                )
                session.add(entry)
                session.flush()

                for index, set_rx in enumerate(item.set_prescriptions, start=1):
                    session.add(
                        SessionSet(
                            entry_id=entry.id,
                            set_index=index,
                            target_reps=set_rx.target_reps,
                            is_amrap=set_rx.is_amrap,
                            reps_completed=None,
                            weight_kg=item.state.current_weight_kg,
                            completed=False,
                        )
                    )

            session.commit()
            return _build_session_type(session, ws)

    @strawberry.mutation
    def cancel_workout(self, session_id: int) -> MutationResult:
        """Discard an in-progress workout. No progression is applied and the plan does not advance."""
        with db_session() as session:
            user = _get_default_user(session)
            try:
                ws = _get_user_session(session, user.id, session_id)
            except ValueError as exc:
                return MutationResult(ok=False, message=str(exc))
            if ws.status == WorkoutSessionStatus.CANCELLED:
                return MutationResult(ok=True, message="Workout already cancelled")
            if ws.status != WorkoutSessionStatus.IN_PROGRESS:
                return MutationResult(ok=False, message="Only in-progress workouts can be cancelled")
            ws.status = WorkoutSessionStatus.CANCELLED
            ws.finished_at = _now_utc()
            session.commit()
            return MutationResult(ok=True, message="Workout discarded")

    @strawberry.mutation
    def uncomplete_set(self, session_set_id: int) -> SessionSetType:
        """Undo a logged set in an in-progress workout so it can be redone."""
        with db_session() as session:
            user = _get_default_user(session)
            sset = _in_progress_set(session, user.id, session_set_id)
            sset.completed = False
            sset.reps_completed = None
            sset.duration_seconds = None
            sset.completed_at = None
            session.commit()
            return _set_type(sset)

    @strawberry.mutation
    def complete_set(
        self,
        session_set_id: int,
        reps_completed: int,
        weight_kg: float | None = None,
        duration_seconds: int | None = None,
    ) -> SessionSetType:
        if reps_completed < 0:
            raise ValueError("reps_completed must be >= 0")
        if duration_seconds is not None and duration_seconds < 0:
            raise ValueError("duration_seconds must be >= 0")

        with db_session() as session:
            user = _get_default_user(session)
            sset = _in_progress_set(session, user.id, session_set_id)

            sset.reps_completed = reps_completed
            sset.skipped = False
            sset.weight_kg = weight_kg if weight_kg is not None else sset.weight_kg
            sset.duration_seconds = duration_seconds
            sset.completed = True
            sset.completed_at = _now_utc()
            session.commit()
            return _set_type(sset)

    @strawberry.mutation
    def finish_workout(
        self,
        session_id: int,
        time_zone: str | None = None,
        utc_offset_seconds: int | None = None,
    ) -> WorkoutSessionType:
        """Complete an in-progress workout. `time_zone` (IANA name) and `utc_offset_seconds`
        describe where the client is, so local start times (e.g. on Strava) come out right."""
        with db_session() as session:
            user = _get_default_user(session)
            ws = _get_user_session(session, user.id, session_id)
            if ws.status != WorkoutSessionStatus.IN_PROGRESS:
                return _build_session_type(session, ws)

            _apply_client_time_zone(ws, time_zone, utc_offset_seconds)
            _apply_finish(session, ws, _now_utc())
            session.commit()
            _maybe_auto_send_to_strava(session, ws)
            return _build_session_type(session, ws)

    @strawberry.mutation
    def log_workout(self, input: LogWorkoutInput) -> WorkoutSessionType:
        """Record a whole workout in one call (used by the offline-capable iOS app).

        Idempotent on `client_id`: retrying an upload that already succeeded returns the stored
        session instead of logging it twice. Supports ad-hoc workouts (no plan_workout_id),
        exercises added or swapped mid-workout (exercise_name), extra sets and skipped sets.
        """
        client_id = input.client_id.strip()
        if not client_id or len(client_id) > 64:
            raise ValueError("client_id must be 1-64 characters")
        if len(input.heart_rate_samples) > 20000:
            raise ValueError("Too many heart-rate samples (max 20000)")

        with db_session() as session:
            user = _get_default_user(session)

            existing = session.scalar(select(WorkoutSession).where(WorkoutSession.client_id == client_id))
            if existing:
                return _build_session_type(session, existing)

            plan_workout: PlanWorkout | None = None
            plan: Plan | None = None
            templates: dict[int, PlanWorkoutExercise] = {}
            if input.plan_workout_id is not None:
                plan_workout = session.get(PlanWorkout, input.plan_workout_id)
                plan = session.get(Plan, plan_workout.plan_id) if plan_workout else None
                if not plan_workout or not plan or plan.user_id != user.id:
                    raise ValueError("plan_workout_id not found")
                templates = {t.id: t for t in _get_plan_templates_for_workout(session, plan_workout.id)}

            for entry_in in input.entries:
                if entry_in.plan_workout_exercise_id is not None:
                    if entry_in.plan_workout_exercise_id not in templates:
                        raise ValueError(
                            f"plan_workout_exercise_id {entry_in.plan_workout_exercise_id} is not part of this workout"
                        )
                elif not (entry_in.exercise_name or "").strip():
                    raise ValueError("exercise_name is required for exercises that aren't in the plan")

            if input.session_id is not None:
                ws = _get_user_session(session, user.id, input.session_id)
                if ws.status == WorkoutSessionStatus.COMPLETED:
                    return _build_session_type(session, ws)
                if ws.status != WorkoutSessionStatus.IN_PROGRESS:
                    raise ValueError("That workout was cancelled on the server")
                if ws.plan_workout_id != input.plan_workout_id:
                    raise ValueError("session_id does not match plan_workout_id")
                # The client's copy is authoritative: replace whatever the server had.
                old_entry_ids = session.scalars(
                    select(SessionExerciseEntry.id).where(SessionExerciseEntry.session_id == ws.id)
                ).all()
                if old_entry_ids:
                    session.execute(delete(SessionSet).where(SessionSet.entry_id.in_(old_entry_ids)))
                    session.execute(
                        delete(SessionExerciseEntry).where(SessionExerciseEntry.id.in_(old_entry_ids))
                    )
                ws.client_id = client_id
                ws.started_at = _to_utc_naive(input.started_at)
                if input.name:
                    ws.name = input.name.strip()[:120]
            else:
                run: PlanRun | None = None
                if plan is not None:
                    run = _latest_active_run(session, plan.id) or session.scalar(
                        select(PlanRun).where(PlanRun.plan_id == plan.id).order_by(PlanRun.id.desc())
                    )
                    if run is None:
                        run = _start_plan_run(session, user.id, plan.id)
                ws = WorkoutSession(
                    user_id=user.id,
                    plan_run_id=run.id if run else None,
                    plan_workout_id=plan_workout.id if plan_workout else None,
                    name=(input.name or "").strip()[:120] or (None if plan_workout else "Workout"),
                    status=WorkoutSessionStatus.IN_PROGRESS,
                    started_at=_to_utc_naive(input.started_at),
                    client_id=client_id,
                )
                session.add(ws)
                session.flush()

            for entry_in in input.entries:
                template = templates.get(entry_in.plan_workout_exercise_id) if entry_in.plan_workout_exercise_id else None
                name = (entry_in.exercise_name or "").strip()
                if name:
                    exercise_id = _get_or_create_exercise_by_name(session, name).id
                else:
                    exercise_id = template.exercise_id  # validated above
                entry = SessionExerciseEntry(
                    session_id=ws.id,
                    plan_workout_exercise_id=template.id if template else None,
                    exercise_id=exercise_id,
                    planned_sets=entry_in.planned_sets,
                    planned_reps=entry_in.planned_reps,
                    planned_weight_kg=entry_in.planned_weight_kg,
                )
                session.add(entry)
                session.flush()
                seen_indexes: set[int] = set()
                for set_in in entry_in.sets:
                    if set_in.set_index in seen_indexes:
                        raise ValueError("Duplicate set_index within an exercise")
                    seen_indexes.add(set_in.set_index)
                    if set_in.reps_completed is not None and set_in.reps_completed < 0:
                        raise ValueError("reps_completed must be >= 0")
                    completed = bool(set_in.completed and set_in.reps_completed is not None)
                    session.add(
                        SessionSet(
                            entry_id=entry.id,
                            set_index=set_in.set_index,
                            target_reps=set_in.target_reps,
                            is_amrap=set_in.is_amrap,
                            skipped=bool(set_in.skipped and not completed),
                            reps_completed=set_in.reps_completed if completed else None,
                            weight_kg=set_in.weight_kg if set_in.weight_kg is not None else entry_in.planned_weight_kg,
                            duration_seconds=set_in.duration_seconds if completed else None,
                            completed=completed,
                            completed_at=(
                                _to_utc_naive(set_in.completed_at) if completed and set_in.completed_at else None
                            ),
                        )
                    )

            if input.heart_rate_samples:
                _insert_heart_rate_samples(session, ws.id, input.heart_rate_samples)

            session.flush()
            _apply_client_time_zone(ws, input.time_zone, input.utc_offset_seconds)
            _apply_finish(session, ws, _to_utc_naive(input.finished_at))
            session.commit()
            _maybe_auto_send_to_strava(session, ws)
            return _build_session_type(session, ws)

    # ------------------------------------------------------------ mid-workout changes (web)

    @strawberry.mutation
    def start_empty_workout(self, name: str | None = None) -> WorkoutSessionType:
        """Start an ad-hoc workout that isn't part of a plan (no progression)."""
        with db_session() as session:
            user = _get_default_user(session)
            existing = session.scalar(
                select(WorkoutSession).where(
                    and_(
                        WorkoutSession.user_id == user.id,
                        WorkoutSession.status == WorkoutSessionStatus.IN_PROGRESS,
                    )
                )
            )
            if existing:
                raise ValueError("Finish or discard the workout in progress first")
            ws = WorkoutSession(
                user_id=user.id,
                name=(name or "").strip()[:120] or "Workout",
                status=WorkoutSessionStatus.IN_PROGRESS,
            )
            session.add(ws)
            session.commit()
            return _build_session_type(session, ws)

    @strawberry.mutation
    def add_exercise_to_workout(
        self, session_id: int, exercise_name: str, sets: int = 3, reps: int = 10, weight_kg: float = 0.0
    ) -> WorkoutSessionType:
        with db_session() as session:
            user = _get_default_user(session)
            ws = _get_user_session(session, user.id, session_id)
            if ws.status != WorkoutSessionStatus.IN_PROGRESS:
                raise ValueError("The workout is no longer in progress")
            _add_ad_hoc_entry(session, ws, exercise_name, sets, reps, weight_kg)
            session.commit()
            return _build_session_type(session, ws)

    @strawberry.mutation
    def swap_exercise(self, entry_id: int, exercise_name: str) -> WorkoutSessionType:
        """Do a different exercise in this slot (e.g. leg press instead of squat). No progression."""
        with db_session() as session:
            user = _get_default_user(session)
            entry, ws = _in_progress_entry(session, user.id, entry_id)
            if not exercise_name.strip():
                raise ValueError("Exercise name is required")
            entry.exercise_id = _get_or_create_exercise_by_name(session, exercise_name).id
            session.commit()
            return _build_session_type(session, ws)

    @strawberry.mutation
    def skip_exercise(self, entry_id: int) -> WorkoutSessionType:
        """Skip the rest of an exercise. Skipping it entirely leaves its progression unchanged;
        skipping after some sets counts as not completing the prescription."""
        with db_session() as session:
            user = _get_default_user(session)
            entry, ws = _in_progress_entry(session, user.id, entry_id)
            for sset in _entry_sets(session, entry.id):
                if not sset.completed:
                    sset.skipped = True
            session.commit()
            return _build_session_type(session, ws)

    @strawberry.mutation
    def unskip_exercise(self, entry_id: int) -> WorkoutSessionType:
        with db_session() as session:
            user = _get_default_user(session)
            entry, ws = _in_progress_entry(session, user.id, entry_id)
            for sset in _entry_sets(session, entry.id):
                sset.skipped = False
            session.commit()
            return _build_session_type(session, ws)

    @strawberry.mutation
    def add_set(self, entry_id: int) -> WorkoutSessionType:
        """Add an extra set (same target and weight as the last one). Extra sets don't affect progression."""
        with db_session() as session:
            user = _get_default_user(session)
            entry, ws = _in_progress_entry(session, user.id, entry_id)
            sets = _entry_sets(session, entry.id)
            if len(sets) >= 30:
                raise ValueError("That's enough sets")
            last = sets[-1] if sets else None
            session.add(
                SessionSet(
                    entry_id=entry.id,
                    set_index=(last.set_index + 1) if last else 1,
                    target_reps=last.target_reps if last else entry.planned_reps,
                    weight_kg=last.weight_kg if last and last.weight_kg is not None else entry.planned_weight_kg,
                )
            )
            # Adding a set means the exercise isn't finished, so un-skip it.
            for sset in sets:
                sset.skipped = False
            session.commit()
            return _build_session_type(session, ws)

    # ------------------------------------------------------------ editing past workouts

    @strawberry.mutation
    def update_workout(self, session_id: int, sets: list[SetEditInput]) -> WorkoutEditResult:
        """Correct reps/weights of a finished workout.

        For the most recent workout, its progression effect is undone and re-applied with the
        corrected sets. Older workouts are corrected in history (PRs, charts) only.
        """
        with db_session() as session:
            user = _get_default_user(session)
            ws = _get_user_session(session, user.id, session_id)
            if ws.status != WorkoutSessionStatus.COMPLETED:
                return WorkoutEditResult(ok=False, message="Only finished workouts can be edited", progression_recalculated=False)

            set_ids = {
                sid
                for sid in session.scalars(
                    select(SessionSet.id)
                    .join(SessionExerciseEntry, SessionExerciseEntry.id == SessionSet.entry_id)
                    .where(SessionExerciseEntry.session_id == ws.id)
                ).all()
            }
            for edit in sets:
                if edit.session_set_id not in set_ids:
                    return WorkoutEditResult(ok=False, message="Set is not part of this workout", progression_recalculated=False)
                if edit.completed and (edit.reps_completed is None or edit.reps_completed < 0):
                    return WorkoutEditResult(ok=False, message="Completed sets need reps >= 0", progression_recalculated=False)
                if edit.weight_kg is not None and edit.weight_kg < 0:
                    return WorkoutEditResult(ok=False, message="Weight must be >= 0", progression_recalculated=False)

            recalculate = _can_recalculate(session, ws)
            if recalculate:
                _restore_snapshot(session, ws)

            for edit in sets:
                sset = session.get(SessionSet, edit.session_set_id)
                if edit.weight_kg is not None:
                    sset.weight_kg = edit.weight_kg
                if edit.completed:
                    sset.completed = True
                    sset.skipped = False
                    sset.reps_completed = edit.reps_completed
                    sset.completed_at = sset.completed_at or ws.finished_at
                else:
                    sset.completed = False
                    sset.reps_completed = None
                    sset.completed_at = None

            if recalculate:
                session.flush()
                _apply_finish(session, ws, ws.finished_at or _now_utc())
            session.commit()
            message = (
                "Workout updated and progression recalculated"
                if recalculate
                else "Workout updated. Progression wasn't recalculated because later workouts build on it."
            )
            return WorkoutEditResult(
                ok=True, message=message, progression_recalculated=recalculate, session=_build_session_type(session, ws)
            )

    @strawberry.mutation
    def delete_workout(self, session_id: int) -> WorkoutEditResult:
        """Delete a finished workout. Undoes its progression if it's the most recent one."""
        with db_session() as session:
            user = _get_default_user(session)
            ws = _get_user_session(session, user.id, session_id)
            if ws.status == WorkoutSessionStatus.IN_PROGRESS:
                return WorkoutEditResult(
                    ok=False, message="Discard the workout in progress instead", progression_recalculated=False
                )
            was_completed = ws.status == WorkoutSessionStatus.COMPLETED
            recalculate = was_completed and _can_recalculate(session, ws)
            if recalculate:
                _restore_snapshot(session, ws)
            _delete_session_rows(session, ws)
            session.commit()
            if recalculate:
                message = "Workout deleted and its progression undone"
            elif was_completed:
                message = "Workout deleted. Progression wasn't changed because later workouts build on it."
            else:
                message = "Workout deleted"
            return WorkoutEditResult(ok=True, message=message, progression_recalculated=recalculate)

    @strawberry.mutation
    def set_exercise_one_rep_max(
        self,
        exercise_id: int,
        one_rep_max_kg: float,
    ) -> MutationResult:
        if one_rep_max_kg <= 0:
            raise ValueError("one_rep_max_kg must be > 0")

        with db_session() as session:
            user = _get_default_user(session)
            baseline = _get_baseline(session, user.id, exercise_id)
            if baseline:
                baseline.baseline_1rm_kg = one_rep_max_kg
            else:
                baseline = ExerciseBaseline(
                    user_id=user.id,
                    exercise_id=exercise_id,
                    baseline_1rm_kg=one_rep_max_kg,
                )
                session.add(baseline)

            ctx = _active_plan_context(session, user.id)
            if ctx:
                templates = session.scalars(
                    select(PlanWorkoutExercise)
                    .join(PlanWorkout, PlanWorkout.id == PlanWorkoutExercise.plan_workout_id)
                    .where(
                        and_(
                            PlanWorkout.plan_id == ctx.plan.id,
                            PlanWorkoutExercise.exercise_id == exercise_id,
                        )
                    )
                ).all()

                unique_templates: dict[tuple[int, ExerciseTier | None], PlanWorkoutExercise] = {}
                for template in templates:
                    key = (template.exercise_id, template.tier)
                    unique_templates.setdefault(key, template)

                for template in unique_templates.values():
                    state = _get_or_create_run_state(
                        session,
                        plan_run_id=ctx.run.id,
                        exercise_id=exercise_id,
                        tier=template.tier,
                        default_weight=initial_weight_for_template(template, one_rep_max_kg),
                    )
                    state.current_weight_kg = initial_weight_for_template(template, one_rep_max_kg)
                    state.failure_count = 0
                    state.needs_new_1rm = False

            session.commit()

            exercise = session.get(Exercise, exercise_id)
            exercise_name = exercise.name if exercise else f"Exercise {exercise_id}"
            return MutationResult(ok=True, message=f"Updated 1RM for {exercise_name}")

    @strawberry.mutation
    def reset_to_baseline(
        self,
        training_max_ratio: float = 1.0,
        baseline_overrides: list[BaselineInput] | None = None,
    ) -> ResetResult:
        with db_session() as session:
            user = _get_default_user(session)
            ctx = _active_plan_context(session, user.id)
            if not ctx:
                return ResetResult(ok=False, message="No active plan run to reset", updated_exercise_count=0)

            if training_max_ratio <= 0:
                return ResetResult(
                    ok=False,
                    message="training_max_ratio must be > 0",
                    updated_exercise_count=0,
                )

            for item in (baseline_overrides or []):
                if item.baseline_1rm_kg <= 0:
                    return ResetResult(
                        ok=False,
                        message=f"baseline_1rm_kg must be > 0 for exercise_id={item.exercise_id}",
                        updated_exercise_count=0,
                    )

                row = _get_baseline(session, user.id, item.exercise_id)
                if row:
                    row.baseline_1rm_kg = item.baseline_1rm_kg
                else:
                    session.add(
                        ExerciseBaseline(
                            user_id=user.id,
                            exercise_id=item.exercise_id,
                            baseline_1rm_kg=item.baseline_1rm_kg,
                        )
                    )

                _upsert_plan_run_baseline(
                    session,
                    plan_run_id=ctx.run.id,
                    exercise_id=item.exercise_id,
                    baseline_1rm_kg=item.baseline_1rm_kg,
                )

            workouts = _get_workouts_in_plan(session, ctx.plan.id)
            workout_ids = [w.id for w in workouts]
            templates = session.scalars(
                select(PlanWorkoutExercise).where(PlanWorkoutExercise.plan_workout_id.in_(workout_ids))
            ).all()

            template_by_track: dict[tuple[int, ExerciseTier | None], PlanWorkoutExercise] = {}
            for t in templates:
                template_by_track.setdefault((t.exercise_id, t.tier), t)

            updates = 0
            for (exercise_id, tier), template in template_by_track.items():
                run_baseline = _get_plan_run_baseline(session, ctx.run.id, exercise_id)
                if not run_baseline:
                    baseline = _get_baseline(session, user.id, exercise_id)
                    if baseline:
                        run_baseline = _upsert_plan_run_baseline(
                            session,
                            plan_run_id=ctx.run.id,
                            exercise_id=exercise_id,
                            baseline_1rm_kg=baseline.baseline_1rm_kg,
                        )

                baseline_1rm_kg = run_baseline.baseline_1rm_kg if run_baseline else None
                reset_weight = initial_weight_for_template(template, baseline_1rm_kg)

                state = _get_or_create_run_state(
                    session,
                    plan_run_id=ctx.run.id,
                    exercise_id=exercise_id,
                    tier=tier,
                    default_weight=reset_weight,
                )

                state.current_weight_kg = reset_weight
                state.failure_count = 0
                state.needs_new_1rm = False
                state.last_completed_at = None
                updates += 1

            ctx.run.current_week = 1
            ctx.run.current_workout_index = 0

            session.add(
                ResetEvent(
                    user_id=user.id,
                    plan_run_id=ctx.run.id,
                    training_max_ratio=training_max_ratio,
                )
            )

            session.commit()
            return ResetResult(
                ok=True,
                message="Progress reset to saved plan-start 1RM values",
                updated_exercise_count=updates,
            )

    @strawberry.mutation
    def create_goal(self, input: CreateGoalInput) -> GoalMutationResult:
        unit = rec.normalize_unit(input.unit)
        kind = GoalKind(input.kind.value)
        target_reps = input.target_reps if kind == GoalKind.LIFT_WEIGHT else 1
        note = (input.note or "").strip()[:200] or None

        if not (input.target_value > 0):
            return GoalMutationResult(ok=False, message="Target must be greater than 0", goal=None)
        if target_reps < 1 or target_reps > 100:
            return GoalMutationResult(ok=False, message="Reps must be between 1 and 100", goal=None)
        # Weight goals snap to 0.5 like everything else in the UI; volumes are whole numbers.
        target_value = (
            rec.snap_half(input.target_value)
            if kind == GoalKind.LIFT_WEIGHT
            else float(round(input.target_value))
        )

        with db_session() as session:
            user = _get_default_user(session)
            exercise_id: int | None = None
            if kind == GoalKind.LIFT_WEIGHT:
                if input.exercise_id is None:
                    return GoalMutationResult(ok=False, message="Pick an exercise for a lift goal", goal=None)
                exercise = session.get(Exercise, input.exercise_id)
                if not exercise:
                    return GoalMutationResult(ok=False, message="Exercise not found", goal=None)
                exercise_id = exercise.id

            # Reject goals that history already satisfies - they would be "complete" on creation.
            candidate = rec.CustomGoal(
                goal_id=-1,
                kind=kind.value,
                exercise_id=exercise_id,
                target_value=target_value,
                unit=unit,
                target_reps=target_reps,
                note=note,
                created_at=_now_utc(),
            )
            sessions = rec.load_logged_sessions(session, user.id)
            ids = {s.exercise_id for ws in sessions for s in ws.sets}
            if exercise_id is not None:
                ids.add(exercise_id)
            check = rec.analyze(
                sessions, rec.load_exercise_infos(session, user.id, ids), [candidate], unit=unit
            )
            status = next(g for g in check.goals if g.custom_goal_id == -1)
            if status.achieved:
                done_at = status.achieved_at
                when = f"{done_at:%b} {done_at.day}, {done_at.year}" if done_at else "before"
                return GoalMutationResult(
                    ok=False,
                    message=(
                        f"You've already done that ({when}). Current best: "
                        f"{rec.fmt_weight(status.current_value, unit)} — aim higher!"
                    ),
                    goal=None,
                )

            row = Goal(
                user_id=user.id,
                kind=kind,
                exercise_id=exercise_id,
                target_value=target_value,
                unit=unit,
                target_reps=target_reps,
                note=note,
            )
            session.add(row)
            session.commit()

            status.key = f"custom:{row.id}"
            status.custom_goal_id = row.id
            status.created_at = row.created_at
            return GoalMutationResult(ok=True, message=f"Goal set: {status.title}", goal=_to_goal_type(status))

    @strawberry.mutation
    def delete_goal(self, goal_id: int) -> MutationResult:
        with db_session() as session:
            user = _get_default_user(session)
            row = session.get(Goal, goal_id)
            if not row or row.user_id != user.id:
                return MutationResult(ok=False, message="Goal not found")
            session.delete(row)
            session.commit()
            return MutationResult(ok=True, message="Goal removed")

    @strawberry.mutation
    def set_exercise_equipment(
        self,
        exercise_id: int,
        equipment: GQLEquipmentType | None = None,
    ) -> MutationResult:
        """Barbell / dumbbell / machine etc. Barbell lifts get plate milestones. Null = auto-detect."""
        with db_session() as session:
            user = _get_default_user(session)
            exercise = session.get(Exercise, exercise_id)
            if not exercise:
                return MutationResult(ok=False, message="Exercise not found")

            value = EquipmentType(equipment.value) if equipment is not None else None
            rec.set_exercise_equipment(session, user.id, exercise_id, value)
            session.commit()

            if value is None:
                info = rec.load_exercise_infos(session, user.id, [exercise_id]).get(exercise_id)
                detected = _equipment_label(info.equipment_auto) if info else "Other"
                return MutationResult(
                    ok=True, message=f"{exercise.name}: auto-detect ({detected})"
                )
            return MutationResult(
                ok=True, message=f"{exercise.name}: {_equipment_label(value.value)}"
            )

    @strawberry.mutation
    def set_exercise_weight_per_hand(
        self,
        exercise_id: int,
        per_hand: bool | None = None,
    ) -> MutationResult:
        """Dumbbell/kettlebell weight logged per hand (volume x2) or as total. Null = default."""
        with db_session() as session:
            user = _get_default_user(session)
            exercise = session.get(Exercise, exercise_id)
            if not exercise:
                return MutationResult(ok=False, message="Exercise not found")

            rec.set_exercise_weight_per_hand(session, user.id, exercise_id, per_hand)
            session.commit()

            info = rec.load_exercise_infos(session, user.id, [exercise_id]).get(exercise_id)
            effective = bool(info and info.weight_per_hand)
            mode = "weight per hand (volume counts both)" if effective else "total weight"
            prefix = "default: " if per_hand is None else ""
            return MutationResult(ok=True, message=f"{exercise.name}: {prefix}{mode}")


def _equipment_label(value: str) -> str:
    return value.replace("_", " ").title()


PUBLIC_ROOT_FIELDS = {"login", "logout", "authStatus", "__typename", "__schema", "__type"}


class RequireAuthExtension(SchemaExtension):
    """Reject operations from signed-out clients once a password is configured.

    Only the login/logout/authStatus fields (and introspection) are reachable without a session.
    Errors carry `extensions.code = "UNAUTHENTICATED"` so clients know to show the sign-in screen.
    """

    def on_execute(self):
        ctx = self.execution_context.context
        # Non-HTTP callers (tests, scripts) pass no context and are trusted.
        if isinstance(ctx, dict) and ctx.get("auth_required") and ctx.get("user_id") is None:
            if not self._only_public_fields():
                self.execution_context.result = ExecutionResult(
                    data=None,
                    errors=[GraphQLError("Sign in required", extensions={"code": "UNAUTHENTICATED"})],
                )
        yield

    def _only_public_fields(self) -> bool:
        document = self.execution_context.graphql_document
        if document is None:
            return False
        name = self.execution_context.operation_name
        operations = [d for d in document.definitions if isinstance(d, OperationDefinitionNode)]
        if name:
            operations = [op for op in operations if op.name and op.name.value == name]
        if len(operations) != 1:
            return False
        for selection in operations[0].selection_set.selections:
            if not isinstance(selection, FieldNode) or selection.name.value not in PUBLIC_ROOT_FIELDS:
                return False
        return True


schema = strawberry.Schema(query=Query, mutation=Mutation, extensions=[RequireAuthExtension])
