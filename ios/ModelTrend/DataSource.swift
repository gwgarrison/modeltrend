import Foundation

/// Where grids and the manifest come from.
/// - Cloud (default): the public B2 bucket, `ProdDataBaseURL` in Info.plist (project.yml).
/// - Mac dev server: `python3 -m http.server 8000 -d pipeline/out` on the Mac. The simulator
///   reaches it as localhost; a phone uses the Mac's Bonjour name from `DEV_DATA_HOST`
///   (Local.xcconfig). Chosen under Advanced, or with the launch argument `-dataSource dev`.
enum DataSource {
    private static let key = "dataBaseURL"

    static var cloudURL: URL? {
        guard let s = Bundle.main.object(forInfoDictionaryKey: "ProdDataBaseURL") as? String,
              !s.isEmpty, let u = URL(string: s) else { return nil }
        return u
    }

    static var devURL: URL {
        #if targetEnvironment(simulator)
        return URL(string: "http://localhost:8000/")!
        #else
        if let s = Bundle.main.object(forInfoDictionaryKey: "DevDataBaseURL") as? String, let u = URL(string: s) {
            return u
        }
        return URL(string: "http://localhost:8000/")!
        #endif
    }

    static var defaultURL: URL {
        if UserDefaults.standard.string(forKey: "dataSource") == "dev" { return devURL }
        return cloudURL ?? devURL
    }

    static var baseURL: URL {
        get {
            if UserDefaults.standard.string(forKey: "dataSource") == "dev" { return devURL }  // dev hook wins
            if let s = UserDefaults.standard.string(forKey: key), let u = URL(string: s) { return u }
            return defaultURL
        }
        set { UserDefaults.standard.set(newValue.absoluteString, forKey: key) }
    }

    static func reset() { UserDefaults.standard.removeObject(forKey: key) }
}
