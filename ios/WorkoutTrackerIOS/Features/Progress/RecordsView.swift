import SwiftUI

@MainActor
final class RecordsViewModel: ObservableObject {
    @Published var loading = false
    @Published var saving = false
    @Published var errorMessage = ""
    @Published var infoMessage = ""
    @Published var overview: ProgressOverview?
    @Published var exercises: [KnownExercise] = []

    func load(api: WorkoutAPI, unit: WeightUnit, store: OfflineWorkoutStore) async {
        loading = overview == nil
        errorMessage = ""
        defer { loading = false }
        do {
            async let data = api.fetchProgressOverview(unit: unit)
            async let known = api.fetchExercises()
            let fresh = try await data
            overview = fresh
            exercises = (try? await known) ?? exercises
            store.cacheProgress(overview: fresh, plan: nil)
        } catch {
            // Offline: fall back to what was cached at the last sync.
            if overview == nil { overview = store.progressOverview }
            errorMessage = error.localizedDescription
        }
    }

    func perform(_ success: String? = nil, api: WorkoutAPI, unit: WeightUnit, store: OfflineWorkoutStore,
                 _ action: () async throws -> String?) async -> Bool {
        saving = true
        errorMessage = ""
        infoMessage = ""
        defer { saving = false }
        do {
            infoMessage = try await action() ?? success ?? ""
            await load(api: api, unit: unit, store: store)
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    var activeGoals: [Goal] {
        (overview?.goals ?? []).filter { !$0.achieved }.sorted { a, b in
            if a.isCustom != b.isCustom { return a.isCustom }
            return a.progress > b.progress
        }
    }

    var completedCustomGoals: [Goal] {
        (overview?.goals ?? []).filter { $0.achieved && $0.isCustom }.sorted {
            (ISO8601.parse($0.achievedAt) ?? .distantPast) > (ISO8601.parse($1.achievedAt) ?? .distantPast)
        }
    }

    var trophyCount: Int { overview?.goals.filter(\.achieved).count ?? 0 }

    func nextGoal(category: String) -> Goal? {
        overview?.goals.first { $0.category == category && !$0.achieved }
    }

    /// Plate / round-number rungs for one lift: the next ones plus those already reached.
    func ladder(_ record: ExerciseRecord, category: String) -> [Goal] {
        let rungs = (overview?.goals ?? [])
            .filter { $0.exerciseId == record.exerciseId && $0.category == category }
            .sorted { $0.targetValue < $1.targetValue }
        let done = rungs.filter(\.achieved)
        // Plates are rare enough to show them all; round numbers keep the most recent few.
        let keep = category == "PLATE" ? done : Array(done.suffix(3))
        return keep + rungs.filter { !$0.achieved }
    }
}

/// Records, milestones and goals (web: /progress).
struct RecordsView: View {
    @EnvironmentObject private var settings: AppSettings
    @EnvironmentObject private var store: OfflineWorkoutStore
    @StateObject private var model = RecordsViewModel()
    @State private var creatingGoal = false
    @State private var removingGoal: Goal?
    @State private var showAllWins = false

    private var api: WorkoutAPI { settings.api }
    private var unit: WeightUnit { settings.weightUnit }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    header

                    if model.loading { ProgressView().tint(Neon.yellow) }
                    if !model.errorMessage.isEmpty {
                        Text(model.errorMessage.uppercased())
                            .font(Neon.mono(13, relativeTo: .footnote))
                            .foregroundStyle(Neon.red)
                    }
                    if !model.infoMessage.isEmpty {
                        Text(model.infoMessage.uppercased())
                            .font(Neon.mono(13, relativeTo: .footnote))
                            .foregroundStyle(Neon.cyan)
                    }

                    if let overview = model.overview {
                        if overview.stats.totalWorkouts == 0 {
                            Text("FINISH YOUR FIRST WORKOUT AND YOUR RECORDS, MILESTONES AND AUTO-GOALS SHOW UP HERE.")
                                .font(Neon.mono(13, relativeTo: .footnote))
                                .foregroundStyle(Neon.muted)
                                .neonPanel()
                        } else {
                            statTiles(overview.stats)
                            goalsSection
                        }
                        Button("+ Set your own goal") { creatingGoal = true }
                            .buttonStyle(NeonButtonStyle(kind: .ghost, height: 46, fontSize: 14))
                        if !overview.exerciseRecords.isEmpty {
                            recordsSection(overview.exerciseRecords)
                        }
                        if !overview.recentAchievements.isEmpty {
                            winsSection(overview.recentAchievements)
                        }
                        if !model.completedCustomGoals.isEmpty {
                            Kicker(text: "// COMPLETED GOALS", color: Neon.pink).padding(.top, 4)
                            ForEach(model.completedCustomGoals) { goal in
                                GoalProgressRow(goal: goal) { removingGoal = $0 }
                            }
                        }
                    }
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
            .neonTabBarClearance()
            .background(NeonBackground())
            .toolbar(.hidden, for: .navigationBar)
            .task { await model.load(api: api, unit: unit, store: store) }
            .refreshable { await model.load(api: api, unit: unit, store: store) }
            .onChange(of: settings.weightUnit) {
                Task { await model.load(api: api, unit: unit, store: store) }
            }
            // A finished workout changes records: refresh once it has uploaded.
            .onChange(of: store.lastUpload?.sessionId) {
                Task { await model.load(api: api, unit: unit, store: store) }
            }
            .sheet(isPresented: $creatingGoal) {
                CreateGoalSheet(
                    unit: unit,
                    overview: model.overview,
                    exercises: goalExercises,
                    saving: model.saving
                ) { kind, exerciseId, target, reps, note in
                    Task {
                        let ok = await model.perform(api: api, unit: unit, store: store) {
                            let goal = try await api.createGoal(
                                kind: kind, targetValue: target, unit: unit, exerciseId: exerciseId, targetReps: reps, note: note
                            )
                            return "🎯 Goal set: \(goal.title)"
                        }
                        if ok { creatingGoal = false }
                    }
                } onCancel: {
                    creatingGoal = false
                }
                .neonSheet()
            }
            .neonDialog(
                item: $removingGoal,
                title: { _ in "Remove goal?" },
                message: { goal in goal.title },
                buttons: { goal in
                    [
                        NeonDialogButton(title: "Remove", kind: .danger) {
                            guard let id = goal.customGoalId else { return }
                            Task {
                                _ = await model.perform("Goal removed", api: api, unit: unit, store: store) {
                                    try await api.deleteGoal(goalId: id)
                                    return nil
                                }
                            }
                        },
                        .cancel()
                    ]
                }
            )
        }
    }

    /// Exercises a lift goal can target: ones with records first, then the rest you've used.
    private var goalExercises: [KnownExercise] {
        let records = model.overview?.exerciseRecords ?? []
        var out = records.map {
            KnownExercise(id: $0.exerciseId, name: $0.exerciseName, stravaExerciseType: nil, stravaName: nil, stravaLabel: nil)
        }
        let seen = Set(out.map(\.id))
        out += model.exercises.filter { $0.id > 0 && !seen.contains($0.id) }
        return out
    }

    // MARK: Header + stats

    private var header: some View {
        HStack(alignment: .bottom) {
            VStack(alignment: .leading, spacing: 0) {
                Kicker(text: "RECORDS // MILESTONES // GOALS", color: Neon.pink)
                Text("PROGRESS")
                    .font(Neon.head(44, .bold, relativeTo: .largeTitle))
                    .tracking(2)
                    .foregroundStyle(Neon.yellow)
                    .glitch(2)
            }
            Spacer()
            if model.overview != nil {
                Text("🏆 \(model.trophyCount)")
                    .font(Neon.mono(16))
                    .foregroundStyle(Neon.yellow)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .overlay(Rectangle().strokeBorder(Neon.yellow.opacity(0.6), lineWidth: 1))
                    .padding(.bottom, 8)
                    .accessibilityLabel("\(model.trophyCount) milestones and goals achieved")
            }
        }
        .padding(.top, 8)
    }

    private func statTiles(_ stats: ProgressStats) -> some View {
        let columns = [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)]
        return LazyVGrid(columns: columns, spacing: 10) {
            tile("Best workout", value: stats.bestWorkoutVolumeKg.map { ProgressFormat.volume($0, unit: unit) } ?? "—",
                 detail: [stats.bestWorkoutName, stats.bestWorkoutAt.map { ProgressFormat.shortDate($0) }].compactMap { $0 }.joined(separator: " · "),
                 footer: model.nextGoal(category: "WORKOUT_VOLUME").map { "NEXT: \(ProgressFormat.amount($0.targetValue)) \($0.unit)" },
                 highlight: true)
            tile("Lifetime lifted", value: ProgressFormat.volume(stats.lifetimeVolumeKg, unit: unit),
                 detail: model.nextGoal(category: "LIFETIME_VOLUME").map { "NEXT \(ProgressFormat.amount($0.targetValue)) \($0.unit)" } ?? "",
                 progress: model.nextGoal(category: "LIFETIME_VOLUME")?.progress)
            tile("Workouts", value: "\(stats.totalWorkouts)",
                 detail: "\(stats.totalSets.formatted()) sets · \(stats.totalReps.formatted()) reps")
            tile("Wins · 30 days", value: "\(stats.achievementsLast30Days)", detail: "PRs, milestones & goals")
        }
    }

    private func tile(_ title: String, value: String, detail: String, footer: String? = nil, progress: Double? = nil, highlight: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Kicker(text: title, color: highlight ? Neon.yellow : Neon.muted)
            Text(value)
                .font(Neon.head(22, .bold, relativeTo: .title2))
                .foregroundStyle(Neon.white)
                .lineLimit(1)
                .minimumScaleFactor(0.6)
            if let progress { NeonProgressBar(progress: progress, height: 4) }
            Text(detail.uppercased())
                .font(Neon.mono(10, relativeTo: .caption2))
                .foregroundStyle(Neon.muted)
                .lineLimit(2)
            if let footer {
                Text(footer.uppercased())
                    .font(Neon.mono(10, relativeTo: .caption2))
                    .foregroundStyle(Neon.cyan)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, minHeight: 84, alignment: .topLeading)
        .neonPanel(edge: highlight ? AnyShapeStyle(Neon.heroEdge) : AnyShapeStyle(Neon.line), padding: 10)
    }

    // MARK: Goals

    @ViewBuilder
    private var goalsSection: some View {
        Kicker(text: "// ACTIVE GOALS", color: Neon.pink).padding(.top, 4)
        Text("AUTO GOALS POINT AT YOUR NEXT ROUND NUMBER AND, ON BARBELL LIFTS, YOUR NEXT FULL PLATE.")
            .font(Neon.mono(11, relativeTo: .caption))
            .foregroundStyle(Neon.muted)
        ForEach(model.activeGoals) { goal in
            GoalProgressRow(goal: goal) { removingGoal = $0 }
        }
    }

    // MARK: Records

    @ViewBuilder
    private func recordsSection(_ records: [ExerciseRecord]) -> some View {
        Kicker(text: "// PERSONAL RECORDS", color: Neon.pink).padding(.top, 4)
        ForEach(records) { record in
            recordCard(record)
        }
    }

    private func weight(_ kg: Double) -> String {
        "\(plain(kg)) \(unit.label)"
    }

    /// Display weight without a trailing ".0" (matches web).
    private func plain(_ kg: Double) -> String {
        ProgressFormat.amount(WeightMath.convertKgToUnit(kg, unit: unit))
    }

    private func recordCard(_ record: ExerciseRecord) -> some View {
        let perHand = record.weightPerHand ? " (PER HAND)" : ""
        return VStack(alignment: .leading, spacing: 10) {
            Text(record.exerciseName.uppercased())
                .font(Neon.head(18, .bold, relativeTo: .headline))
                .tracking(1)
                .foregroundStyle(Neon.white)

            HStack(spacing: 8) {
                equipmentMenu(record)
                if Equipment.supportsWeightPerHand(record.equipment) {
                    weightModeMenu(record)
                }
            }

            let columns = [GridItem(.flexible(), alignment: .topLeading), GridItem(.flexible(), alignment: .topLeading)]
            LazyVGrid(columns: columns, alignment: .leading, spacing: 10) {
                if let heaviest = record.heaviest {
                    stat("Heaviest\(perHand)", "\(weight(heaviest.weightKg)) × \(heaviest.reps)", ProgressFormat.shortDate(heaviest.achievedAt))
                }
                if let e1rm = record.bestEstimated1rm {
                    stat("Est. 1RM\(perHand)", weight(e1rm.valueKg), "\(weight(e1rm.weightKg)) × \(e1rm.reps)")
                }
                if let best = record.bestWorkoutVolume {
                    stat("Best session", ProgressFormat.volume(best.valueKg, unit: unit), ProgressFormat.shortDate(best.achievedAt))
                }
                stat("All-time", ProgressFormat.volume(record.totalVolumeKg, unit: unit), "\(record.workoutCount) workouts · \(record.totalReps) reps")
            }

            if !record.repMaxes.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Kicker(text: "Best for reps\(perHand)")
                    ScrollView(.horizontal) {
                        HStack(spacing: 6) {
                            ForEach(record.repMaxes, id: \.reps) { rm in
                                Text("\(Text(verbatim: "\(rm.reps)RM").foregroundStyle(Neon.muted)) \(plain(rm.weightKg))")
                                    .font(Neon.mono(12))
                                    .foregroundStyle(Neon.white)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 4)
                                    .overlay(Rectangle().strokeBorder(Neon.line, lineWidth: 1))
                            }
                        }
                    }
                    .scrollIndicators(.hidden)
                }
            }

            ForEach(["PLATE", "ROUND_NUMBER"], id: \.self) { category in
                let rungs = model.ladder(record, category: category)
                if !rungs.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Kicker(text: category == "PLATE" ? "Plates" : "Milestones")
                        ScrollView(.horizontal) {
                            HStack(spacing: 6) {
                                ForEach(rungs) { rung in
                                    Text("\(rung.achieved ? "✓" : "→") \(ProgressFormat.amount(rung.targetValue))")
                                        .font(Neon.mono(12))
                                        .foregroundStyle(rung.achieved ? .black : Neon.cyan)
                                        .padding(.horizontal, 7)
                                        .padding(.vertical, 4)
                                        .background(rung.achieved ? Neon.yellow : Color.clear, in: Rectangle())
                                        .overlay(Rectangle().strokeBorder(rung.achieved ? Neon.yellow : Neon.cyan.opacity(0.5), lineWidth: 1))
                                        .accessibilityLabel(rung.achieved ? "\(rung.title), reached" : "Next: \(rung.title)")
                                }
                            }
                        }
                        .scrollIndicators(.hidden)
                    }
                }
            }
        }
        .neonPanel()
    }

    private func stat(_ title: String, _ value: String, _ detail: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Kicker(text: title)
            Text(value.uppercased())
                .font(Neon.mono(16, relativeTo: .body))
                .foregroundStyle(Neon.yellow)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
            Text(detail.uppercased())
                .font(Neon.mono(10, relativeTo: .caption2))
                .foregroundStyle(Neon.muted)
        }
    }

    private func menuLabel(_ title: String, _ value: String) -> some View {
        HStack(spacing: 4) {
            Text("\(Text(verbatim: title.uppercased()).foregroundStyle(Neon.muted)) \(value.uppercased())")
            Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
        }
        .font(Neon.mono(11, relativeTo: .caption))
        .foregroundStyle(Neon.cyan)
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .overlay(Rectangle().strokeBorder(Neon.cyan.opacity(0.45), lineWidth: 1))
    }

    private func equipmentMenu(_ record: ExerciseRecord) -> some View {
        Menu {
            Button {
                setEquipment(record, nil)
            } label: {
                checkLabel("Auto (\(Equipment.label(record.equipmentAuto)))", record.equipmentOverride == nil)
            }
            ForEach(Equipment.allCases) { option in
                Button {
                    setEquipment(record, option)
                } label: {
                    checkLabel(option.label, record.equipmentOverride == option.rawValue)
                }
            }
        } label: {
            menuLabel("Equip", Equipment.label(record.equipment) + (record.equipmentOverride == nil ? " · auto" : ""))
        }
        .disabled(model.saving)
        .accessibilityLabel("Equipment for \(record.exerciseName): \(Equipment.label(record.equipment))")
    }

    private func weightModeMenu(_ record: ExerciseRecord) -> some View {
        Menu {
            Button {
                setPerHand(record, nil)
            } label: {
                checkLabel("Auto (\(record.weightPerHandAuto ? "per hand" : "total"))", record.weightPerHandOverride == nil)
            }
            Button {
                setPerHand(record, true)
            } label: {
                checkLabel("Per hand ×2", record.weightPerHandOverride == true)
            }
            Button {
                setPerHand(record, false)
            } label: {
                checkLabel("Total", record.weightPerHandOverride == false)
            }
        } label: {
            menuLabel("Weight", record.weightPerHand ? "Per hand ×2" : "Total")
        }
        .disabled(model.saving)
        .accessibilityHint("Per hand: the weight of each dumbbell, so volume counts both.")
    }

    @ViewBuilder
    private func checkLabel(_ title: String, _ checked: Bool) -> some View {
        if checked { Label(title, systemImage: "checkmark") } else { Text(title) }
    }

    private func setEquipment(_ record: ExerciseRecord, _ equipment: Equipment?) {
        Task {
            _ = await model.perform(api: api, unit: unit, store: store) {
                try await api.setExerciseEquipment(exerciseId: record.exerciseId, equipment: equipment)
            }
        }
    }

    private func setPerHand(_ record: ExerciseRecord, _ perHand: Bool?) {
        Task {
            _ = await model.perform(api: api, unit: unit, store: store) {
                try await api.setExerciseWeightPerHand(exerciseId: record.exerciseId, perHand: perHand)
            }
        }
    }

    // MARK: Wins

    @ViewBuilder
    private func winsSection(_ achievements: [Achievement]) -> some View {
        let wins = ProgressFormat.byRecency(achievements)
        Kicker(text: "// RECENT WINS", color: Neon.pink).padding(.top, 4)
        ForEach(showAllWins ? wins : Array(wins.prefix(12))) { item in
            AchievementRow(item, showDate: true)
        }
        if wins.count > 12 {
            Button(showAllWins ? "Show fewer" : "Show \(wins.count - 12) more") { showAllWins.toggle() }
                .buttonStyle(NeonLinkStyle(color: Neon.cyan))
        }
    }
}

/// Custom goal: lift X (for N reps), workout volume, or lifetime volume.
private struct CreateGoalSheet: View {
    let unit: WeightUnit
    let overview: ProgressOverview?
    let exercises: [KnownExercise]
    let saving: Bool
    let onCreate: (GoalKind, Int?, Double, Int, String?) -> Void
    let onCancel: () -> Void

    @State private var kind: GoalKind = .liftWeight
    @State private var exerciseId: Int?
    @State private var target = ""
    @State private var reps = 1
    @State private var note = ""

    private var targetValue: Double? {
        Double(target.replacingOccurrences(of: ",", with: ".")).flatMap { $0 > 0 ? $0 : nil }
    }

    private var canSave: Bool {
        targetValue != nil && (kind != .liftWeight || exerciseId != nil) && !saving
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Type", selection: $kind) {
                        ForEach(GoalKind.allCases) { Text($0.label).tag($0) }
                    }
                    if kind == .liftWeight {
                        Picker("Exercise", selection: $exerciseId) {
                            if exerciseId == nil { Text("Choose").tag(Int?.none) }
                            ForEach(exercises, id: \.id) { Text($0.name).tag(Int?.some($0.id)) }
                        }
                    }
                } header: {
                    NeonSectionHeader(text: "Goal")
                }
                .neonRows()

                Section {
                    HStack {
                        Text("TARGET").font(Neon.mono(16))
                        Spacer()
                        TextField("0", text: $target)
                            .keyboardType(.decimalPad)
                            .multilineTextAlignment(.trailing)
                            .font(Neon.mono(18))
                            .foregroundStyle(Neon.yellow)
                            .frame(width: 120)
                        Text(unit.label.uppercased()).font(Neon.mono(14)).foregroundStyle(Neon.muted)
                    }
                    if kind == .liftWeight {
                        Stepper(value: $reps, in: 1...100) {
                            Text("REPS  \(Text(verbatim: "\(reps)").foregroundStyle(Neon.yellow))").font(Neon.mono(16))
                        }
                    }
                    TextField("Note (optional), e.g. Before summer", text: $note)
                        .font(Neon.mono(15))
                } header: {
                    NeonSectionHeader(text: "Target")
                } footer: {
                    NeonFootnote(text: kind == .liftWeight
                        ? "MET BY ANY SET AT THIS WEIGHT FOR AT LEAST THIS MANY REPS."
                        : "TOTAL WEIGHT × REPS\(kind == .workoutVolume ? " IN ONE WORKOUT" : " ACROSS ALL WORKOUTS").")
                }
                .neonRows()
            }
            .neonForm()
            .navigationTitle("NEW GOAL")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    NeonToolbarButton(title: "Cancel", color: Neon.muted, action: onCancel)
                }
                .neonToolbarItem()
                ToolbarItem(placement: .confirmationAction) {
                    NeonToolbarButton(title: "Add") {
                        guard let value = targetValue else { return }
                        let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
                        onCreate(kind, kind == .liftWeight ? exerciseId : nil, value, kind == .liftWeight ? reps : 1, trimmed.isEmpty ? nil : trimmed)
                    }
                    .disabled(!canSave)
                }
                .neonToolbarItem()
            }
            .onAppear {
                if exerciseId == nil { exerciseId = exercises.first?.id }
                suggestTarget()
            }
            .onChange(of: kind) { suggestTarget() }
            .onChange(of: exerciseId) { suggestTarget() }
        }
    }

    /// Pre-fill with the matching auto goal so custom goals start from something sane.
    private func suggestTarget() {
        guard let overview else { return }
        let next: Goal?
        switch kind {
        case .liftWeight:
            next = overview.goals
                .filter { !$0.achieved && $0.exerciseId == exerciseId && $0.unit == unit.rawValue }
                .min { $0.targetValue < $1.targetValue }
        case .workoutVolume:
            next = overview.goals.first { !$0.achieved && $0.category == "WORKOUT_VOLUME" }
        case .lifetimeVolume:
            next = overview.goals.first { !$0.achieved && $0.category == "LIFETIME_VOLUME" }
        }
        target = next.map { ProgressFormat.amount($0.targetValue).replacingOccurrences(of: ",", with: "") } ?? ""
    }
}
