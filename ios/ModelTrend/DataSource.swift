import Foundation
import ModelData

/// Where grids and the manifest come from.
/// - Cloud (default): the private B2 bucket, `ProdDataBaseURL` in Info.plist (project.yml),
///   read with a read-only key (`DataReadKeyID`/`DataReadKey`, from Local.xcconfig).
/// - Mac dev server: `python3 -m http.server 8000 -d pipeline/out` on the Mac. The simulator
///   reaches it as localhost; a phone uses the Mac's Bonjour name from `DEV_DATA_HOST`
///   (Local.xcconfig). Chosen under Advanced, or with the launch argument `-dataSource dev`
///   (Debug builds only).
enum DataSource {
    private static let key = "dataBaseURL"

    private static func info(_ key: String) -> String? {
        (Bundle.main.object(forInfoDictionaryKey: key) as? String).flatMap { $0.isEmpty ? nil : $0 }
    }

    /// Nil unless both the URL and a read key are configured (a private bucket can't be read without one).
    static var cloudURL: URL? {
        guard let s = info("ProdDataBaseURL"), let u = URL(string: s), cloudSigner != nil else { return nil }
        return u
    }

    private static var cloudSigner: S3Signer? {
        guard let id = info("DataReadKeyID"), let key = info("DataReadKey"),
              let host = info("ProdDataBaseURL").flatMap({ URL(string: $0)?.host() }),
              let region = S3Signer.region(fromHost: host) else { return nil }
        return S3Signer(accessKeyID: id, secretKey: key, region: region)
    }

    /// The signer for requests to `url`: only the cloud bucket's host gets the key.
    static func signer(for url: URL) -> S3Signer? {
        guard let cloudHost = info("ProdDataBaseURL").flatMap({ URL(string: $0)?.host() }),
              url.host() == cloudHost else { return nil }
        return cloudSigner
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
        if DevHooks.string("dataSource") == "dev" { return devURL }
        return cloudURL ?? devURL
    }

    /// Debug builds: a saved override (Advanced → Data source) or `-dataSource dev`.
    /// Release builds: always the default (cloud); the Data source section isn't shown.
    static var baseURL: URL {
        get {
            if DevHooks.string("dataSource") == "dev" { return devURL }  // dev hook wins
            if DevHooks.enabled, let s = UserDefaults.standard.string(forKey: key), let u = URL(string: s) { return u }
            return defaultURL
        }
        set { UserDefaults.standard.set(newValue.absoluteString, forKey: key) }
    }

    static func reset() { UserDefaults.standard.removeObject(forKey: key) }
}
