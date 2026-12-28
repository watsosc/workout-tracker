/** Cached loading of the exercise picker's data (shared by every picker on the page). */
import type { CatalogExercise, KnownExercise } from '$lib/types';
import { fetchExerciseCatalog, fetchExercises } from '$lib/workout-api';

let catalogPromise: Promise<CatalogExercise[]> | null = null;
let knownPromise: Promise<KnownExercise[]> | null = null;

/** Strava's exercise list. Fixed for the life of the page, so fetched once. */
export function loadExerciseCatalog(): Promise<CatalogExercise[]> {
	catalogPromise ??= fetchExerciseCatalog().catch((error) => {
		catalogPromise = null; // let the next picker retry
		throw error;
	});
	return catalogPromise;
}

/** Exercises that already exist. Pass `refresh` after creating new ones. */
export function loadKnownExercises(refresh = false): Promise<KnownExercise[]> {
	if (refresh) knownPromise = null;
	knownPromise ??= fetchExercises().catch((error) => {
		knownPromise = null;
		throw error;
	});
	return knownPromise;
}

/** Call after saving a plan/workout that may have created exercises. */
export function invalidateKnownExercises(): void {
	knownPromise = null;
}
