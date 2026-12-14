import type { ExerciseEquipmentType } from '$lib/types';

export const EQUIPMENT_OPTIONS: { value: ExerciseEquipmentType; label: string }[] = [
	{ value: 'BARBELL', label: 'Barbell' },
	{ value: 'DUMBBELL', label: 'Dumbbell' },
	{ value: 'MACHINE', label: 'Machine' },
	{ value: 'CABLE', label: 'Cable' },
	{ value: 'KETTLEBELL', label: 'Kettlebell' },
	{ value: 'BODYWEIGHT', label: 'Bodyweight' },
	{ value: 'BAND', label: 'Band' },
	{ value: 'OTHER', label: 'Other' }
];

export function equipmentLabel(value: ExerciseEquipmentType | null | undefined): string {
	return EQUIPMENT_OPTIONS.find((o) => o.value === value)?.label ?? 'Other';
}

/** Paired implements, where logged weight can be per hand (volume counts both). */
export function supportsWeightPerHand(value: ExerciseEquipmentType | null | undefined): boolean {
	return value === 'DUMBBELL' || value === 'KETTLEBELL';
}
