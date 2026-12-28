import Foundation

/// A row in the exercise picker.
struct ExerciseChoice: Identifiable, Hashable {
    enum Kind: String { case known, catalog, custom }

    let kind: Kind
    let name: String
    /// For existing exercises with their own name: the Strava name shown beside it.
    var label: String? = nil
    /// Strava's group, e.g. "Squat".
    var category: String? = nil

    var id: String { "\(kind.rawValue)-\(name)" }
}

struct ExerciseChoiceGroup: Identifiable {
    let title: String
    let choices: [ExerciseChoice]
    var id: String { title }
}

/// Exercise picking: search the user's existing exercises and Strava's exercise catalog, with a
/// fallback to a custom name. Mirrors web/src/lib/exercise-search.ts:
/// - Picking a Strava exercise uses its name ("Barbell Back Squat") and uploads as that type.
/// - Any other name is a custom exercise, uploaded to Strava as Total Body (Generic).
/// - An existing exercise with its own name shows its Strava name as a label ("Squat" ·
///   Barbell Back Squat), and its Strava entry is hidden so picking reuses the existing exercise.
enum ExerciseSearch {
    static let customStravaType = "TOTAL_BODY_GENERIC"
    static let customStravaName = "Total Body (Generic)"

    static func normalize(_ value: String) -> String {
        let lowered = value.lowercased().replacingOccurrences(of: "['’`]", with: "", options: .regularExpression)
        return lowered
            .replacingOccurrences(of: "[^a-z0-9]+", with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespaces)
    }

    private static func words(_ value: String) -> [String] {
        normalize(value).split(separator: " ").map(String.init)
    }

    /// Every query word is the start of some word in `haystack`.
    private static func allPrefixMatch(_ queryWords: [String], _ haystack: [String]) -> Bool {
        queryWords.allSatisfy { q in haystack.contains { $0.hasPrefix(q) } }
    }

    /// Lower is better; nil = no match.
    private static func score(_ query: String, _ queryWords: [String], name: String, alsoMatch: [String], category: String?) -> Int? {
        let key = normalize(name)
        if key == query { return 0 }
        if alsoMatch.contains(where: { normalize($0) == query }) { return 1 }
        if key.hasPrefix(query) { return 2 }
        if allPrefixMatch(queryWords, words(name)) { return 3 }
        if alsoMatch.contains(where: { allPrefixMatch(queryWords, words($0)) }) { return 4 }
        if allPrefixMatch(queryWords, words(name) + words(category ?? "")) { return 5 }
        return nil
    }

    private static func categories(_ catalog: [CatalogExercise]) -> [String: String] {
        var out: [String: String] = [:]
        for item in catalog { out[item.sourceExerciseId] = item.movementCategory }
        return out
    }

    /// Strava types already represented by an existing exercise (except the shared custom type).
    private static func claimedTypes(_ known: [KnownExercise]) -> Set<String> {
        Set(known.compactMap(\.stravaExerciseType).filter { $0 != customStravaType })
    }

    private static func knownChoice(_ exercise: KnownExercise, _ categories: [String: String]) -> ExerciseChoice {
        ExerciseChoice(
            kind: .known,
            name: exercise.name,
            label: exercise.stravaLabel,
            category: exercise.stravaExerciseType.flatMap { categories[$0] }
        )
    }

    /// Ranked choices for what's typed. Existing exercises rank ahead of catalog entries that
    /// match equally well. A custom option is appended unless the text exactly names something.
    static func search(_ rawQuery: String, known: [KnownExercise], catalog: [CatalogExercise], limit: Int = 50) -> [ExerciseChoice] {
        let query = normalize(rawQuery)
        guard !query.isEmpty else { return [] }
        let queryWords = query.split(separator: " ").map(String.init)
        let categoryByType = categories(catalog)
        let claimed = claimedTypes(known)
        let knownKeys = Set(known.map { normalize($0.name) })

        struct Ranked { let choice: ExerciseChoice; let score: Int; let group: Int }
        var ranked: [Ranked] = []
        for exercise in known {
            guard let s = score(query, queryWords, name: exercise.name, alsoMatch: exercise.stravaName.map { [$0] } ?? [], category: nil) else { continue }
            ranked.append(Ranked(choice: knownChoice(exercise, categoryByType), score: s, group: 0))
        }
        for item in catalog where !claimed.contains(item.sourceExerciseId) && !knownKeys.contains(normalize(item.canonicalName)) {
            guard let s = score(query, queryWords, name: item.canonicalName, alsoMatch: item.aliases, category: item.movementCategory) else { continue }
            ranked.append(Ranked(choice: ExerciseChoice(kind: .catalog, name: item.canonicalName, category: item.movementCategory), score: s, group: 1))
        }
        ranked.sort {
            if $0.score != $1.score { return $0.score < $1.score }
            if $0.group != $1.group { return $0.group < $1.group }
            if $0.choice.name.count != $1.choice.name.count { return $0.choice.name.count < $1.choice.name.count }
            return $0.choice.name.lowercased() < $1.choice.name.lowercased()
        }

        var choices = ranked.prefix(limit).map(\.choice)
        if !choices.contains(where: { normalize($0.name) == query }) {
            choices.append(ExerciseChoice(kind: .custom, name: rawQuery.trimmingCharacters(in: .whitespaces)))
        }
        return choices
    }

    /// Strava's exercises not already represented by an existing exercise, by category, in
    /// Strava's order (for browsing).
    static func browseCatalog(known: [KnownExercise], catalog: [CatalogExercise]) -> [ExerciseChoiceGroup] {
        let claimed = claimedTypes(known)
        let knownKeys = Set(known.map { normalize($0.name) })
        var order: [String] = []
        var byCategory: [String: [ExerciseChoice]] = [:]
        for item in catalog where !claimed.contains(item.sourceExerciseId) && !knownKeys.contains(normalize(item.canonicalName)) {
            let title = item.movementCategory ?? "Other"
            if byCategory[title] == nil { order.append(title) }
            byCategory[title, default: []].append(ExerciseChoice(kind: .catalog, name: item.canonicalName, category: item.movementCategory))
        }
        return order.map { ExerciseChoiceGroup(title: $0, choices: byCategory[$0] ?? []) }
    }

    /// The user's existing exercises, alphabetically.
    static func knownChoices(known: [KnownExercise], catalog: [CatalogExercise]) -> [ExerciseChoice] {
        let categoryByType = categories(catalog)
        return known
            .sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
            .map { knownChoice($0, categoryByType) }
    }

    /// True when `name` is exactly an existing or Strava exercise (i.e. it has been picked).
    static func isExactMatch(_ name: String, known: [KnownExercise], catalog: [CatalogExercise]) -> Bool {
        let key = normalize(name)
        guard !key.isEmpty else { return false }
        return known.contains { normalize($0.name) == key } || catalog.contains { normalize($0.canonicalName) == key }
    }

    /// One line explaining what a typed/picked name will be on Strava.
    static func describe(_ value: String, known: [KnownExercise], catalog: [CatalogExercise]) -> String? {
        let key = normalize(value)
        guard !key.isEmpty else { return nil }
        if let exercise = known.first(where: { normalize($0.name) == key }) {
            if let label = exercise.stravaLabel { return "Strava: \(label)" }
            return exercise.stravaName != nil ? "Strava exercise" : nil
        }
        if let item = catalog.first(where: { normalize($0.canonicalName) == key }) {
            return item.movementCategory.map { "Strava exercise · \($0)" } ?? "Strava exercise"
        }
        return "Custom exercise · Strava: \(customStravaName)"
    }
}
