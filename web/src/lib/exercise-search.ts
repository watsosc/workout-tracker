/**
 * Exercise picking: search the user's existing exercises and Strava's exercise catalog, with a
 * fallback to a custom name. Pure functions so they can be unit-tested.
 *
 * Rules (mirrors the backend, see backend/app/exercise_catalog.py):
 * - Picking a Strava exercise uses its name ("Barbell Back Squat") and uploads as that type.
 * - Any other name is a custom exercise, uploaded to Strava as Total Body (Generic).
 * - An existing exercise with its own name shows its Strava name as a label ("Squat" ·
 *   Barbell Back Squat). Its Strava entry is hidden from results so picking it reuses the
 *   existing exercise (and its history) instead of creating a second one.
 */
import type { CatalogExercise, KnownExercise } from '$lib/types';

export const CUSTOM_STRAVA_TYPE = 'TOTAL_BODY_GENERIC';
export const CUSTOM_STRAVA_NAME = 'Total Body (Generic)';

export type ExerciseChoice =
	| {
			kind: 'known';
			name: string;
			label: string | null;
			category: string | null;
	  }
	| { kind: 'catalog'; name: string; category: string | null }
	| { kind: 'custom'; name: string };

export function normalizeExerciseName(value: string): string {
	return value
		.toLowerCase()
		.replace(/['’`]/g, '')
		.replace(/[^a-z0-9]+/g, ' ')
		.trim();
}

function words(value: string): string[] {
	const key = normalizeExerciseName(value);
	return key ? key.split(' ') : [];
}

/** Every query word is the start of some word in `haystack`. */
function allPrefixMatch(queryWords: string[], haystack: string[]): boolean {
	return queryWords.every((q) => haystack.some((w) => w.startsWith(q)));
}

/** Lower is better; null = no match. */
function score(
	query: string,
	queryWords: string[],
	name: string,
	alsoMatch: string[],
	category: string | null
): number | null {
	const key = normalizeExerciseName(name);
	if (key === query) return 0;
	if (alsoMatch.some((a) => normalizeExerciseName(a) === query)) return 1;
	if (key.startsWith(query)) return 2;
	if (allPrefixMatch(queryWords, words(name))) return 3;
	if (alsoMatch.some((a) => allPrefixMatch(queryWords, words(a)))) return 4;
	if (allPrefixMatch(queryWords, [...words(name), ...words(category ?? '')])) return 5;
	return null;
}

function categoryByType(catalog: CatalogExercise[]): Map<string, string | null> {
	return new Map(catalog.map((c) => [c.sourceExerciseId, c.movementCategory]));
}

/** Strava types already represented by an existing exercise (except the shared custom type). */
function claimedTypes(known: KnownExercise[]): Set<string> {
	return new Set(
		known
			.map((k) => k.stravaExerciseType)
			.filter((t): t is string => !!t && t !== CUSTOM_STRAVA_TYPE)
	);
}

function knownChoice(k: KnownExercise, categories: Map<string, string | null>): ExerciseChoice {
	return {
		kind: 'known',
		name: k.name,
		label: k.stravaLabel,
		category: k.stravaExerciseType ? (categories.get(k.stravaExerciseType) ?? null) : null
	};
}

/**
 * Ranked choices for what's typed. Existing exercises rank ahead of catalog entries that match
 * equally well. A custom option is appended unless the text exactly names something.
 */
export function searchExercises(
	rawQuery: string,
	known: KnownExercise[],
	catalog: CatalogExercise[],
	limit = 50
): ExerciseChoice[] {
	const query = normalizeExerciseName(rawQuery);
	if (!query) return [];
	const queryWords = query.split(' ');
	const categories = categoryByType(catalog);
	const claimed = claimedTypes(known);

	type Ranked = {
		choice: ExerciseChoice;
		rank: [number, number, number, string];
	};
	const ranked: Ranked[] = [];

	for (const k of known) {
		const s = score(query, queryWords, k.name, k.stravaName ? [k.stravaName] : [], null);
		if (s === null) continue;
		ranked.push({
			choice: knownChoice(k, categories),
			rank: [s, 0, k.name.length, k.name.toLowerCase()]
		});
	}
	for (const c of catalog) {
		if (claimed.has(c.sourceExerciseId)) continue;
		if (known.some((k) => normalizeExerciseName(k.name) === normalizeExerciseName(c.canonicalName)))
			continue;
		const s = score(query, queryWords, c.canonicalName, c.aliases, c.movementCategory);
		if (s === null) continue;
		ranked.push({
			choice: {
				kind: 'catalog',
				name: c.canonicalName,
				category: c.movementCategory
			},
			rank: [s, 1, c.canonicalName.length, c.canonicalName.toLowerCase()]
		});
	}

	ranked.sort((a, b) => {
		for (let i = 0; i < 3; i += 1) {
			const d = (a.rank[i] as number) - (b.rank[i] as number);
			if (d !== 0) return d;
		}
		return a.rank[3].localeCompare(b.rank[3]);
	});

	const choices = ranked.slice(0, limit).map((r) => r.choice);
	const exact = choices.some((c) => normalizeExerciseName(c.name) === query);
	if (!exact) choices.push({ kind: 'custom', name: rawQuery.trim() });
	return choices;
}

export type ExerciseGroup = { title: string; choices: ExerciseChoice[] };

/** Everything, for browsing with nothing typed: your exercises, then Strava's by category. */
export function browseExercises(
	known: KnownExercise[],
	catalog: CatalogExercise[]
): ExerciseGroup[] {
	const categories = categoryByType(catalog);
	const claimed = claimedTypes(known);
	const knownNames = new Set(known.map((k) => normalizeExerciseName(k.name)));
	const groups: ExerciseGroup[] = [];
	if (known.length > 0) {
		groups.push({
			title: 'Your exercises',
			choices: [...known]
				.sort((a, b) => a.name.localeCompare(b.name))
				.map((k) => knownChoice(k, categories))
		});
	}
	const byCategory = new Map<string, ExerciseChoice[]>();
	for (const c of catalog) {
		if (claimed.has(c.sourceExerciseId) || knownNames.has(normalizeExerciseName(c.canonicalName)))
			continue;
		const title = c.movementCategory ?? 'Other';
		if (!byCategory.has(title)) byCategory.set(title, []);
		byCategory.get(title)!.push({
			kind: 'catalog',
			name: c.canonicalName,
			category: c.movementCategory
		});
	}
	for (const [title, choices] of byCategory) groups.push({ title: `Strava · ${title}`, choices });
	return groups;
}

/** One line explaining what a typed/picked name will be (shown under the input). */
export function describeExerciseName(
	value: string,
	known: KnownExercise[],
	catalog: CatalogExercise[]
): string | null {
	const key = normalizeExerciseName(value);
	if (!key) return null;
	const k = known.find((e) => normalizeExerciseName(e.name) === key);
	if (k) {
		if (k.stravaLabel) return `Strava: ${k.stravaLabel}`;
		return k.stravaName ? 'Strava exercise' : null;
	}
	const c = catalog.find((e) => normalizeExerciseName(e.canonicalName) === key);
	if (c) return c.movementCategory ? `Strava exercise · ${c.movementCategory}` : 'Strava exercise';
	return `Custom exercise · Strava: ${CUSTOM_STRAVA_NAME}`;
}

/**
 * Name to pre-fill for a template exercise given as Strava types (in order of preference): an
 * existing exercise linked to any of them (keeps its history), else the first type's Strava
 * name, else `fallback` (e.g. if the catalog couldn't be loaded).
 */
export function templateExerciseName(
	types: string[],
	fallback: string,
	known: KnownExercise[],
	catalog: CatalogExercise[]
): string {
	for (const type of types) {
		const linked = known
			.filter((k) => k.stravaExerciseType === type)
			.sort((a, b) => a.id - b.id)[0];
		if (linked) return linked.name;
	}
	return catalog.find((c) => c.sourceExerciseId === types[0])?.canonicalName ?? fallback;
}
