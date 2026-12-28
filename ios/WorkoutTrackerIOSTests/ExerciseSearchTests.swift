import XCTest
@testable import WorkoutTrackerIOS

/// Mirrors web/src/lib/exercise-search.test.ts.
final class ExerciseSearchTests: XCTestCase {
    private static func cat(_ type: String, _ name: String, _ category: String, _ aliases: [String] = []) -> CatalogExercise {
        CatalogExercise(sourceExerciseId: type, canonicalName: name, movementCategory: category, aliases: aliases)
    }

    private let catalog: [CatalogExercise] = [
        ExerciseSearchTests.cat("BARBELL_BACK_SQUAT", "Barbell Back Squat", "Squat", ["Squat", "Back Squat"]),
        ExerciseSearchTests.cat("BARBELL_FRONT_SQUAT", "Barbell Front Squat", "Squat"),
        ExerciseSearchTests.cat("GOBLET_SQUAT", "Goblet Squat", "Squat"),
        ExerciseSearchTests.cat("OVERHEAD_BARBELL_PRESS", "Overhead Barbell Press", "Shoulder Press", ["OHP", "Overhead Press"]),
        ExerciseSearchTests.cat("LAT_PULLDOWN", "Lat Pulldown", "Pull-Up", ["Pulldown"]),
        ExerciseSearchTests.cat("PULL_UP_GENERIC", "Pull-Up (Generic)", "Pull-Up", ["Pull-Up", "Pullup"]),
        ExerciseSearchTests.cat("TOTAL_BODY_GENERIC", "Total Body (Generic)", "Total Body")
    ]

    private let known: [KnownExercise] = [
        KnownExercise(id: 1, name: "Squat", stravaExerciseType: "BARBELL_BACK_SQUAT",
                      stravaName: "Barbell Back Squat", stravaLabel: "Barbell Back Squat"),
        KnownExercise(id: 2, name: "Lat Pulldown", stravaExerciseType: "LAT_PULLDOWN",
                      stravaName: "Lat Pulldown", stravaLabel: nil),
        KnownExercise(id: 3, name: "Zercher Thing", stravaExerciseType: "TOTAL_BODY_GENERIC",
                      stravaName: "Total Body (Generic)", stravaLabel: "Total Body (Generic)")
    ]

    private func names(_ query: String) -> [String] {
        ExerciseSearch.search(query, known: known, catalog: catalog).map { "\($0.kind.rawValue):\($0.name)" }
    }

    func testPrefersExistingExerciseAndHidesItsStravaEntry() {
        XCTAssertEqual(names("squat"), ["known:Squat", "catalog:Goblet Squat", "catalog:Barbell Front Squat"])
        XCTAssertEqual(names("barbell back"), ["known:Squat", "custom:barbell back"])
    }

    func testMatchesAliasesAndWordPrefixes() {
        XCTAssertEqual(names("ohp").first, "catalog:Overhead Barbell Press")
        XCTAssertEqual(names("ov pr").first, "catalog:Overhead Barbell Press")
        XCTAssertEqual(names("pullup").first, "catalog:Pull-Up (Generic)")
    }

    func testOffersCustomUnlessTextNamesSomethingExactly() {
        XCTAssertEqual(names("Hotel band thing"), ["custom:Hotel band thing"])
        XCTAssertEqual(names("lat pulldown"), ["known:Lat Pulldown"])
        XCTAssertFalse(names("goblet squat").contains("custom:goblet squat"))
        XCTAssertEqual(names("  "), [])
    }

    func testBrowseListsStravaByCategoryWithoutLinkedOnes() {
        let groups = ExerciseSearch.browseCatalog(known: known, catalog: catalog)
        XCTAssertEqual(groups.map(\.title), ["Squat", "Shoulder Press", "Pull-Up", "Total Body"])
        XCTAssertEqual(groups[0].choices.map(\.name), ["Barbell Front Squat", "Goblet Squat"])
        XCTAssertEqual(groups[2].choices.map(\.name), ["Pull-Up (Generic)"])
        XCTAssertEqual(ExerciseSearch.knownChoices(known: known, catalog: catalog).map(\.name),
                       ["Lat Pulldown", "Squat", "Zercher Thing"])
    }

    func testDescribesWhatTheNameIsOnStrava() {
        XCTAssertEqual(ExerciseSearch.describe("squat", known: known, catalog: catalog), "Strava: Barbell Back Squat")
        XCTAssertEqual(ExerciseSearch.describe("Lat Pulldown", known: known, catalog: catalog), "Strava exercise")
        XCTAssertEqual(ExerciseSearch.describe("goblet squat", known: known, catalog: catalog), "Strava exercise · Squat")
        XCTAssertEqual(ExerciseSearch.describe("My Move", known: known, catalog: catalog),
                       "Custom exercise · Strava: Total Body (Generic)")
        XCTAssertNil(ExerciseSearch.describe("", known: known, catalog: catalog))
        XCTAssertTrue(ExerciseSearch.isExactMatch("GOBLET SQUAT", known: known, catalog: catalog))
        XCTAssertFalse(ExerciseSearch.isExactMatch("gob", known: known, catalog: catalog))
    }
}
