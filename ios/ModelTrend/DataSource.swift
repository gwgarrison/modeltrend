import Foundation

/// Where grids and the manifest come from. Dev: `python3 -m http.server 8000 -d pipeline/out`
/// on the Mac. The simulator reaches it as localhost; a phone uses the Mac's Bonjour name,
/// baked in at build time from `DEV_DATA_HOST` (Local.xcconfig). Overridable under Advanced.
enum DataSource {
    private static let key = "dataBaseURL"

    static var defaultURL: URL {
        #if targetEnvironment(simulator)
        return URL(string: "http://localhost:8000/")!
        #else
        if let s = Bundle.main.object(forInfoDictionaryKey: "DevDataBaseURL") as? String, let u = URL(string: s) {
            return u
        }
        return URL(string: "http://localhost:8000/")!
        #endif
    }

    static var baseURL: URL {
        get {
            if let s = UserDefaults.standard.string(forKey: key), let u = URL(string: s) { return u }
            return defaultURL
        }
        set { UserDefaults.standard.set(newValue.absoluteString, forKey: key) }
    }

    static func reset() { UserDefaults.standard.removeObject(forKey: key) }
}
