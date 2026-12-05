import Foundation

/// Launch-argument hooks for screenshots and testing, e.g.
/// `simctl launch … -initialModel hrrr -initialField t2m -initialMode Change -initialValidHours 24`
/// `-showGridCells YES -skipLocation YES -autoplay YES -initialRegion lat,lon,span -renderer cpu -dataSource dev -showAbout YES`.
/// Launch arguments land in UserDefaults' argument domain, so nothing is persisted.
/// Debug builds only: in Release (TestFlight / App Store) every hook reads as unset.
enum DevHooks {
    #if DEBUG
    static let enabled = true
    #else
    static let enabled = false
    #endif

    static func string(_ key: String) -> String? { enabled ? UserDefaults.standard.string(forKey: key) : nil }
    static func bool(_ key: String) -> Bool { enabled && UserDefaults.standard.bool(forKey: key) }
    static func integer(_ key: String) -> Int? {
        guard enabled, UserDefaults.standard.object(forKey: key) != nil else { return nil }
        return UserDefaults.standard.integer(forKey: key)
    }
}
