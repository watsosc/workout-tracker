import Foundation

enum ProtocolType: String, Codable {
    case basic = "BASIC"
    case gzclpT1 = "GZCLP_T1"
    case gzclpT2 = "GZCLP_T2"
    case gzclpT3 = "GZCLP_T3"
}

struct Baseline: Codable, Identifiable {
    let exerciseId: Int
    let exerciseName: String
    let baseline1rmKg: Double

    var id: Int { exerciseId }
}

struct DashboardStatus: Codable {
    let planRunId: Int
    let planName: String
    let week: Int
    let workoutIndex: Int
    let lastWorkoutAt: String?
    let daysSinceLastWorkout: Int?
    let needsNew1rmExercises: [String]
}

struct Dashboard: Codable {
    let status: DashboardStatus?
    let baselines: [Baseline]
    let resetBaselines: [Baseline]
}

struct ActivePlanExercise: Codable, Identifiable {
    let id: Int
    let exerciseId: Int
    let exerciseName: String
    let sets: Int
    let reps: Int
    let targetWeightKg: Double
    let progressionProtocol: ProtocolType
    let tier: String?
    let progressionValue: Double
    let trainingMaxRatio: Double
    let amrapLastSet: Bool
    /// Effective equipment (override or auto-detected), e.g. "BARBELL".
    let equipment: String?
    let equipmentAuto: String?
    let equipmentOverride: String?
    /// Dumbbell/kettlebell weight logged per hand: volume counts both implements.
    let weightPerHand: Bool?
    let weightPerHandAuto: Bool?
    let weightPerHandOverride: Bool?
}

struct ActivePlanWorkout: Codable, Identifiable {
    let id: Int
    let name: String
    let sequenceIndex: Int
    let exercises: [ActivePlanExercise]
}

struct ActivePlan: Codable, Identifiable {
    let id: Int
    let name: String
    let totalWeeks: Int?
    let daysPerWeek: Int
    let currentWeek: Int
    let currentWorkoutIndex: Int
    let workouts: [ActivePlanWorkout]
}

struct PlanSummary: Codable, Identifiable {
    let id: Int
    let name: String
    let isActive: Bool
    let isCompleted: Bool
    let totalWeeks: Int?
    let daysPerWeek: Int
    let exerciseCount: Int
    let currentWeek: Int?
    let currentWorkoutIndex: Int?
    let completedWorkoutCount: Int
    let lastWorkoutAt: String?
    let createdAt: String

    /// Active and still running (a completed plan can remain flagged active until restarted).
    var isRunning: Bool { isActive && !isCompleted }
}

struct SessionSet: Codable, Identifiable {
    let id: Int
    let setIndex: Int
    let targetReps: Int?
    let isAmrap: Bool
    let repsCompleted: Int?
    let weightKg: Double?
    let durationSeconds: Int?
    let completed: Bool
    let completedAt: String?
    let skipped: Bool?
}

struct SessionEntry: Codable, Identifiable {
    let id: Int
    /// Nil for exercises added during the workout.
    let planWorkoutExerciseId: Int?
    let equipmentType: String?
    let exerciseId: Int
    let exerciseName: String
    let plannedSets: Int
    let plannedReps: Int
    let plannedWeightKg: Double
    let progressionProtocol: ProtocolType
    let tier: String?
    let expectedRestSeconds: Int
    /// Weight is per hand (two dumbbells/kettlebells); nil from servers that predate it.
    let weightPerHand: Bool?
    let sets: [SessionSet]
}

enum WorkoutExportStatus: String, Codable {
    case pending = "PENDING"
    case sent = "SENT"
    case failed = "FAILED"
}

struct WorkoutSession: Codable, Identifiable {
    let id: Int
    let status: String
    let startedAt: String
    let finishedAt: String?
    let heartRateSampleCount: Int
    let avgHeartRateBpm: Double?
    let maxHeartRateBpm: Double?
    let stravaExportStatus: WorkoutExportStatus?
    let stravaActivityId: String?
    let stravaActivityUrl: String?
    let stravaLastError: String?
    /// Nil for ad-hoc (empty) workouts.
    let planWorkoutId: Int?
    let planWorkoutName: String
    let entries: [SessionEntry]
    let personalRecords: [PersonalRecord]?
}

struct WorkoutEditResult: Codable {
    let ok: Bool
    let message: String
    let progressionRecalculated: Bool
}

struct PersonalRecord: Codable, Identifiable, Hashable {
    let exerciseName: String
    let kind: String // "WEIGHT" | "ESTIMATED_1RM"
    let valueKg: Double
    let reps: Int
    let previousKg: Double

    var id: String { "\(exerciseName)-\(kind)" }

    func describe(unit: WeightUnit) -> String {
        let value = "\(WeightMath.displayWeightFromKg(valueKg, unit: unit)) \(unit.label)"
        return kind == "WEIGHT"
            ? "\(exerciseName) heaviest: \(value) × \(reps)"
            : "\(exerciseName) est. 1RM: \(value)"
    }
}

struct PrescribedSet: Codable, Hashable {
    let setIndex: Int
    let targetReps: Int?
    let isAmrap: Bool
    let weightKg: Double
}

struct PrescribedEntry: Codable, Identifiable, Hashable {
    let planWorkoutExerciseId: Int
    let exerciseId: Int
    let exerciseName: String
    let plannedSets: Int
    let plannedReps: Int
    let plannedWeightKg: Double
    let progressionProtocol: ProtocolType
    let tier: String?
    let equipmentType: String?
    let expectedRestSeconds: Int
    let sets: [PrescribedSet]

    var id: Int { planWorkoutExerciseId }
}

/// The next workout as computed by the server. Cached so a workout can be started offline.
struct WorkoutPrescription: Codable, Hashable {
    let planId: Int
    let planName: String
    let planWorkoutId: Int
    let workoutName: String
    let sequenceIndex: Int
    let week: Int
    let blockedReason: String?
    let entries: [PrescribedEntry]
}

struct WorkoutHistoryExercise: Codable, Identifiable {
    let exerciseId: Int
    let exerciseName: String
    let completedSets: Int
    let totalReps: Int
    let topWeightKg: Double
    /// Top weight is per hand; volume already counts both implements.
    let weightPerHand: Bool?
    let volumeKg: Double?

    var id: Int { exerciseId }
}

struct WorkoutHistoryItem: Codable, Identifiable {
    let sessionId: Int
    let planRunId: Int?
    let finishedAt: String?
    let planWorkoutName: String
    let workoutSequenceIndex: Int?
    let totalSets: Int
    let completedSets: Int
    let totalVolumeKg: Double
    let totalDurationSeconds: Int?
    let totalSetDurationSeconds: Int
    let heartRateSampleCount: Int
    let avgHeartRateBpm: Double?
    let maxHeartRateBpm: Double?
    let stravaExportStatus: WorkoutExportStatus?
    let stravaActivityId: String?
    let stravaActivityUrl: String?
    let exercises: [WorkoutHistoryExercise]
    let personalRecords: [PersonalRecord]
    /// PRs, milestones and goals earned in this workout.
    let achievements: [Achievement]?

    var id: Int { sessionId }
}

struct ExerciseProgressPoint: Codable, Identifiable {
    let date: String
    let topWeightKg: Double
    let estimated1rmKg: Double

    var id: String { date + "-\(topWeightKg)-\(estimated1rmKg)" }
}

struct HeartRateSample: Codable, Identifiable {
    let id: Int
    let sessionId: Int
    let recordedAt: String
    let bpm: Int
    let source: String?
}

struct StravaConnection: Codable {
    let configured: Bool
    let connected: Bool
    let athleteId: String?
    let athleteUsername: String?
    let scope: String?
    let expiresAt: String?
    let autoSendOnFinish: Bool
}

struct StravaAuthStart: Codable {
    let ok: Bool
    let authUrl: String
    let message: String
}

struct StravaSendResult: Codable {
    let ok: Bool
    let message: String
    let activityId: String?
    let activityUrl: String?
}

/// One of Strava's strength-training exercise types (the server's exercise catalog).
struct CatalogExercise: Codable, Hashable {
    /// Strava `exercise_type`, e.g. BARBELL_BACK_SQUAT.
    let sourceExerciseId: String
    let canonicalName: String
    /// Strava's group, e.g. "Squat".
    let movementCategory: String?
    let aliases: [String]
}

/// An exercise that already exists on the server (used in a plan or workout).
struct KnownExercise: Codable, Hashable {
    let id: Int
    let name: String
    let stravaExerciseType: String?
    let stravaName: String?
    /// The Strava name when the exercise has its own (custom) name, else nil.
    let stravaLabel: String?
}

// MARK: - Records, milestones and goals

/// Exercise equipment (server `GQLEquipmentType`).
enum Equipment: String, CaseIterable, Identifiable {
    case barbell = "BARBELL"
    case dumbbell = "DUMBBELL"
    case machine = "MACHINE"
    case cable = "CABLE"
    case kettlebell = "KETTLEBELL"
    case bodyweight = "BODYWEIGHT"
    case band = "BAND"
    case other = "OTHER"

    var id: String { rawValue }
    var label: String { rawValue.prefix(1) + rawValue.dropFirst().lowercased() }

    static func label(_ raw: String?) -> String {
        raw.flatMap(Equipment.init(rawValue:))?.label ?? "Other"
    }

    /// Paired implements, where logged weight can be per hand (volume counts both).
    static func supportsWeightPerHand(_ raw: String?) -> Bool {
        raw == Equipment.dumbbell.rawValue || raw == Equipment.kettlebell.rawValue
    }
}

/// A PR, milestone or completed goal earned in a workout.
struct Achievement: Codable, Hashable, Identifiable {
    let key: String
    /// PR_WEIGHT | PR_E1RM | PR_EXERCISE_VOLUME | PR_WORKOUT_VOLUME | MILESTONE_ROUND |
    /// MILESTONE_PLATE | MILESTONE_LIFETIME_VOLUME | GOAL_COMPLETED
    let kind: String
    let sessionId: Int
    let achievedAt: String
    let title: String
    let detail: String
    let exerciseId: Int?
    let exerciseName: String?
    let valueKg: Double?
    let previousValueKg: Double?
    let reps: Int?
    let goalKey: String?

    var id: String { "\(sessionId):\(key)" }
}

enum GoalKind: String, Codable, CaseIterable, Identifiable {
    case liftWeight = "LIFT_WEIGHT"
    case workoutVolume = "WORKOUT_VOLUME"
    case lifetimeVolume = "LIFETIME_VOLUME"

    var id: String { rawValue }
    var label: String {
        switch self {
        case .liftWeight: return "Lift a weight"
        case .workoutVolume: return "Workout volume"
        case .lifetimeVolume: return "Lifetime volume"
        }
    }
}

struct Goal: Codable, Hashable, Identifiable {
    let key: String
    /// AUTO | CUSTOM
    let source: String
    let kind: GoalKind
    /// ROUND_NUMBER | PLATE | WORKOUT_VOLUME | LIFETIME_VOLUME | CUSTOM
    let category: String
    let title: String
    let unit: String
    let targetValue: Double
    let targetKg: Double
    let targetReps: Int
    let currentValue: Double
    let progress: Double
    let achieved: Bool
    let achievedAt: String?
    let achievedSessionId: Int?
    let exerciseId: Int?
    let exerciseName: String?
    let customGoalId: Int?
    let note: String?
    let createdAt: String?

    var id: String { key }
    var isCustom: Bool { source == "CUSTOM" }
}

struct LiftRecord: Codable, Hashable {
    let valueKg: Double
    let weightKg: Double
    let reps: Int
    let sessionId: Int
    let achievedAt: String
}

struct RepMax: Codable, Hashable {
    let reps: Int
    let weightKg: Double
}

struct ExerciseRecord: Codable, Hashable, Identifiable {
    let exerciseId: Int
    let exerciseName: String
    let equipment: String
    let equipmentAuto: String
    let equipmentOverride: String?
    let isBarbell: Bool
    let weightPerHand: Bool
    let weightPerHandAuto: Bool
    let weightPerHandOverride: Bool?
    let heaviest: LiftRecord?
    let bestEstimated1rm: LiftRecord?
    let bestWorkoutVolume: LiftRecord?
    let repMaxes: [RepMax]
    let totalSets: Int
    let totalReps: Int
    let totalVolumeKg: Double
    let workoutCount: Int
    let firstAt: String?
    let lastAt: String?

    var id: Int { exerciseId }
}

struct ProgressStats: Codable, Hashable {
    let totalWorkouts: Int
    let totalSets: Int
    let totalReps: Int
    let lifetimeVolumeKg: Double
    let bestWorkoutVolumeKg: Double?
    let bestWorkoutSessionId: Int?
    let bestWorkoutAt: String?
    let bestWorkoutName: String?
    let achievementsLast30Days: Int
}

/// Records, goals and recent wins, all derived on the server from logged sets.
struct ProgressOverview: Codable, Hashable {
    let unit: String
    let stats: ProgressStats
    let exerciseRecords: [ExerciseRecord]
    let goals: [Goal]
    let recentAchievements: [Achievement]
}

/// What one workout earned, plus the goals to chase next.
struct SessionRecap: Codable, Hashable {
    let sessionId: Int
    let status: String
    let finishedAt: String?
    let workoutName: String
    let totalVolumeKg: Double
    let completedSets: Int
    let totalReps: Int
    let achievements: [Achievement]
    let nextGoals: [Goal]
}
