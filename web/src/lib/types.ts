export type Protocol = 'BASIC' | 'GZCLP_T1' | 'GZCLP_T2' | 'GZCLP_T3';

export type Baseline = {
	exerciseId: number;
	exerciseName: string;
	baseline1rmKg: number;
};

export type DashboardStatus = {
	planRunId: number;
	planName: string;
	week: number;
	workoutIndex: number;
	lastWorkoutAt: string | null;
	daysSinceLastWorkout: number | null;
	needsNew1rmExercises: string[];
};

export type Dashboard = {
	status: DashboardStatus | null;
	baselines: Baseline[];
	resetBaselines: Baseline[];
};

export type ActivePlanExercise = {
	id: number;
	exerciseId: number;
	exerciseName: string;
	sets: number;
	reps: number;
	targetWeightKg: number;
	progressionType: 'NONE' | 'LINEAR_KG' | 'PERCENT_1RM';
	progressionProtocol: Protocol;
	tier: 'T1' | 'T2' | 'T3' | null;
	progressionValue: number;
	trainingMaxRatio: number;
	amrapLastSet: boolean;
	equipment: ExerciseEquipmentType;
	equipmentAuto: ExerciseEquipmentType;
	equipmentOverride: ExerciseEquipmentType | null;
	weightPerHand: boolean;
	weightPerHandAuto: boolean;
	weightPerHandOverride: boolean | null;
};

export type ActivePlanWorkout = {
	id: number;
	name: string;
	sequenceIndex: number;
	exercises: ActivePlanExercise[];
};

export type ActivePlan = {
	id: number;
	name: string;
	totalWeeks: number | null;
	daysPerWeek: number;
	currentWeek: number;
	currentWorkoutIndex: number;
	workouts: ActivePlanWorkout[];
};

export type PlanSummary = {
	id: number;
	name: string;
	isActive: boolean;
	isCompleted: boolean;
	totalWeeks: number | null;
	daysPerWeek: number;
	exerciseCount: number;
	currentWeek: number | null;
	currentWorkoutIndex: number | null;
	completedWorkoutCount: number;
	lastWorkoutAt: string | null;
	createdAt: string;
};

export type SessionSet = {
	id: number;
	setIndex: number;
	targetReps: number | null;
	isAmrap: boolean;
	repsCompleted: number | null;
	weightKg: number | null;
	durationSeconds: number | null;
	completed: boolean;
	completedAt: string | null;
	skipped: boolean;
};

export type EquipmentType =
	| 'BARBELL'
	| 'DUMBBELL'
	| 'MACHINE'
	| 'CABLE'
	| 'BODYWEIGHT'
	| 'KETTLEBELL'
	| 'BAND'
	| 'OTHER';

export type PersonalRecord = {
	exerciseName: string;
	kind: 'WEIGHT' | 'ESTIMATED_1RM';
	valueKg: number;
	reps: number;
	previousKg: number;
};

export type SessionEntry = {
	id: number;
	/** Null for exercises added during the workout. */
	planWorkoutExerciseId: number | null;
	exerciseId: number;
	equipmentType: EquipmentType | null;
	exerciseName: string;
	plannedSets: number;
	plannedReps: number;
	plannedWeightKg: number;
	progressionProtocol: Protocol;
	tier: 'T1' | 'T2' | 'T3' | null;
	expectedRestSeconds: number;
	weightPerHand: boolean;
	sets: SessionSet[];
};

export type WorkoutSession = {
	id: number;
	/** Null for ad-hoc (empty) workouts. */
	planWorkoutId: number | null;
	planWorkoutName: string;
	status: 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED';
	startedAt: string;
	finishedAt: string | null;
	heartRateSampleCount: number;
	avgHeartRateBpm: number | null;
	maxHeartRateBpm: number | null;
	stravaExportStatus: WorkoutExportStatus | null;
	stravaActivityId: string | null;
	stravaActivityUrl: string | null;
	stravaLastError: string | null;
	entries: SessionEntry[];
	personalRecords?: PersonalRecord[];
};

export type WorkoutHistoryExercise = {
	exerciseId: number;
	exerciseName: string;
	completedSets: number;
	totalReps: number;
	topWeightKg: number;
	weightPerHand: boolean;
	volumeKg: number;
};

export type WorkoutExportStatus = 'PENDING' | 'SENT' | 'FAILED';

export type WorkoutHistoryItem = {
	sessionId: number;
	planRunId: number | null;
	finishedAt: string | null;
	planWorkoutName: string;
	workoutSequenceIndex: number | null;
	totalSets: number;
	completedSets: number;
	totalVolumeKg: number;
	totalDurationSeconds: number | null;
	totalSetDurationSeconds: number;
	heartRateSampleCount: number;
	avgHeartRateBpm: number | null;
	maxHeartRateBpm: number | null;
	stravaExportStatus: WorkoutExportStatus | null;
	stravaActivityId: string | null;
	stravaActivityUrl: string | null;
	exercises: WorkoutHistoryExercise[];
	personalRecords: PersonalRecord[];
	achievements: Achievement[];
};

export type ExerciseProgressPoint = {
	date: string;
	topWeightKg: number;
	estimated1rmKg: number;
};

export type SeedExerciseInput = {
	name: string;
	baseline1rmKg: number;
};

export type SeedWorkoutExerciseInput = {
	exerciseName: string;
	sets: number;
	reps: number;
	targetWeightKg: number;
	progressionType: 'NONE' | 'LINEAR_KG' | 'PERCENT_1RM';
	progressionProtocol: Protocol;
	tier?: 'T1' | 'T2' | 'T3' | null;
	progressionValue: number;
	weightIncrementKg?: number;
	equipment?: ExerciseEquipmentType | null;
};

export type SeedWorkoutInput = {
	name: string;
	sequenceIndex: number;
	exercises: SeedWorkoutExerciseInput[];
};

export type AddExerciseToPlanInput = {
	workoutSequenceIndex: number;
	exerciseName: string;
	baseline1rmKg: number | null;
	sets: number;
	reps: number;
	targetWeightKg: number;
	progressionType: 'NONE' | 'LINEAR_KG' | 'PERCENT_1RM';
	progressionProtocol: Protocol;
	progressionValue: number;
	weightIncrementKg?: number;
	equipment?: ExerciseEquipmentType | null;
};

export type BaselineOverrideInput = {
	exerciseId: number;
	baseline1rmKg: number;
};

export type ExerciseEquipmentType = EquipmentType;

export type ExerciseCatalogSource = 'STRAVA' | 'MANUAL';

/** One of Strava's strength-training exercise types (the exercise catalog). */
export type CatalogExercise = {
	/** Strava `exercise_type`, e.g. BARBELL_BACK_SQUAT. */
	sourceExerciseId: string;
	canonicalName: string;
	/** Strava's group, e.g. "Squat". */
	movementCategory: string | null;
	equipmentType: ExerciseEquipmentType;
	aliases: string[];
};

/** An exercise that already exists (has been used in a plan or workout). */
export type KnownExercise = {
	id: number;
	name: string;
	stravaExerciseType: string | null;
	stravaName: string | null;
	/** The Strava name when the exercise has its own (custom) name, else null. */
	stravaLabel: string | null;
};

export type ExerciseCatalogMatch = {
	catalogItemId: number;
	canonicalName: string;
	equipmentType: ExerciseEquipmentType;
	matchedAlias: string;
	source: ExerciseCatalogSource;
};

export type StravaConnection = {
	configured: boolean;
	connected: boolean;
	athleteId: string | null;
	athleteUsername: string | null;
	scope: string | null;
	expiresAt: string | null;
	autoSendOnFinish: boolean;
};

export type HeartRateSample = {
	id: number;
	sessionId: number;
	recordedAt: string;
	bpm: number;
	source: string | null;
};

export type StravaAuthStart = {
	ok: boolean;
	authUrl: string;
	message: string;
};

export type StravaSendResult = {
	ok: boolean;
	message: string;
	activityId: string | null;
	activityUrl: string | null;
};

export type AchievementKind =
	| 'PR_WEIGHT'
	| 'PR_E1RM'
	| 'PR_EXERCISE_VOLUME'
	| 'PR_WORKOUT_VOLUME'
	| 'MILESTONE_ROUND'
	| 'MILESTONE_PLATE'
	| 'MILESTONE_LIFETIME_VOLUME'
	| 'GOAL_COMPLETED';

export type Achievement = {
	key: string;
	kind: AchievementKind;
	sessionId: number;
	achievedAt: string;
	title: string;
	detail: string;
	exerciseId: number | null;
	exerciseName: string | null;
	valueKg: number | null;
	previousValueKg: number | null;
	reps: number | null;
	goalKey: string | null;
};

export type GoalKind = 'LIFT_WEIGHT' | 'WORKOUT_VOLUME' | 'LIFETIME_VOLUME';

export type GoalCategory = 'ROUND_NUMBER' | 'PLATE' | 'WORKOUT_VOLUME' | 'LIFETIME_VOLUME' | 'CUSTOM';

export type Goal = {
	key: string;
	source: 'AUTO' | 'CUSTOM';
	kind: GoalKind;
	category: GoalCategory;
	title: string;
	unit: 'lb' | 'kg';
	targetValue: number;
	targetKg: number;
	targetReps: number;
	currentValue: number;
	progress: number;
	achieved: boolean;
	achievedAt: string | null;
	achievedSessionId: number | null;
	exerciseId: number | null;
	exerciseName: string | null;
	customGoalId: number | null;
	note: string | null;
	createdAt: string | null;
};

export type LiftRecord = {
	valueKg: number;
	weightKg: number;
	reps: number;
	sessionId: number;
	achievedAt: string;
};

export type ExerciseRecord = {
	exerciseId: number;
	exerciseName: string;
	equipment: ExerciseEquipmentType;
	equipmentAuto: ExerciseEquipmentType;
	equipmentOverride: ExerciseEquipmentType | null;
	isBarbell: boolean;
	weightPerHand: boolean;
	weightPerHandAuto: boolean;
	weightPerHandOverride: boolean | null;
	heaviest: LiftRecord | null;
	bestEstimated1rm: LiftRecord | null;
	bestWorkoutVolume: LiftRecord | null;
	repMaxes: { reps: number; weightKg: number }[];
	totalSets: number;
	totalReps: number;
	totalVolumeKg: number;
	workoutCount: number;
	firstAt: string | null;
	lastAt: string | null;
};

export type ProgressStats = {
	totalWorkouts: number;
	totalSets: number;
	totalReps: number;
	lifetimeVolumeKg: number;
	bestWorkoutVolumeKg: number | null;
	bestWorkoutSessionId: number | null;
	bestWorkoutAt: string | null;
	bestWorkoutName: string | null;
	achievementsLast30Days: number;
};

export type ProgressOverview = {
	unit: 'lb' | 'kg';
	stats: ProgressStats;
	exerciseRecords: ExerciseRecord[];
	goals: Goal[];
	recentAchievements: Achievement[];
};

export type SessionRecap = {
	sessionId: number;
	status: 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED';
	finishedAt: string | null;
	workoutName: string;
	totalVolumeKg: number;
	completedSets: number;
	totalReps: number;
	achievements: Achievement[];
	nextGoals: Goal[];
};

export type CreateGoalInput = {
	kind: GoalKind;
	targetValue: number;
	unit: 'lb' | 'kg';
	exerciseId?: number | null;
	targetReps?: number;
	note?: string | null;
};

export type ExerciseOption = {
	id: number;
	name: string;
};
