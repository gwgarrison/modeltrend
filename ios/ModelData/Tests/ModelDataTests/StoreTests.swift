import Foundation
import Testing
@testable import ModelData

@Suite struct StoreTests {
    @Test func pruneKeepsOnlyManifestRuns() async throws {
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let base = URL(string: "https://f004.backblazeb2.com/file/modeltrend-data/")!
        let store = GridStore(baseURL: base, cacheDir: tmp)
        // cache layout: <host>/<url path>/v3/<model>/<run>/...
        let root = tmp.appendingPathComponent("f004.backblazeb2.com/file_modeltrend-data/v3")
        for run in ["2026120100", "2026120400"] {
            let d = root.appendingPathComponent("gfs/\(run)/t2m")
            try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
            try Data([1]).write(to: d.appendingPathComponent("f000.bin"))
        }
        let m = try Manifest.decode(Data("""
        {"format_version":3,"grids":{},"fields":{},
         "models":{"gfs":{"runs":[{"run":"2026120400","complete":true,"steps":[0]}]}}}
        """.utf8))
        #expect(await store.pruneCache(keeping: m) == 1)
        #expect(!FileManager.default.fileExists(atPath: root.appendingPathComponent("gfs/2026120100").path))
        #expect(FileManager.default.fileExists(atPath: root.appendingPathComponent("gfs/2026120400/t2m/f000.bin").path))
    }

    @Test func capErrorReadsAsALimitNotACode() {
        let cap = "<Error><Code>AccessDenied</Code><Message>Transaction cap exceeded</Message></Error>"
        #expect(GridStore.StoreError.http(403, "v3/manifest.json", body: cap).localizedDescription.contains("Data limit"))
        #expect(GridStore.StoreError.http(403, "v3/manifest.json", body: "SignatureDoesNotMatch")
            .localizedDescription.contains("refused access"))
    }

    @Test func nearestValidTimeSurvivesANewRun() throws {
        let t = (0..<5).map { Date(timeIntervalSince1970: Double($0) * 3600) }
        #expect(Trend.nearestIndex(to: t[3], in: t) == 3)
        // a newer run drops the first times: same date, new index
        #expect(Trend.nearestIndex(to: t[3], in: Array(t.dropFirst(2))) == 1)
        // the date is gone: nearest one
        #expect(Trend.nearestIndex(to: t[3].addingTimeInterval(1000), in: [t[0], t[4]]) == 1)
        #expect(Trend.nearestIndex(to: t[0], in: []) == nil)
    }
}
