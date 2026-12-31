import XCTest
@testable import WorkoutTrackerIOS

/// Live PR toasts and "on the line" hints, worked out on the phone against cached records.
@MainActor
final class LiveRecordsTests: XCTestCase {
    private var store: OfflineWorkoutStore!

    override func setUp() async throws {
        StubURLProtocol.install()
        StubURLProtocol.handler = { _ in .failure(.notConnectedToInternet) }
        store = OfflineWorkoutStore(fileURL: Fixtures.tempFile())
    }

    // Squat (id 1): best 95 kg × 3. Lat Pulldown (id 2): best 40 kg × 10.
    // Best workout 1,000 kg; lifetime 9,500 kg.
    private static func overview(latPerHand: Bool = false) -> ProgressOverview {
        ProgressOverview(
            unit: "kg",
            stats: ProgressStats(
                totalWorkouts: 4, totalSets: 30, totalReps: 200, lifetimeVolumeKg: 9_500, bestWorkoutVolumeKg: 1_000,
                bestWorkoutSessionId: 3, bestWorkoutAt: "2026-01-01T10:00:00", bestWorkoutName: "Day A", achievementsLast30Days: 2
            ),
            exerciseRecords: [
                record(id: 1, name: "Squat", equipment: "BARBELL", heaviestKg: 95, reps: 3),
                record(id: 2, name: "Lat Pulldown", equipment: "CABLE", heaviestKg: 40, reps: 10, perHand: latPerHand)
            ],
            goals: [
                goal("auto:round:1:100", kind: .liftWeight, category: "ROUND_NUMBER", title: "Squat 100 kg", target: 100, exerciseId: 1),
                goal("auto:plate:1:140", kind: .liftWeight, category: "PLATE", title: "Squat 3 plates (140 kg)", target: 140, exerciseId: 1),
                goal("auto:round:1:90", kind: .liftWeight, category: "ROUND_NUMBER", title: "Squat 90 kg", target: 90, exerciseId: 1, achieved: true),
                goal("auto:lifetime:10000", kind: .lifetimeVolume, category: "LIFETIME_VOLUME", title: "Lifetime volume 10,000 kg", target: 10_000),
                goal("custom:1", kind: .workoutVolume, category: "CUSTOM", title: "Workout volume 2,000 kg", target: 2_000, custom: 1)
            ],
            recentAchievements: []
        )
    }

    private static func record(id: Int, name: String, equipment: String, heaviestKg: Double, reps: Int, perHand: Bool = false) -> ExerciseRecord {
        let lift = LiftRecord(valueKg: heaviestKg, weightKg: heaviestKg, reps: reps, sessionId: 3, achievedAt: "2026-01-01T10:00:00")
        let e1rm = LiftRecord(valueKg: LiveRecords.estimated1rm(heaviestKg, reps), weightKg: heaviestKg, reps: reps, sessionId: 3, achievedAt: "2026-01-01T10:00:00")
        return ExerciseRecord(
            exerciseId: id, exerciseName: name, equipment: equipment, equipmentAuto: equipment, equipmentOverride: nil,
            isBarbell: equipment == "BARBELL", weightPerHand: perHand, weightPerHandAuto: perHand, weightPerHandOverride: nil,
            heaviest: lift, bestEstimated1rm: e1rm, bestWorkoutVolume: nil, repMaxes: [RepMax(reps: reps, weightKg: heaviestKg)],
            totalSets: 10, totalReps: 50, totalVolumeKg: 4_000, workoutCount: 4, firstAt: nil, lastAt: nil
        )
    }

    private static func goal(_ key: String, kind: GoalKind, category: String, title: String, target: Double,
                             exerciseId: Int? = nil, achieved: Bool = false, custom: Int? = nil) -> Goal {
        Goal(
            key: key, source: custom == nil ? "AUTO" : "CUSTOM", kind: kind, category: category, title: title, unit: "kg",
            targetValue: target, targetKg: target, targetReps: 1, currentValue: 0, progress: 0, achieved: achieved,
            achievedAt: nil, achievedSessionId: nil, exerciseId: exerciseId, exerciseName: nil, customGoalId: custom,
            note: nil, createdAt: nil
        )
    }

    private func start(overview: ProgressOverview? = nil) {
        store.cacheProgress(overview: overview ?? Self.overview(), plan: nil)
        store.startWorkout(from: Fixtures.prescription())
    }

    private var workout: LocalWorkout { store.activeWorkout! }

    private func wins() -> [LiveWin] {
        LiveRecords.wins(in: workout, overview: store.progressOverview, unit: .kg) { $0.exerciseId }
    }

    private func onTheLine() -> [LiveWin] {
        LiveRecords.onTheLine(in: workout, overview: store.progressOverview, unit: .kg) { $0.exerciseId }
    }

    func testNothingWithoutCachedRecords() {
        store.startWorkout(from: Fixtures.prescription())
        store.completeSet(at: workout.pendingSetPosition()!, reps: 3)
        XCTAssertTrue(wins().isEmpty)
        XCTAssertTrue(onTheLine().isEmpty)
    }

    func testOnTheLineShowsHeaviestAndGoalsTheSetWouldHit() {
        start()
        let keys = onTheLine().map(\.key)
        // 100 kg beats 95 kg and completes the 100 kg round number, but not the 140 kg plate goal.
        XCTAssertEqual(Set(keys), ["PR_WEIGHT:1", "GOAL:auto:round:1:100"])
        // Milestones lead.
        XCTAssertEqual(keys.first, "GOAL:auto:round:1:100")
    }

    func testCompletedSetEarnsPRsOnceAndNothingIsLeftOnTheLine() {
        start()
        store.completeSet(at: workout.pendingSetPosition()!, reps: 3)
        let keys = Set(wins().map(\.key))
        XCTAssertTrue(keys.isSuperset(of: ["PR_WEIGHT:1", "PR_E1RM:1", "GOAL:auto:round:1:100"]))
        XCTAssertFalse(keys.contains("PR_WORKOUT_VOLUME"), "300 kg so far is under the 1,000 kg best")
        XCTAssertTrue(onTheLine().isEmpty, "already earned this workout")
        XCTAssertEqual(wins().first { $0.kind == "PR_WEIGHT" }?.detail, "100 kg × 3 (previous best 95 kg)")
    }

    func testFailedSetWithNoRepsEarnsNothing() {
        start()
        store.completeSet(at: workout.pendingSetPosition()!, reps: 0)
        XCTAssertTrue(wins().isEmpty)
    }

    func testUndoTakesTheWinBack() {
        start()
        store.completeSet(at: workout.pendingSetPosition()!, reps: 3)
        XCTAssertFalse(wins().isEmpty)
        store.undoLastSet()
        XCTAssertTrue(wins().isEmpty)
    }

    func testWorkoutAndLifetimeVolume() {
        start()
        while let position = workout.pendingSetPosition() {
            store.completeSet(at: position, reps: workout.entries[position.entryIndex].sets[position.setIndex].targetReps ?? 0)
        }
        // 3 × 3 × 100 + 2 × 10 × 40 = 1,700 kg: beats 1,000, passes lifetime 10,000, short of the 2,000 goal.
        let keys = Set(wins().map(\.key))
        XCTAssertTrue(keys.contains("PR_WORKOUT_VOLUME"))
        XCTAssertTrue(keys.contains("GOAL:auto:lifetime:10000"))
        XCTAssertFalse(keys.contains("GOAL:custom:1"))
        XCTAssertFalse(keys.contains("PR_WEIGHT:2"), "lat pulldown matched its best, didn't beat it")
    }

    func testPerHandWeightCountsBothImplementsInVolume() {
        start(overview: Self.overview(latPerHand: true))
        XCTAssertFalse(workout.entries[0].weightPerHand)
        XCTAssertTrue(workout.entries[1].weightPerHand, "taken from the cached records")
        store.completeSet(at: .init(entryIndex: 1, setIndex: 0), reps: 10)
        store.completeSet(at: .init(entryIndex: 1, setIndex: 1), reps: 10)
        XCTAssertEqual(workout.entries[1].completedVolumeKg, 1_600, accuracy: 0.001)
        // 1,600 kg beats the 1,000 kg best workout.
        XCTAssertTrue(wins().contains { $0.key == "PR_WORKOUT_VOLUME" })
    }

    func testAddedExerciseResolvesByName() {
        start()
        store.addExercise(name: "squat", sets: 1, reps: 1, weightKg: 100)
        let index = workout.entries.count - 1
        XCTAssertNil(workout.entries[index].exerciseId)
        XCTAssertEqual(store.exerciseId(named: "squat"), 1)
        XCTAssertEqual(workout.entries[index].equipmentType, "BARBELL")
        store.completeSet(at: .init(entryIndex: index, setIndex: 0), reps: 1)
        let resolved = LiveRecords.wins(in: workout, overview: store.progressOverview, unit: .kg) {
            $0.exerciseId ?? self.store.exerciseId(named: $0.exerciseName)
        }
        XCTAssertTrue(resolved.contains { $0.key == "PR_WEIGHT:1" })
    }

    func testRecordsCacheSurvivesRelaunch() {
        let file = Fixtures.tempFile()
        let first = OfflineWorkoutStore(fileURL: file)
        first.cacheProgress(overview: Self.overview(latPerHand: true), plan: nil)
        let reloaded = OfflineWorkoutStore(fileURL: file)
        XCTAssertEqual(reloaded.progressOverview?.exerciseRecords.count, 2)
        XCTAssertEqual(reloaded.exerciseTraits[2]?.weightPerHand, true)
    }

    func testUpcomingGoalsPutCustomFirstAndSkipOtherExercises() {
        let goals = Self.overview().goals + [
            Self.goal("auto:round:9:50", kind: .liftWeight, category: "ROUND_NUMBER", title: "Curl 50 kg", target: 50, exerciseId: 9),
            Self.goal("custom:2", kind: .liftWeight, category: "CUSTOM", title: "Squat 120 kg", target: 120, exerciseId: 1, custom: 2)
        ]
        let upcoming = ProgressFormat.upcomingGoals(goals, exerciseIds: [1, 2])
        XCTAssertEqual(upcoming.first?.key, "custom:2")
        XCTAssertFalse(upcoming.contains { $0.exerciseId == 9 })
        XCTAssertFalse(upcoming.contains { $0.achieved })
        XCTAssertFalse(upcoming.contains { $0.category == "LIFETIME_VOLUME" })
    }

    func testFormatting() {
        XCTAssertEqual(ProgressFormat.amount(1234), "1,234")
        XCTAssertEqual(ProgressFormat.amount(102.5), "102.5")
        XCTAssertEqual(ProgressFormat.volume(1000, unit: .lb), "2,205 lb")
        let goal = Self.goal("g", kind: .liftWeight, category: "CUSTOM", title: "t", target: 100, exerciseId: 1, custom: 2)
        XCTAssertEqual(ProgressFormat.goalRemaining(goal), "No sets yet")
    }
}
