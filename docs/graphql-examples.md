# GraphQL examples

Endpoint: `POST /graphql`

You can run these from GraphiQL at `http://127.0.0.1:8000/graphql`.

> Notes
> - Backend stores canonical weights in **kg**.
> - GraphQL field names are camelCase.
> - For `addExerciseToActivePlan`, `baseline1rmKg` is required for `GZCLP_T1/GZCLP_T2`, optional for `GZCLP_T3/BASIC`.

---

## 1) Dashboard

```graphql
query Dashboard {
  dashboard {
    status {
      planRunId
      planName
      week
      workoutIndex
      lastWorkoutAt
      daysSinceLastWorkout
      needsNew1rmExercises
    }
    baselines {
      exerciseId
      exerciseName
      baseline1rmKg
    }
    resetBaselines {
      exerciseId
      exerciseName
      baseline1rmKg
    }
  }
}
```

---

## 2) Active plan

```graphql
query ActivePlan {
  activePlan {
    id
    name
    totalWeeks
    daysPerWeek
    currentWeek
    currentWorkoutIndex
    workouts {
      id
      name
      sequenceIndex
      exercises {
        id
        exerciseId
        exerciseName
        sets
        reps
        targetWeightKg
        progressionType
        progressionProtocol
        tier
        progressionValue
        trainingMaxRatio
        amrapLastSet
      }
    }
  }
}
```

---

## 3) Seed a plan (example: 2-day GZCLP)

```graphql
mutation SeedPlan($inputPlanName: String!, $exercises: [SeedExerciseInput!]!, $workouts: [SeedPlanWorkoutInput!]!, $daysPerWeek: Int) {
  seedPlan(
    planName: $inputPlanName
    totalWeeks: null
    exercises: $exercises
    workouts: $workouts
    daysPerWeek: $daysPerWeek
  ) {
    ok
    planId
    planRunId
  }
}
```

Variables:

```json
{
  "inputPlanName": "GZCLP",
  "daysPerWeek": 2,
  "exercises": [
    { "name": "Squat", "baseline1rmKg": 120 },
    { "name": "Bench Press", "baseline1rmKg": 90 },
    { "name": "Lat Pulldown", "baseline1rmKg": 70 }
  ],
  "workouts": [
    {
      "name": "Day 1",
      "sequenceIndex": 0,
      "exercises": [
        {
          "exerciseName": "Squat",
          "sets": 5,
          "reps": 3,
          "targetWeightKg": 0,
          "progressionType": "LINEAR_KG",
          "progressionProtocol": "GZCLP_T1",
          "tier": "T1",
          "progressionValue": 2.5,
          "weightIncrementKg": 2.5
        },
        {
          "exerciseName": "Bench Press",
          "sets": 3,
          "reps": 10,
          "targetWeightKg": 0,
          "progressionType": "LINEAR_KG",
          "progressionProtocol": "GZCLP_T2",
          "tier": "T2",
          "progressionValue": 2.5,
          "weightIncrementKg": 2.5
        },
        {
          "exerciseName": "Lat Pulldown",
          "sets": 3,
          "reps": 15,
          "targetWeightKg": 35,
          "progressionType": "LINEAR_KG",
          "progressionProtocol": "GZCLP_T3",
          "tier": "T3",
          "progressionValue": 2.5,
          "weightIncrementKg": 2.5
        }
      ]
    },
    {
      "name": "Day 2",
      "sequenceIndex": 1,
      "exercises": [
        {
          "exerciseName": "Bench Press",
          "sets": 5,
          "reps": 3,
          "targetWeightKg": 0,
          "progressionType": "LINEAR_KG",
          "progressionProtocol": "GZCLP_T1",
          "tier": "T1",
          "progressionValue": 2.5,
          "weightIncrementKg": 2.5
        }
      ]
    }
  ]
}
```

---

## 4) Start workout

```graphql
mutation StartWorkout {
  startWorkout {
    id
    status
    startedAt
    entries {
      id
      exerciseId
      exerciseName
      plannedSets
      plannedReps
      plannedWeightKg
      sets {
        id
        setIndex
        targetReps
        isAmrap
        repsCompleted
        weightKg
        completed
      }
    }
  }
}
```

Optional: start a specific day by `planWorkoutId`:

```graphql
mutation StartWorkoutForDay($planWorkoutId: Int!) {
  startWorkout(planWorkoutId: $planWorkoutId) {
    id
    status
  }
}
```

---

## 5) Active workout session

```graphql
query ActiveWorkoutSession {
  activeWorkoutSession {
    id
    status
    startedAt
    finishedAt
    entries {
      id
      exerciseName
      plannedSets
      plannedReps
      plannedWeightKg
      sets {
        id
        setIndex
        targetReps
        isAmrap
        repsCompleted
        weightKg
        completed
        completedAt
      }
    }
  }
}
```

---

## 6) Complete one set (saved immediately)

```graphql
mutation CompleteSet(
  $sessionSetId: Int!
  $repsCompleted: Int!
  $weightKg: Float
  $durationSeconds: Int
) {
  completeSet(
    sessionSetId: $sessionSetId
    repsCompleted: $repsCompleted
    weightKg: $weightKg
    durationSeconds: $durationSeconds
  ) {
    id
    setIndex
    targetReps
    isAmrap
    repsCompleted
    weightKg
    durationSeconds
    completed
    completedAt
  }
}
```

---

## 7) Finish workout

```graphql
mutation FinishWorkout($sessionId: Int!, $timeZone: String, $utcOffsetSeconds: Int) {
  finishWorkout(sessionId: $sessionId, timeZone: $timeZone, utcOffsetSeconds: $utcOffsetSeconds) {
    id
    status
    startedAt
    finishedAt
  }
}
```

`timeZone` (IANA name, e.g. `"America/New_York"`) and `utcOffsetSeconds` (e.g. `-18000`) are
optional and describe where the client was when the workout was completed. They're stored on the
session and used for local start times (e.g. on Strava). `logWorkout`'s `LogWorkoutInput` accepts
the same two fields.

---

## 8) Workout history (now includes exercise breakdown + volume)

```graphql
query WorkoutHistory($limit: Int!) {
  workoutHistory(limit: $limit) {
    sessionId
    planRunId
    finishedAt
    planWorkoutName
    workoutSequenceIndex
    totalSets
    completedSets
    totalVolumeKg
    exercises {
      exerciseId
      exerciseName
      completedSets
      totalReps
      topWeightKg
    }
  }
}
```

---

## 9) Exercise progress points (for charts)

```graphql
query ExerciseProgress($exerciseId: Int!, $limit: Int!) {
  exerciseProgress(exerciseId: $exerciseId, limit: $limit) {
    date
    topWeightKg
    estimated1rmKg
  }
}
```

---

## 10) Add day / remove day

```graphql
mutation AddDay($dayName: String) {
  addDayToActivePlan(dayName: $dayName) {
    ok
    message
  }
}
```

```graphql
mutation RemoveDay($sequenceIndex: Int!) {
  removeDayFromActivePlan(sequenceIndex: $sequenceIndex) {
    ok
    message
  }
}
```

---

## 11) Add exercise to active plan

### 11a) GZCLP T1/T2 (baseline required)

```graphql
mutation AddExercise($input: AddExerciseToActivePlanInput!) {
  addExerciseToActivePlan(input: $input) {
    ok
    message
  }
}
```

Variables:

```json
{
  "input": {
    "workoutSequenceIndex": 0,
    "exerciseName": "Overhead Press",
    "baseline1rmKg": 70,
    "sets": 5,
    "reps": 3,
    "targetWeightKg": 0,
    "progressionType": "LINEAR_KG",
    "progressionProtocol": "GZCLP_T1",
    "progressionValue": 2.5,
    "weightIncrementKg": 2.5
  }
}
```

### 11b) GZCLP T3/BASIC (start weight required, baseline optional)

```json
{
  "input": {
    "workoutSequenceIndex": 0,
    "exerciseName": "Tricep Pressdowns",
    "baseline1rmKg": null,
    "sets": 3,
    "reps": 15,
    "targetWeightKg": 25,
    "progressionType": "LINEAR_KG",
    "progressionProtocol": "GZCLP_T3",
    "progressionValue": 2.5,
    "weightIncrementKg": 2.5
  }
}
```

---

## 12) Move / remove exercise in active plan

```graphql
mutation MoveExercise($planExerciseId: Int!, $targetWorkoutSequenceIndex: Int!) {
  moveExerciseToDay(
    planExerciseId: $planExerciseId
    targetWorkoutSequenceIndex: $targetWorkoutSequenceIndex
  ) {
    ok
    message
  }
}
```

```graphql
mutation RemoveExercise($planExerciseId: Int!) {
  removeExerciseFromActivePlan(planExerciseId: $planExerciseId) {
    ok
    message
  }
}
```

---

## 13) Set explicit 1RM

```graphql
mutation SetOneRepMax($exerciseId: Int!, $oneRepMaxKg: Float!) {
  setExerciseOneRepMax(exerciseId: $exerciseId, oneRepMaxKg: $oneRepMaxKg) {
    ok
    message
  }
}
```

---

## 14) Reset progression to saved plan-start baselines

```graphql
mutation Reset($baselineOverrides: [BaselineInput!]) {
  resetToBaseline(baselineOverrides: $baselineOverrides) {
    ok
    message
    updatedExerciseCount
  }
}
```

Example override payload:

```json
{
  "baselineOverrides": [
    { "exerciseId": 1, "baseline1rmKg": 95 }
  ]
}
```

`trainingMaxRatio` is still accepted by the API for compatibility, but normal app usage uses saved plan-start baselines + optional overrides.

---

## 15) Delete active plan

```graphql
mutation DeletePlan {
  deleteActivePlan {
    ok
    message
  }
}
```

---

## 16) Exercise catalog autocomplete search

```graphql
query ExerciseCatalogSearch($query: String!, $limit: Int!) {
  exerciseCatalogSearch(query: $query, limit: $limit) {
    catalogItemId
    canonicalName
    equipmentType
    matchedAlias
    source
  }
}
```

Variables:

```json
{
  "query": "press",
  "limit": 12
}
```

---

## 17) Exercise catalog item + linking existing exercise

```graphql
query ExerciseCatalogItem($catalogItemId: Int!) {
  exerciseCatalogItem(catalogItemId: $catalogItemId) {
    id
    source
    sourceExerciseId
    canonicalName
    equipmentType
    movementCategory
    primaryMuscle
  }
}
```

```graphql
mutation LinkExerciseToCatalog($exerciseId: Int!, $catalogItemId: Int) {
  linkExerciseToCatalog(exerciseId: $exerciseId, catalogItemId: $catalogItemId) {
    ok
    message
  }
}
```

Set `catalogItemId` to `null` to unlink.

---

## 18) Strava connection status

```graphql
query StravaConnection {
  stravaConnection {
    configured
    connected
    athleteId
    athleteUsername
    scope
    expiresAt
    autoSendOnFinish
  }
}
```

---

## 19) Start Strava OAuth + connect callback

```graphql
mutation StartStravaAuth {
  startStravaAuth {
    ok
    authUrl
    message
  }
}
```

Open `authUrl` in the browser. After Strava redirects back to your app (with `code` + `state` query params), exchange via:

```graphql
mutation ConnectStrava($code: String!, $state: String!) {
  connectStrava(code: $code, state: $state) {
    ok
    message
  }
}
```

---

## 20) Toggle auto-send on workout finish (default: off)

```graphql
mutation SetStravaAutoSendOnFinish($enabled: Boolean!) {
  setStravaAutoSendOnFinish(enabled: $enabled) {
    ok
    message
  }
}
```

---

## 21) Send completed workout to Strava

```graphql
mutation SendWorkoutToStrava($sessionId: Int!) {
  sendWorkoutToStrava(sessionId: $sessionId) {
    ok
    message
    activityId
    activityUrl
  }
}
```

Behavior:
- Workouts with completed sets are sent as a Strava **JSON strength-training upload**
  (`data_type=json`, `sport_type=WeightTraining`): each set carries a Strava `exercise_type`,
  reps and weight (kg, as logged, i.e. per hand for paired dumbbells), in the order completed.
  Heart-rate samples, if any, go in the `heartrate` stream. Each set's type is the Strava type its
  exercise is linked to (custom exercises are `TOTAL_BODY_GENERIC`; see "Exercise catalog" in
  `backend/README.md`).
- Workouts with no completed sets fall back to Strava **create activity** (no set data).
- Local start time uses the session's recorded time zone, else the user's most recent one, else UTC.

---

## 22) Disconnect Strava

```graphql
mutation DisconnectStrava {
  disconnectStrava {
    ok
    message
  }
}
```

---

## 23) Append heart-rate samples to a workout session

```graphql
mutation AppendHeartRateSamples($sessionId: Int!, $samples: [HeartRateSampleInput!]!) {
  appendHeartRateSamples(sessionId: $sessionId, samples: $samples) {
    ok
    message
    insertedCount
  }
}
```

Variables example:

```json
{
  "sessionId": 123,
  "samples": [
    { "recordedAt": "2026-08-05T18:22:01Z", "bpm": 112, "source": "GARMIN_BLE" },
    { "recordedAt": "2026-08-05T18:22:02Z", "bpm": 114, "source": "GARMIN_BLE" }
  ]
}
```

---

## 24) Read heart-rate samples for a workout session

```graphql
query SessionHeartRateSamples($sessionId: Int!, $limit: Int!) {
  sessionHeartRateSamples(sessionId: $sessionId, limit: $limit) {
    id
    sessionId
    recordedAt
    bpm
    source
  }
}
```

---

## 25) Records, milestones and goals overview

All records are derived from completed sets. `unit` (`lb` | `kg`) controls milestone ladders and labels.

```graphql
query ProgressOverview {
  progressOverview(unit: "lb", recentLimit: 20) {
    stats { totalWorkouts lifetimeVolumeKg bestWorkoutVolumeKg bestWorkoutAt achievementsLast30Days }
    exerciseRecords {
      exerciseName
      equipment          # effective: override or auto-detected
      equipmentOverride  # null = auto-detect
      heaviest { weightKg reps achievedAt }
      bestEstimated1rm { valueKg weightKg reps }
      repMaxes { reps weightKg }
    }
    goals { key source category title targetValue currentValue progress achieved achievedAt }
    recentAchievements { kind title detail achievedAt }
  }
}
```

---

## 26) Achievements for one workout (works mid-workout for live PRs)

```graphql
query SessionRecap($sessionId: Int!) {
  sessionRecap(sessionId: $sessionId, unit: "lb") {
    status
    totalVolumeKg
    achievements { key kind title detail goalKey }
    nextGoals { title currentValue targetValue progress }
  }
}
```

`workoutHistory(limit:, unit:)` also returns `achievements` per workout.

---

## 27) Custom goals

```graphql
mutation {
  createGoal(input: { kind: LIFT_WEIGHT, exerciseId: 1, targetValue: 225, targetReps: 5, unit: "lb", note: "Two plates for five" }) {
    ok
    message
    goal { key title progress }
  }
}
```

Kinds: `LIFT_WEIGHT` (needs `exerciseId`), `WORKOUT_VOLUME`, `LIFETIME_VOLUME`. Goals already satisfied by history are rejected.

```graphql
mutation { deleteGoal(goalId: 1) { ok message } }
```

---

## 28) Exercise equipment

Equipment is per exercise: `BARBELL`, `DUMBBELL`, `MACHINE`, `CABLE`, `KETTLEBELL`, `BODYWEIGHT`, `BAND`, `OTHER`.
When unset it is auto-detected from the linked catalog item or the exercise name. Barbell lifts get plate goals (135/225/315…).

```graphql
mutation { setExerciseEquipment(exerciseId: 5, equipment: DUMBBELL) { ok message } }
mutation { setExerciseEquipment(exerciseId: 5, equipment: null) { ok message } }   # back to auto-detect
```

`equipment` is also accepted on `SeedPlanWorkoutExerciseInput` and `AddExerciseToActivePlanInput`, and `activePlan` exercises return `equipment`, `equipmentAuto`, `equipmentOverride`.

---

## 29) Per-hand dumbbell weights

For `DUMBBELL` / `KETTLEBELL` exercises the logged weight can be per hand (two implements), in which case
all volume figures (records, workout/lifetime totals, history, analytics, Strava) count it twice.
Weight records and milestones stay per hand.

Defaults: dumbbells are per hand except single-implement moves (goblet, pullover); kettlebells are total
unless the name says "double". Other equipment is always total.

```graphql
mutation { setExerciseWeightPerHand(exerciseId: 7, perHand: false) { ok message } }   # null = default
```

Exposed as `weightPerHand` / `weightPerHandAuto` / `weightPerHandOverride` on `activePlan` exercises and
`progressOverview.exerciseRecords`; `weightPerHand` on session entries; `weightPerHand` + `volumeKg` on
`workoutHistory` exercises.

---

## Exercise catalog (Strava exercise types)

```graphql
query ExerciseCatalog {
  exerciseCatalog {
    sourceExerciseId   # Strava exercise_type, e.g. BARBELL_BACK_SQUAT
    canonicalName      # "Barbell Back Squat"
    movementCategory   # Strava's group, e.g. "Squat"
    equipmentType
    aliases
  }
}

query Exercises {
  exercises {
    id
    name                # your name, e.g. "Squat"
    stravaExerciseType  # BARBELL_BACK_SQUAT
    stravaName          # "Barbell Back Squat"
    stravaLabel         # stravaName when it differs from name, else null
  }
}
```

Creating an exercise by name (plans, `addExerciseToWorkout`, `swapExercise`, `logWorkout`) links
it to the catalog item with that exact name, or to `TOTAL_BODY_GENERIC` for any other name.
