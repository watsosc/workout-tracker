import Foundation

// Records, milestones and goals during a workout, worked out on the phone.
//
// The server derives records by replaying logged sets (backend/app/records.py). Workouts on iOS are
// recorded on-device and uploaded when finished, so live celebrations can't ask the server; instead
// the workout so far is compared against the records/goals cached at the last sync (the same rules,
// for the wins worth interrupting a set for). The authoritative list comes from `sessionRecap` after
// the upload.

/// Something the workout so far has earned (or would earn: see `LiveRecords.onTheLine`).
struct LiveWin: Hashable, Identifiable {
    /// Stable within a workout, so a win is celebrated once (and again if undone and redone).
    let key: String
    /// Same vocabulary as the server's achievement kinds (drives the icon).
    let kind: String
    let title: String
    let detail: String
    /// Set for per-exercise wins.
    let exerciseId: Int?

    var id: String { key }
    var icon: String { ProgressFormat.icon(kind) }
}

enum LiveRecords {
    private static let eps = 1e-6

    /// Everything the completed sets of `workout` earn against `overview`.
    /// `exerciseId` resolves an entry to its server exercise (added/swapped entries only have a name).
    static func wins(
        in workout: LocalWorkout,
        overview: ProgressOverview?,
        unit: WeightUnit,
        exerciseId: (LocalEntry) -> Int?
    ) -> [LiveWin] {
        guard let overview else { return [] }
        var out: [LiveWin] = []

        // Completed sets per exercise, in workout order.
        var order: [Int] = []
        var names: [Int: String] = [:]
        var setsById: [Int: [(weightKg: Double, reps: Int)]] = [:]
        for entry in workout.entries {
            guard let id = exerciseId(entry) else { continue }
            let done = entry.sets.compactMap { set -> (Double, Int)? in
                guard set.completed, let reps = set.repsCompleted, reps > 0 else { return nil }
                return (set.weightKg, reps)
            }
            if setsById[id] == nil {
                order.append(id)
                names[id] = entry.exerciseName
            }
            setsById[id, default: []] += done
        }

        for id in order {
            let weighted = (setsById[id] ?? []).filter { $0.weightKg > 0 }
            guard !weighted.isEmpty else { continue }
            let record = overview.exerciseRecords.first { $0.exerciseId == id }
            let name = record?.exerciseName ?? names[id] ?? "Exercise"

            // Heaviest ever (only once there's history to beat).
            if let heaviest = record?.heaviest,
               let top = weighted.max(by: { (display($0.weightKg, unit), $0.reps) < (display($1.weightKg, unit), $1.reps) }),
               display(top.weightKg, unit) > display(heaviest.weightKg, unit) + eps {
                out.append(LiveWin(
                    key: "PR_WEIGHT:\(id)",
                    kind: "PR_WEIGHT",
                    title: "New heaviest \(name)",
                    detail: "\(weightText(top.weightKg, unit)) × \(top.reps) (previous best \(weightText(heaviest.weightKg, unit)))",
                    exerciseId: id
                ))
            }

            // Estimated 1RM.
            if let best = record?.bestEstimated1rm,
               let top = weighted.max(by: { estimated1rm($0.weightKg, $0.reps) < estimated1rm($1.weightKg, $1.reps) }) {
                let e1rm = estimated1rm(top.weightKg, top.reps)
                if display(e1rm, unit) > display(best.valueKg, unit) + eps {
                    out.append(LiveWin(
                        key: "PR_E1RM:\(id)",
                        kind: "PR_E1RM",
                        title: "\(name) estimated 1RM PR",
                        detail: "≈ \(weightText(e1rm, unit)) from \(weightText(top.weightKg, unit)) × \(top.reps)",
                        exerciseId: id
                    ))
                }
            }

            // Lift goals: auto round numbers / plates, and custom "X for N reps".
            for goal in overview.goals where !goal.achieved && goal.kind == .liftWeight && goal.exerciseId == id {
                let goalUnit = WeightUnit(rawValue: goal.unit) ?? unit
                let met = weighted.contains {
                    $0.reps >= max(1, goal.targetReps) && display($0.weightKg, goalUnit) >= goal.targetValue - eps
                }
                guard met else { continue }
                out.append(goalWin(goal, exerciseId: id))
            }
        }

        // Whole-workout volume (every exercise counts, per-hand weights twice).
        let volumeKg = workout.entries.reduce(0) { $0 + $1.completedVolumeKg }
        if volumeKg > 0 {
            if let best = overview.stats.bestWorkoutVolumeKg,
               WeightMath.convertKgToUnit(volumeKg, unit: unit).rounded() > WeightMath.convertKgToUnit(best, unit: unit).rounded() {
                out.append(LiveWin(
                    key: "PR_WORKOUT_VOLUME",
                    kind: "PR_WORKOUT_VOLUME",
                    title: "Workout volume record",
                    detail: "\(volumeText(volumeKg, unit)) so far (previous \(volumeText(best, unit)))",
                    exerciseId: nil
                ))
            }
            for goal in overview.goals where !goal.achieved && goal.kind != .liftWeight {
                let goalUnit = WeightUnit(rawValue: goal.unit) ?? unit
                let totalKg = goal.kind == .lifetimeVolume ? overview.stats.lifetimeVolumeKg + volumeKg : volumeKg
                guard WeightMath.convertKgToUnit(totalKg, unit: goalUnit) >= goal.targetValue - 0.5 else { continue }
                out.append(goalWin(goal, exerciseId: nil))
            }
        }

        return out.sorted { ProgressFormat.rank($0.kind) < ProgressFormat.rank($1.kind) }
    }

    /// What logging the pending set as prescribed would newly earn for that exercise: a new heaviest
    /// lift and/or lift goals ("on the line").
    static func onTheLine(
        in workout: LocalWorkout,
        overview: ProgressOverview?,
        unit: WeightUnit,
        exerciseId: (LocalEntry) -> Int?
    ) -> [LiveWin] {
        guard overview != nil, let position = workout.pendingSetPosition() else { return [] }
        let entry = workout.entries[position.entryIndex]
        guard let id = exerciseId(entry) else { return [] }
        let set = entry.sets[position.setIndex]

        var attempt = workout
        attempt.entries[position.entryIndex].sets[position.setIndex].repsCompleted = set.targetReps ?? entry.plannedReps
        attempt.entries[position.entryIndex].sets[position.setIndex].completedAt = Date()

        let before = Set(wins(in: workout, overview: overview, unit: unit, exerciseId: exerciseId).map(\.key))
        return wins(in: attempt, overview: overview, unit: unit, exerciseId: exerciseId).filter {
            !before.contains($0.key) && $0.exerciseId == id && $0.kind != "PR_E1RM"
        }
    }

    // MARK: Helpers

    /// Same Epley-style estimate as the server.
    static func estimated1rm(_ weightKg: Double, _ reps: Int) -> Double {
        weightKg * (1 + Double(reps) / 30)
    }

    private static func display(_ kg: Double, _ unit: WeightUnit) -> Double {
        WeightMath.snapHalf(WeightMath.convertKgToUnit(kg, unit: unit))
    }

    private static func weightText(_ kg: Double, _ unit: WeightUnit) -> String {
        "\(ProgressFormat.amount(display(kg, unit))) \(unit.label)"
    }

    private static func volumeText(_ kg: Double, _ unit: WeightUnit) -> String {
        ProgressFormat.volume(kg, unit: unit)
    }

    private static func goalWin(_ goal: Goal, exerciseId: Int?) -> LiveWin {
        let kind: String
        switch goal.category {
        case "PLATE": kind = "MILESTONE_PLATE"
        case "ROUND_NUMBER": kind = "MILESTONE_ROUND"
        case "LIFETIME_VOLUME" where !goal.isCustom: kind = "MILESTONE_LIFETIME_VOLUME"
        case "WORKOUT_VOLUME" where !goal.isCustom: kind = "PR_WORKOUT_VOLUME"
        default: kind = "GOAL_COMPLETED"
        }
        return LiveWin(
            key: "GOAL:\(goal.key)",
            kind: kind,
            title: goal.isCustom ? "Goal complete: \(goal.title)" : goal.title,
            detail: goal.note ?? (goal.isCustom ? "Custom goal achieved" : "Milestone reached"),
            exerciseId: exerciseId
        )
    }
}

/// Labels, icons and ordering shared by the Progress tab, history and the workout recap
/// (kept in step with web/src/lib/progress.ts).
enum ProgressFormat {
    static func icon(_ kind: String) -> String {
        switch kind {
        case "PR_WEIGHT": return "🏋️"
        case "PR_E1RM": return "📈"
        case "PR_EXERCISE_VOLUME": return "💪"
        case "PR_WORKOUT_VOLUME": return "🔥"
        case "MILESTONE_ROUND": return "🎯"
        case "MILESTONE_PLATE": return "🏆"
        case "MILESTONE_LIFETIME_VOLUME": return "⛰️"
        case "GOAL_COMPLETED": return "✅"
        default: return "⭐"
        }
    }

    /// Milestones/goals outrank PRs so the biggest win leads.
    static func rank(_ kind: String) -> Int {
        switch kind {
        case "GOAL_COMPLETED": return 0
        case "MILESTONE_PLATE": return 1
        case "MILESTONE_ROUND": return 2
        case "MILESTONE_LIFETIME_VOLUME": return 3
        case "PR_WEIGHT": return 4
        case "PR_WORKOUT_VOLUME": return 5
        case "PR_E1RM": return 6
        default: return 7
        }
    }

    static func sorted(_ items: [Achievement]) -> [Achievement] {
        items.enumerated()
            .sorted { (rank($0.element.kind), $0.offset) < (rank($1.element.kind), $1.offset) }
            .map(\.element)
    }

    /// Newest first; within the same workout, biggest win first.
    static func byRecency(_ items: [Achievement]) -> [Achievement] {
        items.sorted { a, b in
            let da = ISO8601.parse(a.achievedAt) ?? .distantPast
            let db = ISO8601.parse(b.achievedAt) ?? .distantPast
            if da != db { return da > db }
            if a.sessionId != b.sessionId { return a.sessionId > b.sessionId }
            return rank(a.kind) < rank(b.kind)
        }
    }

    static func categoryLabel(_ category: String) -> String {
        switch category {
        case "ROUND_NUMBER": return "Round number"
        case "PLATE": return "Plates"
        case "WORKOUT_VOLUME": return "Workout volume"
        case "LIFETIME_VOLUME": return "Lifetime"
        case "CUSTOM": return "Custom"
        default: return category
        }
    }

    /// Snapped to 0.5 with thousands separators: "1,234" / "102.5".
    static func amount(_ value: Double) -> String {
        let rounded = WeightMath.snapHalf(value)
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.minimumFractionDigits = rounded == rounded.rounded() ? 0 : 1
        formatter.maximumFractionDigits = formatter.minimumFractionDigits
        return formatter.string(from: NSNumber(value: rounded)) ?? "\(rounded)"
    }

    /// Whole-unit volume, e.g. "12,345 lb".
    static func volume(_ kg: Double, unit: WeightUnit) -> String {
        "\(amount(WeightMath.convertKgToUnit(kg, unit: unit).rounded())) \(unit.label)"
    }

    static func goalRemaining(_ goal: Goal) -> String {
        if goal.achieved { return "Done" }
        if goal.currentValue <= 0 { return "No \(goal.targetReps > 1 ? "\(goal.targetReps)-rep " : "")sets yet" }
        let remaining = max(0, goal.targetValue - goal.currentValue)
        let reps = goal.kind == .liftWeight && goal.targetReps > 1 ? " for \(goal.targetReps) reps" : ""
        return "\(amount(remaining)) \(goal.unit) to go\(reps)"
    }

    static func goalCurrent(_ goal: Goal) -> String {
        "\(amount(goal.currentValue)) / \(amount(goal.targetValue)) \(goal.unit)"
    }

    static func shortDate(_ value: String?) -> String {
        guard let date = ISO8601.parse(value) else { return "—" }
        return date.formatted(.dateTime.month(.abbreviated).day().year())
    }

    /// Goals worth showing before a workout: unfinished ones for its exercises, plus workout volume.
    static func upcomingGoals(_ goals: [Goal], exerciseIds: Set<Int>, limit: Int = 4) -> [Goal] {
        Array(goals
            .filter { !$0.achieved && ($0.exerciseId.map(exerciseIds.contains) ?? ($0.category == "WORKOUT_VOLUME")) }
            .sorted { a, b in
                if a.isCustom != b.isCustom { return a.isCustom }
                return a.progress > b.progress
            }
            .prefix(limit))
    }
}
