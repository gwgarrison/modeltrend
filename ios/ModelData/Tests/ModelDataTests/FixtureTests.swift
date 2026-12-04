import Foundation
import Testing
@testable import ModelData

/// spec/fixtures/ — the same files and expected values the Python tests check (spec §8).
enum Fixtures {
    static let dir = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("spec/fixtures")

    struct Expected: Decodable {
        struct File: Decodable {
            struct Spot: Decodable { let row: Int; let col: Int; let value: Double? }
            let decompressed_bytes: Int
            let values: [[Double?]]
            let spot_checks: [Spot]
        }
        struct Window: Decodable {
            let from: Int
            let to: Int
            let values: [[Double?]]
            let spot_checks: [File.Spot]
        }
        let grid: GridDef
        let files: [String: File]
        let windows: [String: Window]
    }

    static func expected() throws -> Expected {
        try JSONDecoder().decode(Expected.self, from: Data(contentsOf: dir.appendingPathComponent("expected.json")))
    }

    static func manifest() throws -> Manifest {
        try Manifest.decode(Data(contentsOf: dir.appendingPathComponent(GridPath.manifest)))
    }

    static func grid(_ rel: String, _ def: GridDef) throws -> Grid {
        try GridDecoder.decode(Data(contentsOf: dir.appendingPathComponent(rel)), def: def)
    }
}

@Suite struct FixtureTests {
    @Test func manifestDecodes() throws {
        let m = try Fixtures.manifest()
        #expect(m.formatVersion == 3)
        #expect(m.grids["gfs"] == GridDef(lonMin: -100, latMax: 40, dlon: 1, dlat: 1, nx: 10, ny: 8))
        let run = try #require(m.runs("gfs").first)
        #expect(run.run == "2026120100" && run.complete && run.steps == [0, 1, 3])
        #expect(m.fields["apcp"] == FieldInfo(units: "mm", kind: .accum, models: ["gfs"]))
        #expect(m.fields["t2m"]?.units == "°C")
        #expect(m.fieldIDs(for: "gfs") == ["apcp", "t2m"])
    }

    @Test func rejectsOtherFormatVersions() throws {
        let data = Data(#"{"format_version":1,"grids":{},"fields":{},"models":{}}"#.utf8)
        #expect(throws: Manifest.DecodeError.unsupportedFormatVersion(1)) { try Manifest.decode(data) }
    }

    @Test func everyFixtureValueMatchesPython() throws {
        let exp = try Fixtures.expected()
        #expect(exp.files.count == 5)
        for (rel, file) in exp.files {
            #expect(file.decompressed_bytes == exp.grid.nx * exp.grid.ny * 2)
            let g = try Fixtures.grid(rel, exp.grid)
            for (r, row) in file.values.enumerated() {
                for (c, e) in row.enumerated() {
                    let v = g[r, c]
                    if let e { #expect(Double(v) == e, "\(rel) [\(r),\(c)]") } else { #expect(v.isNaN) }
                }
            }
            for s in file.spot_checks {
                let v = g[s.row, s.col]
                if let e = s.value { #expect(Double(v) == e) } else { #expect(v.isNaN) }
            }
        }
    }

    @Test func knownValuesByHand() throws {
        let def = try Fixtures.expected().grid
        let t = try Fixtures.grid("v3/gfs/2026120100/t2m/f000.bin", def)
        #expect(t[0, 0] == -19.875)  // -20 + 0.123 rounded to Float16
        #expect(t[2, 3].isNaN)
        let p = try Fixtures.grid("v3/gfs/2026120100/apcp/f001.bin", def)
        #expect(p[0, 9] == 1000.5)   // Float16 spacing 0.5 near 1000
    }

    @Test func presenceRuleNoAccumFileAtFirstStep() {
        let path = Fixtures.dir.appendingPathComponent(GridPath.grid(model: "gfs", run: "2026120100", field: "apcp", step: 0))
        #expect(!FileManager.default.fileExists(atPath: path.path))
    }

    @Test func wrongSizeIsRejected() throws {
        let data = try Data(contentsOf: Fixtures.dir.appendingPathComponent("v3/gfs/2026120100/t2m/f000.bin"))
        let small = GridDef(lonMin: 0, latMax: 0, dlon: 1, dlat: 1, nx: 9, ny: 8)
        let big = GridDef(lonMin: 0, latMax: 0, dlon: 1, dlat: 1, nx: 11, ny: 8)
        #expect(throws: GridDecodeError.self) { try GridDecoder.decode(data, def: small) }
        #expect(throws: GridDecodeError.self) { try GridDecoder.decode(data, def: big) }
    }

    @Test func zlibHeaderedDataIsRejected() {
        // 0x78 0x9c = zlib header; raw-DEFLATE decoding must not accept it as valid grid data.
        let headered = Data([0x78, 0x9c, 0x63, 0x60, 0x00, 0x00, 0x00, 0x02, 0x00, 0x01])
        let def = GridDef(lonMin: 0, latMax: 0, dlon: 1, dlat: 1, nx: 1, ny: 1)
        #expect(throws: GridDecodeError.self) { try GridDecoder.decode(headered, def: def) }
    }

    /// Spec §5 window totals through the real store, against Python's `expected.json` windows.
    @Test func storeWindowTotalsMatchPython() async throws {
        let m = try Fixtures.manifest()
        let exp = try Fixtures.expected()
        let run = try #require(m.runs("gfs").first)
        let def = try #require(m.grids["gfs"])
        let store = GridStore(baseURL: Fixtures.dir, cacheDir: nil)
        #expect(exp.windows.count == 2)
        for (key, w) in exp.windows {
            let g = try #require(try await store.mapGrid(
                model: "gfs", run: run, field: "apcp", kind: .accum,
                valid: run.validTime(w.to), windowStart: run.validTime(w.from), def: def))
            for (r, row) in w.values.enumerated() {
                for (c, e) in row.enumerated() {
                    if let e { #expect(Double(g[r, c]) == e, "\(key) [\(r),\(c)]") } else { #expect(g[r, c].isNaN) }
                }
            }
            for s in w.spot_checks {
                if let e = s.value { #expect(Double(g[s.row, s.col]) == e) } else { #expect(g[s.row, s.col].isNaN) }
            }
        }
    }
}
