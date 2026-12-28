# backend

Python GraphQL API for workout tracking.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install .
uvicorn app.main:app --reload
```

## Environment variables

- `DATABASE_URL` (default: `sqlite:///./workout.db`)
- `DEFAULT_USER_NAME` (currently informational)
- `STRAVA_CLIENT_ID` (optional, required to enable Strava OAuth/export)
- `STRAVA_CLIENT_SECRET` (optional, required to enable Strava OAuth/export)
- `STRAVA_REDIRECT_URI` (optional, required to enable Strava OAuth/export)
- `STRAVA_SCOPES` (optional, default: `activity:write,read`)

## Exercise catalog (Strava exercise types)

Every exercise is linked to one of Strava's ~650 strength-training exercise types
(`app/data/strava_exercise_types.json`, from https://developers.strava.com/docs/uploads/), which is
what its sets are uploaded to Strava as. The list is synced into the catalog tables at startup;
there is nothing to run by hand.

- Picking a catalog exercise uses its name (e.g. "Barbell Back Squat").
- Any other name is a custom exercise, linked to `TOTAL_BODY_GENERIC`.
- Exercises that existed before the catalog keep their names and were linked once to the closest
  type (`app/strava_exercises.py`), e.g. "Squat" -> Barbell Back Squat. The Strava name is then
  shown as a label beside the custom name.

GraphQL:
- `exerciseCatalog` - the whole list (clients cache it; iOS uses it offline)
- `exercises { name stravaExerciseType stravaName stravaLabel }`
- `exerciseCatalogSearch(query:, limit:)`, `exerciseCatalogItem(catalogItemId:)`
- `linkExerciseToCatalog(exerciseId:, catalogItemId:)` - change an exercise's Strava type

## Sign-in

`python -m app.manage set-password` sets the login (username + password, scrypt-hashed in the DB).
Until then the API is open. See the root README for details.

## Tests

```bash
pip install '.[dev]'
python -m pytest
```

## Notes

- Single default user is created automatically (`id=1`).
- Schema is user-scoped, so auth can be added later without table redesign.
- Includes protocol-aware progression engine (`BASIC`, `GZCLP_T1`, `GZCLP_T2`, `GZCLP_T3`).
- Use `setExerciseOneRepMax` when T1/T2 triggers a new-1RM requirement after repeated failures.
