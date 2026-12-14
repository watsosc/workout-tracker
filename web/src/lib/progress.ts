import type { Achievement, AchievementKind, Goal, GoalCategory } from '$lib/types';

const ACHIEVEMENT_ICONS: Record<AchievementKind, string> = {
	PR_WEIGHT: '🏋️',
	PR_E1RM: '📈',
	PR_EXERCISE_VOLUME: '💪',
	PR_WORKOUT_VOLUME: '🔥',
	MILESTONE_ROUND: '🎯',
	MILESTONE_PLATE: '🏆',
	MILESTONE_LIFETIME_VOLUME: '⛰️',
	GOAL_COMPLETED: '✅'
};

const CATEGORY_LABELS: Record<GoalCategory, string> = {
	ROUND_NUMBER: 'Round number',
	PLATE: 'Plates',
	WORKOUT_VOLUME: 'Workout volume',
	LIFETIME_VOLUME: 'Lifetime',
	CUSTOM: 'Custom'
};

export function achievementIcon(kind: AchievementKind): string {
	return ACHIEVEMENT_ICONS[kind] ?? '⭐';
}

export function goalCategoryLabel(category: GoalCategory): string {
	return CATEGORY_LABELS[category] ?? category;
}

/** Achievements worth interrupting a set for (volume-per-exercise PRs wait for the recap). */
export function isLiveCelebration(a: Achievement): boolean {
	return a.kind !== 'PR_EXERCISE_VOLUME';
}

/** Milestones/goals outrank PRs so the biggest win leads the recap. */
export function achievementRank(a: Achievement): number {
	switch (a.kind) {
		case 'GOAL_COMPLETED':
			return 0;
		case 'MILESTONE_PLATE':
			return 1;
		case 'MILESTONE_ROUND':
			return 2;
		case 'MILESTONE_LIFETIME_VOLUME':
			return 3;
		case 'PR_WEIGHT':
			return 4;
		case 'PR_WORKOUT_VOLUME':
			return 5;
		case 'PR_E1RM':
			return 6;
		default:
			return 7;
	}
}

export function sortAchievements(items: Achievement[]): Achievement[] {
	return [...items].sort((a, b) => achievementRank(a) - achievementRank(b));
}

/** Newest first; within the same workout, biggest win first. */
export function sortAchievementsByRecency(items: Achievement[]): Achievement[] {
	return [...items].sort((a, b) => {
		const byDate = b.achievedAt.localeCompare(a.achievedAt);
		if (byDate !== 0) return byDate;
		if (a.sessionId !== b.sessionId) return b.sessionId - a.sessionId;
		return achievementRank(a) - achievementRank(b);
	});
}

export function formatAmount(value: number): string {
	const rounded = Math.round(value * 2) / 2;
	return Number.isInteger(rounded)
		? rounded.toLocaleString()
		: rounded.toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

export function goalRemainingLabel(goal: Goal): string {
	if (goal.achieved) return 'Done';
	const remaining = Math.max(0, goal.targetValue - goal.currentValue);
	const reps = goal.kind === 'LIFT_WEIGHT' && goal.targetReps > 1 ? ` for ${goal.targetReps} reps` : '';
	if (goal.currentValue <= 0) return `No ${goal.targetReps > 1 ? `${goal.targetReps}-rep ` : ''}sets yet`;
	return `${formatAmount(remaining)} ${goal.unit} to go${reps}`;
}

export function goalCurrentLabel(goal: Goal): string {
	return `${formatAmount(goal.currentValue)} / ${formatAmount(goal.targetValue)} ${goal.unit}`;
}

export function shortDate(value: string | null): string {
	if (!value) return '—';
	return new Date(value).toLocaleDateString(undefined, {
		month: 'short',
		day: 'numeric',
		year: 'numeric'
	});
}
