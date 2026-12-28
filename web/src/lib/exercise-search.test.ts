import { describe, expect, it } from 'vitest';
import type { CatalogExercise, KnownExercise } from './types';
import {
	browseExercises,
	describeExerciseName,
	searchExercises,
	templateExerciseName
} from './exercise-search';

function cat(
	type: string,
	name: string,
	category: string,
	aliases: string[] = []
): CatalogExercise {
	return {
		sourceExerciseId: type,
		canonicalName: name,
		movementCategory: category,
		equipmentType: 'OTHER',
		aliases
	};
}

const catalog: CatalogExercise[] = [
	cat('BARBELL_BACK_SQUAT', 'Barbell Back Squat', 'Squat', ['Squat', 'Back Squat']),
	cat('BARBELL_FRONT_SQUAT', 'Barbell Front Squat', 'Squat'),
	cat('GOBLET_SQUAT', 'Goblet Squat', 'Squat'),
	cat('OVERHEAD_BARBELL_PRESS', 'Overhead Barbell Press', 'Shoulder Press', [
		'OHP',
		'Overhead Press'
	]),
	cat('LAT_PULLDOWN', 'Lat Pulldown', 'Pull-Up', ['Pulldown']),
	cat('PULL_UP_GENERIC', 'Pull-Up (Generic)', 'Pull-Up', ['Pull-Up', 'Pullup']),
	cat('TOTAL_BODY_GENERIC', 'Total Body (Generic)', 'Total Body')
];

const known: KnownExercise[] = [
	{
		id: 1,
		name: 'Squat',
		stravaExerciseType: 'BARBELL_BACK_SQUAT',
		stravaName: 'Barbell Back Squat',
		stravaLabel: 'Barbell Back Squat'
	},
	{
		id: 2,
		name: 'Lat Pulldown',
		stravaExerciseType: 'LAT_PULLDOWN',
		stravaName: 'Lat Pulldown',
		stravaLabel: null
	},
	{
		id: 3,
		name: 'Zercher Thing',
		stravaExerciseType: 'TOTAL_BODY_GENERIC',
		stravaName: 'Total Body (Generic)',
		stravaLabel: 'Total Body (Generic)'
	}
];

const names = (query: string) =>
	searchExercises(query, known, catalog).map((c) => `${c.kind}:${c.name}`);

describe('searchExercises', () => {
	it('prefers your existing exercise and hides the Strava entry it is linked to', () => {
		expect(names('squat')).toEqual([
			'known:Squat',
			'catalog:Goblet Squat',
			'catalog:Barbell Front Squat'
		]);
		// Searching by the Strava name still finds the existing exercise, not a duplicate.
		expect(names('barbell back')).toEqual(['known:Squat', 'custom:barbell back']);
	});

	it('matches aliases and word prefixes', () => {
		expect(names('ohp')[0]).toBe('catalog:Overhead Barbell Press');
		expect(names('ov pr')[0]).toBe('catalog:Overhead Barbell Press');
		expect(names('pullup')[0]).toBe('catalog:Pull-Up (Generic)');
	});

	it('offers a custom exercise unless the text names something exactly', () => {
		expect(names('Hotel band thing')).toEqual(['custom:Hotel band thing']);
		expect(names('lat pulldown')).toEqual(['known:Lat Pulldown']);
		expect(names('goblet squat')).not.toContain('custom:goblet squat');
	});

	it('returns nothing for an empty query', () => {
		expect(searchExercises('  ', known, catalog)).toEqual([]);
	});
});

describe('browseExercises', () => {
	it('lists your exercises first, then Strava by category without the linked ones', () => {
		const groups = browseExercises(known, catalog);
		expect(groups.map((g) => g.title)).toEqual([
			'Your exercises',
			'Strava · Squat',
			'Strava · Shoulder Press',
			'Strava · Pull-Up',
			'Strava · Total Body'
		]);
		expect(groups[0].choices.map((c) => c.name)).toEqual([
			'Lat Pulldown',
			'Squat',
			'Zercher Thing'
		]);
		expect(groups[1].choices.map((c) => c.name)).toEqual(['Barbell Front Squat', 'Goblet Squat']);
		expect(groups[3].choices.map((c) => c.name)).toEqual(['Pull-Up (Generic)']);
	});
});

describe('describeExerciseName', () => {
	it('explains what the name will be on Strava', () => {
		expect(describeExerciseName('squat', known, catalog)).toBe('Strava: Barbell Back Squat');
		expect(describeExerciseName('Lat Pulldown', known, catalog)).toBe('Strava exercise');
		expect(describeExerciseName('goblet squat', known, catalog)).toBe('Strava exercise · Squat');
		expect(describeExerciseName('My Move', known, catalog)).toBe(
			'Custom exercise · Strava: Total Body (Generic)'
		);
		expect(describeExerciseName('', known, catalog)).toBeNull();
	});
});

describe('templateExerciseName', () => {
	it('reuses an existing linked exercise, else the Strava name, else the fallback', () => {
		expect(templateExerciseName(['BARBELL_BACK_SQUAT'], 'Squat', known, catalog)).toBe('Squat');
		expect(templateExerciseName(['GOBLET_SQUAT', 'LAT_PULLDOWN'], 'x', known, catalog)).toBe(
			'Lat Pulldown'
		);
		expect(templateExerciseName(['BARBELL_FRONT_SQUAT'], 'Front Squat', [], catalog)).toBe(
			'Barbell Front Squat'
		);
		expect(templateExerciseName(['BARBELL_FRONT_SQUAT'], 'Front Squat', [], [])).toBe(
			'Front Squat'
		);
	});
});
