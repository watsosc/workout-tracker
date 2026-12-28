"""Map the app's free-text exercise names onto Strava's `exercise_type` values.

Strava's JSON strength-training upload (https://developers.strava.com/docs/uploads/) requires
each set to name one of a fixed list of exercise types. Exercises here are free text, so we
match the name against ordered rules (most specific first) and use the resolved equipment
(see `records.guess_equipment` / user overrides) to pick the variant, e.g. "Squat" on a barbell
is BARBELL_BACK_SQUAT. Anything unrecognised falls back to TOTAL_BODY_GENERIC.
"""

from __future__ import annotations

from functools import lru_cache
import re

from .models import EquipmentType

FALLBACK_EXERCISE_TYPE = "TOTAL_BODY_GENERIC"

_B = EquipmentType.BARBELL.value
_D = EquipmentType.DUMBBELL.value
_M = EquipmentType.MACHINE.value
_C = EquipmentType.CABLE.value
_BW = EquipmentType.BODYWEIGHT.value
_K = EquipmentType.KETTLEBELL.value
_BAND = EquipmentType.BAND.value

# (pattern, target). Target is either a Strava type or {equipment: type, "*": default}.
# Order matters: the first matching pattern wins, so specific variants (and names that would
# otherwise be swallowed by a broader rule, e.g. "leg curl" vs "curl") come first.
_RULES: list[tuple[str, str | dict[str, str]]] = [
    # --- Cardio / conditioning machines (before "row", "bike", "run" style words elsewhere)
    (r"\b(rowing machine|rower|row erg|concept ?2)\b", "ROWING_MACHINE"),
    (r"\bski ?erg\b", "SKI_ERG"),
    (r"\b(assault|air|echo) bike\b", "ASSAULT_BIKE"),
    (r"\b(jump ?rope|skipping rope)\b", "JUMP_ROPE"),
    (r"\bdouble unders?\b", "DOUBLE_UNDERS"),
    (r"\bjumping jacks?\b", "JUMPING_JACKS"),
    (r"\bbattle ?ropes?\b", "BATTLE_ROPES"),
    (r"\bsled push(es)?\b", "SLED_PUSH"),
    (r"\bsled (pull|drag)s?\b", "SLED_PULL"),
    (r"\bwall ?balls?\b", "WALL_BALL"),
    (r"\b(stair ?master|stair ?climber|stair stepper)\b", "STAIRMASTER"),
    (r"\b(treadmill|running|run)\b", "RUNNING"),
    (r"\bburpees?\b", "BURPEE"),
    (r"\bmountain climbers?\b", "MOUNTAIN_CLIMBER"),
    (r"\bbox jumps?\b", "BOX_JUMP"),
    (r"\bbroad jumps?\b", "BROAD_JUMP"),
    (r"\bjump squats?\b", "BODY_WEIGHT_JUMP_SQUAT"),
    (r"\b(medicine ball|med ball|ball) slams?\b", "MEDICINE_BALL_SLAM"),
    (r"\btire flips?\b", "TIRE_FLIP"),
    # --- Warm-up / mobility (before "swing", "circle" style words elsewhere)
    (r"\bleg swings?\b", "FORWARD_AND_BACKWARD_LEG_SWINGS"),
    (r"\barm circles?\b", "ARM_CIRCLES"),
    (r"\bstretch(es|ing)?\b", "STRETCH"),
    (r"\bwarm ?ups?\b", "WARM_UP_GENERIC"),
    # --- Carries / holds
    (r"\bfarmers? (walk|carry|carries)\b", "FARMERS_WALK"),
    (r"\bsuitcase (walk|carry|carries)\b", "SUITCASE_CARRY"),
    (r"\boverhead (walk|carry|carries)\b", "OVERHEAD_CARRY"),
    (r"\bdead ?hangs?\b", "DEAD_HANG"),
    # --- Olympic lifts / kettlebell ballistics
    (r"\bclean (and|&) jerk\b", "CLEAN_AND_JERK"),
    (r"\bclean (and|&) press\b", {_K: "SINGLE_ARM_CLEAN_AND_PRESS", _D: "SINGLE_ARM_CLEAN_AND_PRESS",
                                  "*": "DOUBLE_ARM_CLEAN_AND_PRESS_BARBELL"}),
    (r"\bhang (power )?cleans?\b", "BARBELL_HANG_POWER_CLEAN"),
    (r"\bpower cleans?\b", "BARBELL_POWER_CLEAN"),
    (r"\bsquat cleans?\b", "BARBELL_SQUAT_CLEAN"),
    (r"\bpower snatch(es)?\b", "BARBELL_POWER_SNATCH"),
    (r"\bsnatch grip deadlifts?\b", "SNATCH_GRIP_DEADLIFT"),
    (r"\bsnatch(es)?\b", {_D: "SINGLE_ARM_DUMBBELL_SNATCH", _K: "SINGLE_ARM_KETTLEBELL_SNATCH",
                          "*": "BARBELL_SNATCH"}),
    (r"\bpush jerks?\b", "PUSH_JERK"),
    (r"\bsplit jerks?\b", "SPLIT_JERK"),
    (r"\bhigh pulls?\b", "BARBELL_HIGH_PULL"),
    (r"\bcleans?\b", {_D: "DUMBBELL_CLEAN", _K: "KETTLEBELL_CLEAN", "*": "CLEAN"}),
    (r"\bswings?\b", {_D: "SINGLE_ARM_DUMBBELL_SWING", "*": "KETTLEBELL_SWING"}),
    (r"\bturkish get ?ups?\b", "TURKISH_GET_UP"),
    (r"\bthrusters?\b", {_D: "DUMBBELL_THRUSTERS", "*": "THRUSTERS"}),
    # --- Squats & leg machines
    (r"\bfront squats?\b", "BARBELL_FRONT_SQUAT"),
    (r"\boverhead squats?\b", "OVERHEAD_SQUAT"),
    (r"\bgoblet squats?\b", "GOBLET_SQUAT"),
    (r"\bbulgarian split squats?\b", {_B: "BARBELL_BULGARIAN_SPLIT_SQUAT",
                                      "*": "DUMBBELL_BULGARIAN_SPLIT_SQUATS"}),
    (r"\bsplit squats?\b", {_B: "BARBELL_SPLIT_SQUAT", _D: "DUMBBELL_SPLIT_SQUAT", "*": "STATIC_LUNGE"}),
    (r"\bhack squats?\b", "MACHINE_HACK_SQUAT"),
    (r"\bsingle leg (leg )?press\b", "MACHINE_SINGLE_LEG_PRESS"),
    (r"\bleg press\b", "MACHINE_LEG_PRESS"),
    (r"\bsingle leg (leg |quad )?extensions?\b", "MACHINE_SINGLE_LEG_QUAD_EXTENSION"),
    (r"\b(leg|quad) extensions?\b", "MACHINE_LEG_EXTENSION"),
    (r"\bbox squats?\b", "BARBELL_BOX_SQUAT"),
    (r"\bpistol squats?\b", "PISTOL_SQUAT"),
    (r"\bbelt squats?\b", "BELT_SQUAT"),
    (r"\bpendulum squats?\b", "PENDULUM_SQUAT"),
    (r"\bsissy squats?\b", "SISSY_SQUAT"),
    (r"\bsumo squats?\b", "SUMO_SQUAT"),
    (r"\bzercher squats?\b", "ZERCHER_SQUAT"),
    (r"\bcossack squats?\b", "COSSACK_SQUAT"),
    (r"\bsmith (machine )?squats?\b", "SMITH_MACHINE_SQUAT"),
    (r"\bair squats?\b", "AIR_SQUAT"),
    (r"\bwall sits?\b", "WALL_SIT"),
    (r"\bsquats?\b", {_B: "BARBELL_BACK_SQUAT", _D: "DUMBBELL_SQUAT", _K: "KETTLEBELL_SQUAT",
                      _M: "SMITH_MACHINE_SQUAT", _BW: "AIR_SQUAT", "*": "SQUAT_GENERIC"}),
    (r"\bstep ?ups?\b", {_B: "BARBELL_STEP_UP", "*": "STEP_UP"}),
    # --- Hinges
    (r"\bsingle leg (romanian deadlifts?|rdls?)\b", {_D: "SINGLE_LEG_DUMBBELL_ROMANIAN_DEADLIFTS",
                                                     _B: "SINGLE_LEG_BARBELL_ROMANIAN_DEADLIFTS",
                                                     "*": "SINGLE_LEG_ROMANIAN_DEADLIFTS"}),
    (r"\b(romanian deadlifts?|rdls?)\b", {_B: "BARBELL_ROMANIAN_DEADLIFT", _D: "DUMBBELL_ROMANIAN_DEADLIFTS",
                                          _C: "CABLE_RDL", _K: "KB_STRAIGHT_LEG_DEADLIFT",
                                          "*": "ROMANIAN_DEADLIFTS"}),
    (r"\b(stiff|straight) legg?(ed)? deadlifts?\b", {_B: "BARBELL_STRAIGHT_LEG_DEADLIFT",
                                                     _K: "KB_STRAIGHT_LEG_DEADLIFT",
                                                     "*": "STRAIGHT_LEG_DEADLIFT"}),
    (r"\bsumo deadlifts?\b", "SUMO_DEADLIFT"),
    (r"\b(trap|hex) bar deadlifts?\b", "TRAP_BAR_DEADLIFT"),
    (r"\brack pulls?\b", "RACK_PULL"),
    (r"\bdead ?lifts?\b", {_B: "BARBELL_DEADLIFT", _D: "DUMBBELL_DEADLIFT", _K: "KETTLEBELL_DEADLIFT",
                           "*": "DEADLIFT_GENERIC"}),
    (r"\bgood ?mornings?\b", {_B: "BARBELL_GOOD_MORNING", _C: "CABLE_GOOD_MORNING", "*": "GOOD_MORNING"}),
    (r"\breverse hypers?\b", "REVERSE_HYPER"),
    (r"\b(back extensions?|hyper ?extensions?)\b", {_M: "MACHINE_BACK_EXTENSION", "*": "BACK_EXTENSION"}),
    # --- Glutes / hips
    (r"\bhip thrusts?\b", {_B: "BARBELL_HIP_THRUST", _D: "DUMBBELL_HIP_THRUST", _M: "MACHINE_HIP_THRUST",
                           "*": "HIP_THRUST"}),
    (r"\bsingle leg glute bridges?\b", "SINGLE_LEG_GLUTE_BRIDGE"),
    (r"\bglute bridges?\b", "GLUTE_BRIDGE"),
    (r"\b(glute kickbacks?|cable kickbacks?)\b", {_M: "MACHINE_GLUTE_KICKBACK", _C: "CABLE_KICKBACK",
                                                   "*": "GLUTE_KICKBACK_ON_FLOOR"}),
    (r"\b(hip )?abduct(ion|or)s?\b", {_M: "MACHINE_HIP_ABDUCTION", _C: "CABLE_HIP_ABDUCTION",
                                      "*": "STANDING_HIP_ABDUCTION"}),
    (r"\b(hip )?adduct(ion|or)s?\b", {_M: "MACHINE_HIP_ADDUCTION", "*": "STANDING_ADDUCTION"}),
    # --- Lunges
    (r"\bwalking lunges?\b", {_D: "DUMBBELL_WALKING_LUNGES", "*": "WALKING_LUNGE"}),
    (r"\breverse lunges?\b", {_B: "BARBELL_REVERSE_LUNGE", _D: "DUMBBELL_REVERSE_LUNGE", "*": "REVERSE_LUNGE"}),
    (r"\b(lateral|side) lunges?\b", "LATERAL_LUNGE"),
    (r"\bcurtsy lunges?\b", "CURTSY_LUNGE"),
    (r"\blunges?\b", {_B: "BARBELL_LUNGE", _K: "KETTLEBELL_LUNGE", _M: "SMITH_MACHINE_LUNGE",
                      "*": "LUNGE_GENERIC"}),
    # --- Hamstrings & calves (before the generic biceps "curl" rule)
    (r"\bnordic (hamstring )?curls?\b", "NORDIC_CURL"),
    (r"\bglute ham raises?\b", "GLUTE_HAM_RAISE"),
    (r"\bseated (leg|hamstring) curls?\b", "MACHINE_LEG_CURL_SEATED"),
    (r"\bstanding (leg|hamstring) curls?\b", "STANDING_LEG_CURL"),
    (r"\b(leg|hamstring) curls?\b", "LEG_CURL_GENERIC"),
    (r"\bseated calf raises?\b", {_D: "SEATED_DUMBBELL_CALF_RAISE", "*": "SEATED_CALF_RAISE"}),
    (r"\bcalf press(es)?\b", "MACHINE_CALF_PRESS"),
    (r"\bstanding calf raises?\b", "STANDING_CALF_RAISE"),
    (r"\bcalf raises?\b", "CALF_RAISE_GENERIC"),
    (r"\btibialis raises?\b", "TIBIALIS_RAISE"),
    # --- Core
    (r"\bpallof press(es)?\b", "PALLOF_PRESS"),
    (r"\b(wood ?chops?|cable chops?)\b", "CABLE_WOODCHOP"),
    (r"\bside planks?\b", "SIDE_PLANK"),
    (r"\bplanks?\b", "PLANK_GENERIC"),
    (r"\bcable crunch(es)?\b", "CABLE_CRUNCH"),
    (r"\bbicycle crunch(es)?\b", "BICYCLE_CRUNCH"),
    (r"\breverse crunch(es)?\b", "REVERSE_CRUNCH"),
    (r"\bcrunch(es)?\b", {_M: "AB_CRUNCH_MACHINE", "*": "CRUNCH"}),
    (r"\bghd sit ?ups?\b", "GHD_SIT_UP"),
    (r"\bsit ?ups?\b", "SIT_UP_GENERIC"),
    (r"\b(ab wheel|rollouts?|roll outs?)\b", {_B: "BARBELL_ROLLOUT", "*": "AB_WHEEL_ROLLOUT"}),
    (r"\brussian twists?\b", {_D: "DUMBBELL_RUSSIAN_TWIST", "*": "RUSSIAN_TWIST"}),
    (r"\bhanging knee raises?\b", "HANGING_KNEE_RAISE"),
    (r"\bhanging leg raises?\b", "HANGING_LEG_RAISE"),
    (r"\bleg raises?\b", "LEG_RAISE_GENERIC"),
    (r"\btoes? to bar\b", "TOES_TO_BAR"),
    (r"\bdead ?bugs?\b", "DEADBUG"),
    (r"\bbird ?dogs?\b", "BIRD_DOG"),
    (r"\bhollow (rocks?|holds?|body)\b", "HOLLOW_ROCK"),
    (r"\bdragon flags?\b", "DRAGON_FLAG"),
    (r"\bside bends?\b", {_D: "DUMBBELL_SIDE_BEND", _C: "CABLE_SIDE_BEND", "*": "SIDE_BEND"}),
    # --- Dips & push-ups (before "bench" so "bench dip" isn't a bench press)
    (r"\bbench dips?\b", "BENCH_DIP"),
    (r"\bring dips?\b", "RING_DIP"),
    (r"\bassisted dips?\b", "ASSISTED_CHEST_DIP"),
    (r"\bweighted dips?\b", "WEIGHTED_CHEST_DIP"),
    (r"\bchest dips?\b", "CHEST_DIP"),
    (r"\btriceps? dips?\b", "TRICEP_DIP"),
    (r"\bdips?\b", {_M: "SEATED_DIP_MACHINE", "*": "BODY_WEIGHT_DIP"}),
    (r"\bdiamond push ?ups?\b", "DIAMOND_PUSH_UP"),
    (r"\bincline push ?ups?\b", "INCLINE_PUSH_UP"),
    (r"\bdecline push ?ups?\b", "DECLINE_PUSH_UP"),
    (r"\bpike push ?ups?\b", "PIKE_PUSH_UP"),
    (r"\bhandstand push ?ups?\b", "HANDSTAND_PUSH_UP"),
    (r"\bpush ?ups?\b", "PUSH_UP_GENERIC"),
    # --- Chest presses
    (r"\bclose grip bench( press)?\b", {_D: "CLOSE_GRIP_DUMBBELL_CHEST_PRESS",
                                        "*": "CLOSE_GRIP_BARBELL_BENCH_PRESS"}),
    (r"\bwide grip bench( press)?\b", "WIDE_GRIP_BARBELL_BENCH_PRESS"),
    (r"\bpaused? bench( press)?\b", "PAUSED_BENCH_PRESS"),
    (r"\bsmith (machine )?incline\b", "SMITH_MACHINE_INCLINE_BENCH_PRESS"),
    (r"\bincline (bench|press|chest press|bench press)\b|\bincline \w+ (bench|press)\b",
     {_B: "INCLINE_BARBELL_BENCH_PRESS", _D: "INCLINE_DUMBBELL_BENCH_PRESS", _M: "MACHINE_INCLINE_CHEST_PRESS",
      "*": "BENCH_PRESS_GENERIC"}),
    (r"\bdecline (bench|press|chest press|bench press)\b|\bdecline \w+ (bench|press)\b",
     {_D: "DECLINE_DUMBBELL_BENCH_PRESS", _M: "MACHINE_DECLINE_BENCH_PRESS", "*": "BENCH_PRESS_GENERIC"}),
    (r"\bfloor press(es)?\b", {_B: "BARBELL_FLOOR_PRESS", _D: "DUMBBELL_FLOOR_PRESS", "*": "FLOOR_BENCH_PRESS"}),
    (r"\bchest press(es)?\b", {_M: "MACHINE_CHEST_PRESS", _D: "DUMBBELL_BENCH_PRESS", "*": "CHEST_PRESS"}),
    (r"\bbench\b", {_B: "BARBELL_BENCH_PRESS", _D: "DUMBBELL_BENCH_PRESS", _M: "MACHINE_CHEST_PRESS",
                    "*": "BENCH_PRESS_GENERIC"}),
    # --- Triceps (before shoulder press so "JM press"/"overhead triceps" don't become presses)
    (r"\bjm press(es)?\b", "JM_PRESS"),
    (r"\bsingle arm (triceps? )?(push|press) ?downs?\b", "CABLE_SINGLE_ARM_TRICEPS_PUSHDOWN"),
    (r"\b(triceps? )?(push|press) ?downs?\b", {_C: "CABLE_TRICEPS_PUSHDOWN", "*": "TRICEPS_PRESSDOWN"}),
    (r"\b(skull ?crushers?|lying triceps? extensions?)\b", {_D: "DUMBBELL_SKULLCRUSHER", "*": "SKULL_CRUSHER"}),
    (r"\boverhead triceps? extensions?\b|\btriceps? overhead extensions?\b",
     {_C: "CABLE_OVERHEAD_TRICEPS_EXTENSION", _D: "OVERHEAD_DUMBBELL_TRICEPS_EXTENSION",
      _B: "SEATED_BARBELL_OVERHEAD_TRICEPS_EXTENSION", "*": "TRICEPS_EXTENSION_GENERIC"}),
    (r"\b(triceps? )?kickbacks?\b", "DUMBBELL_KICKBACK"),
    (r"\btriceps? extensions?\b", {_M: "MACHINE_TRICEP_EXTENSION", _C: "CABLE_OVERHEAD_TRICEPS_EXTENSION",
                                   _D: "DUMBBELL_SINGLE_ARM_TRICEP_EXTENSION", "*": "TRICEPS_EXTENSION_GENERIC"}),
    # --- Shoulders
    (r"\barnold press(es)?\b", "ARNOLD_PRESS"),
    (r"\bpush press(es)?\b", {_B: "BARBELL_PUSH_PRESS", _D: "DUMBBELL_PUSH_PRESS", "*": "PUSH_PRESS"}),
    (r"\bz press(es)?\b", "Z_PRESS"),
    (r"\bsmith (machine )?(overhead|shoulder|military) press\b", "SMITH_MACHINE_OVERHEAD_PRESS"),
    (r"\bseated (dumbbell |db )?(overhead|shoulder|military) press\b",
     {_D: "SEATED_DUMBBELL_SHOULDER_PRESS", _B: "SEATED_BARBELL_PRESS", _M: "MACHINE_SEATED_SHOULDER_PRESS",
      "*": "SHOULDER_PRESS_GENERIC"}),
    (r"\b(overhead|shoulder|military|strict|standing) press(es)?\b|\bohp\b",
     {_B: "OVERHEAD_BARBELL_PRESS", _D: "OVERHEAD_DUMBBELL_PRESS", _M: "MACHINE_SEATED_SHOULDER_PRESS",
      "*": "SHOULDER_PRESS_GENERIC"}),
    (r"\b(rear delt|reverse) (flye?s?|flies|raises?)\b", {_C: "CABLE_REAR_DELT_FLY",
                                                          _M: "MACHINE_REAR_DELT_REVERSE_FLY",
                                                          "*": "DUMBBELL_REAR_DELT_FLY"}),
    (r"\bface ?pulls?\b", "FACE_PULL"),
    (r"\bupright rows?\b", {_B: "BARBELL_UPRIGHT_ROW", _C: "CABLE_UPRIGHT_ROW", _K: "KETTLEBELL_UPRIGHT_ROW",
                            "*": "SHRUG_GENERIC"}),
    (r"\bshrugs?\b", {_B: "BARBELL_SHRUG", _D: "DUMBBELL_SHRUG", "*": "SHRUG_GENERIC"}),
    (r"\bseated (dumbbell |db )?lateral raises?\b", "SEATED_DUMBBELL_LATERAL_RAISE"),
    (r"\b(lateral|side) raises?\b", {_C: "CABLE_LATERAL_RAISE", "*": "LATERAL_RAISE_GENERIC"}),
    (r"\bplate front raises?\b", "PLATE_FRONT_RAISE"),
    (r"\bfront raises?\b", "FRONT_RAISE"),
    # --- Chest flyes
    (r"\b(pec deck|butterfly)\b", "PEC_DECK_BUTTERFLY"),
    (r"\bincline cable (flye?s?|flies|crossovers?)\b", "INCLINE_CABLE_FLY"),
    (r"\blow (to high )?cable (flye?s?|flies|crossovers?)\b", "LOW_CABLE_FLY_CROSSOVERS"),
    (r"\bcrossovers?\b", "CABLE_CROSSOVER"),
    (r"\bincline (dumbbell |db )?(flye?s?|flies)\b", "INCLINE_DUMBBELL_FLYE"),
    (r"\b(flye?s?|flies)\b", {_D: "DUMBBELL_FLYE", _C: "CABLE_CROSSOVER", _M: "MACHINE_CHEST_FLY",
                              _BAND: "BAND_CHEST_FLY", _K: "KETTLEBELL_FLYE", "*": "FLYE_GENERIC"}),
    # --- Vertical pulls
    (r"\bstraight arm (pull ?downs?|pulldowns?)\b", "STRAIGHT_ARM_PULLDOWN"),
    (r"\bclose grip (lat )?pull ?downs?\b", "CABLE_LAT_PULLDOWN_CLOSE_GRIP"),
    (r"\bsingle arm (lat )?pull ?downs?\b", "SINGLE_ARM_LAT_PULLDOWN"),
    (r"\b(underhand|reverse grip|supinated) (lat )?pull ?downs?\b", "UNDERHAND_LAT_PULLDOWN"),
    (r"\bneutral grip (lat )?pull ?downs?\b", "NEUTRAL_GRIP_LAT_PULLDOWN"),
    (r"\b(lat )?pull ?downs?\b", "LAT_PULLDOWN"),
    (r"\bassisted chin ?ups?\b", "ASSISTED_CHIN_UP"),
    (r"\bweighted chin ?ups?\b", "WEIGHTED_CHIN_UP"),
    (r"\bclose grip chin ?ups?\b", "CLOSE_GRIP_CHIN_UP"),
    (r"\bassisted pull ?ups?\b", "MACHINE_ASSISTED_PULL_UP"),
    (r"\bneutral grip pull ?ups?\b", "NEUTRAL_GRIP_PULL_UP"),
    (r"\bwide (grip )?pull ?ups?\b", "WIDE_PULL_UP"),
    (r"\bchest to bar( pull ?ups?)?\b", "CHEST_TO_BAR_PULL_UP"),
    (r"\bmuscle ?ups?\b", "MUSCLE_UP"),
    (r"\b(pull ?ups?|chin ?ups?)\b", "PULL_UP_GENERIC"),
    # --- Horizontal pulls
    (r"\bt ?bar rows?\b", "T_BAR_ROW"),
    (r"\bseal rows?\b", "SEAL_ROW"),
    (r"\bmeadows rows?\b", "MEADOWS_ROW"),
    (r"\blandmine rows?\b", "LANDMINE_ROW"),
    (r"\brenegade rows?\b", "RENEGADE_ROW"),
    (r"\b(inverted|ring|bodyweight) rows?\b", "INVERTED_ROW"),
    (r"\bchest supported rows?\b", {_M: "MACHINE_CHEST_SUPPORTED_ROW", "*": "CHEST_SUPPORTED_ROW"}),
    (r"\b(reverse grip|underhand) (barbell )?rows?\b", "REVERSE_GRIP_BARBELL_ROW"),
    (r"\bpendlay rows?\b", "BENT_OVER_BARBELL_ROW"),
    (r"\bseated (cable )?rows?\b", {_M: "MACHINE_SEATED_ROW", "*": "SEATED_CABLE_ROW"}),
    (r"\brows?\b", {_B: "BENT_OVER_BARBELL_ROW", _D: "DUMBBELL_ROW", _C: "SEATED_CABLE_ROW",
                    _M: "MACHINE_SEATED_ROW", _K: "KETTLEBELL_ROW", _BW: "INVERTED_ROW", "*": "ROW_GENERIC"}),
    (r"\bpullovers?\b", {_M: "MACHINE_PULLOVER", "*": "DUMBBELL_PULLOVER"}),
    # --- Biceps & forearms
    (r"\breverse wrist curls?\b", {_B: "BARBELL_REVERSE_WRIST_CURL", "*": "DUMBBELL_REVERSE_WRIST_CURL"}),
    (r"\bwrist curls?\b", {_B: "BARBELL_WRIST_CURL", "*": "DUMBBELL_WRIST_CURL"}),
    (r"\bwrist rollers?\b", "WRIST_ROLLER"),
    (r"\bhammer curls?\b", {_C: "CABLE_HAMMER_CURL", "*": "DUMBBELL_HAMMER_CURL"}),
    (r"\bpreacher curls?\b", {_M: "PREACHER_CURL_MACHINE", "*": "EZ_BAR_PREACHER_CURL"}),
    (r"\bconcentration curls?\b", "CONCENTRATION_CURL"),
    (r"\bspider curls?\b", "SPIDER_CURL"),
    (r"\bbayesian curls?\b", "BAYESIAN_CURL"),
    (r"\bzottman curls?\b", "DUMBBELL_ZOTTMAN_CURL"),
    (r"\bdrag curls?\b", "DRAG_CURL"),
    (r"\bincline (dumbbell |db )?curls?\b", "INCLINE_DUMBBELL_BICEPS_CURL"),
    (r"\breverse curls?\b", {_C: "REVERSE_CABLE_CURLS", "*": "BARBELL_REVERSE_CURL"}),
    (r"\bez ?bar curls?\b", "STANDING_EZ_BAR_BICEPS_CURL"),
    (r"\bcurls?\b", {_B: "BARBELL_BICEPS_CURL", _D: "STANDING_DUMBBELL_BICEPS_CURL", _C: "CABLE_BICEPS_CURL",
                     _M: "MACHINE_BICEP_CURL", _K: "KETTLEBELL_BICEPS_CURL", "*": "CURL_GENERIC"}),
]


def _normalize(name: str) -> str:
    key = name.strip().lower()
    key = re.sub(r"['’`]", "", key)  # "farmer's" -> "farmers"
    key = re.sub(r"[^a-z0-9&]+", " ", key)  # punctuation/hyphens -> spaces ("push-up" -> "push up")
    key = re.sub(r"\b(dbs?)\b", "dumbbell", key)
    key = re.sub(r"\b(bbs?)\b", "barbell", key)
    key = re.sub(r"\b(kbs?)\b", "kettlebell", key)
    key = re.sub(r"\bsl\b", "single leg", key)
    key = re.sub(r"\bsingle legged\b|\bone leg(ged)?\b", "single leg", key)
    key = re.sub(r"\bone arm(ed)?\b|\bsingle armed\b", "single arm", key)
    key = re.sub(r"\btricep\b", "triceps", key)
    return re.sub(r"\s+", " ", key).strip()


_COMPILED = [(re.compile(pattern), target) for pattern, target in _RULES]


@lru_cache(maxsize=1024)
def strava_exercise_type(name: str, equipment: str | None = None) -> str:
    """Best Strava `exercise_type` for an exercise name and its (effective) equipment value."""
    key = _normalize(name)
    for pattern, target in _COMPILED:
        if not pattern.search(key):
            continue
        if isinstance(target, str):
            return target
        return target.get(equipment or "", target["*"])
    return FALLBACK_EXERCISE_TYPE


def all_mapped_exercise_types() -> set[str]:
    """Every value the mapping can produce (for validating against Strava's list in tests)."""
    out = {FALLBACK_EXERCISE_TYPE}
    for _, target in _RULES:
        out.update([target] if isinstance(target, str) else target.values())
    return out
