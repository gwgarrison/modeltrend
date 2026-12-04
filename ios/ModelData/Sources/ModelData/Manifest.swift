import Foundation

/// `manifest.json`, spec v3 §6.
public struct Manifest: Codable, Sendable, Equatable {
    public static let supportedFormatVersion = 3

    public let formatVersion: Int
    public let generatedAt: String?
    public let grids: [String: GridDef]
    public let fields: [String: FieldInfo]
    public let models: [String: ModelRuns]

    enum CodingKeys: String, CodingKey {
        case formatVersion = "format_version", generatedAt = "generated_at", grids, fields, models
    }

    public enum DecodeError: Error, Equatable {
        case unsupportedFormatVersion(Int)
    }

    public static func decode(_ data: Data) throws -> Manifest {
        let m = try JSONDecoder().decode(Manifest.self, from: data)
        guard m.formatVersion == supportedFormatVersion else {
            throw DecodeError.unsupportedFormatVersion(m.formatVersion)
        }
        return m
    }

    /// Runs for a model, newest first (as stored).
    public func runs(_ model: String) -> [RunInfo] { models[model]?.runs ?? [] }

    /// Field ids a model provides, in a stable display order.
    public func fieldIDs(for model: String) -> [String] {
        FieldID.displayOrder.filter { fields[$0]?.models.contains(model) == true }
    }
}

/// Spec §3: regular lat-lon grid of cell centers; row 0 is the northernmost latitude.
public struct GridDef: Codable, Sendable, Hashable {
    public let lonMin: Double
    public let latMax: Double
    public let dlon: Double
    public let dlat: Double
    public let nx: Int
    public let ny: Int

    enum CodingKeys: String, CodingKey {
        case lonMin = "lon_min", latMax = "lat_max", dlon, dlat, nx, ny
    }

    public init(lonMin: Double, latMax: Double, dlon: Double, dlat: Double, nx: Int, ny: Int) {
        self.lonMin = lonMin; self.latMax = latMax; self.dlon = dlon; self.dlat = dlat; self.nx = nx; self.ny = ny
    }

    public func lon(_ i: Int) -> Double { lonMin + Double(i) * dlon }
    public func lat(_ j: Int) -> Double { latMax - Double(j) * dlat }
    public var lonMax: Double { lon(nx - 1) }
    public var latMin: Double { lat(ny - 1) }

    /// Outer edges of the grid cells (centers ± half a cell), for placing an image on a map.
    public var edgeWest: Double { lonMin - dlon / 2 }
    public var edgeEast: Double { lonMax + dlon / 2 }
    public var edgeNorth: Double { latMax + dlat / 2 }
    public var edgeSouth: Double { latMin - dlat / 2 }
}

public enum FieldKind: String, Codable, Sendable {
    /// `accum`: total from the run's init to this step (spec v3 §5); 0 at `steps[0]`, no file.
    case accum, instant
}

public struct FieldInfo: Codable, Sendable, Equatable {
    public let units: String
    public let kind: FieldKind
    public let models: [String]
}

public struct ModelRuns: Codable, Sendable, Equatable {
    public let runs: [RunInfo]
}

public struct RunInfo: Codable, Sendable, Hashable {
    public let run: String
    public let complete: Bool
    public let steps: [Int]

    public init(run: String, complete: Bool, steps: [Int]) {
        self.run = run; self.complete = complete; self.steps = steps
    }

    /// Init time parsed from `YYYYMMDDHH` (UTC).
    public var initTime: Date { RunInfo.parse(run) ?? .distantPast }

    public static func parse(_ run: String) -> Date? {
        guard run.count == 10, let v = Int(run) else { return nil }
        var c = DateComponents()
        c.year = v / 1_000_000; c.month = (v / 10_000) % 100; c.day = (v / 100) % 100; c.hour = v % 100
        return Calendar.utc.date(from: c)
    }

    /// Forecast hour at which this run is valid at `valid`, if that's one of its steps.
    public func step(at valid: Date) -> Int? {
        let h = valid.timeIntervalSince(initTime) / 3600
        guard h == h.rounded(), steps.contains(Int(h)) else { return nil }
        return Int(h)
    }

    public func validTime(_ step: Int) -> Date { initTime.addingTimeInterval(Double(step) * 3600) }
}

/// Spec §1 paths.
public enum GridPath {
    public static let prefix = "v3"
    public static let manifest = "\(prefix)/manifest.json"

    public static func grid(model: String, run: String, field: String, step: Int) -> String {
        "\(prefix)/\(model)/\(run)/\(field)/f\(String(format: "%03d", step)).bin"
    }
}

public enum FieldID {
    public static let apcp = "apcp", snow10 = "snow10", t2m = "t2m", refc = "refc", z500 = "z500", gust = "gust"
    public static let displayOrder = [apcp, snow10, t2m, refc, gust, z500]
}

extension Calendar {
    public static let utc: Calendar = {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC")!
        return c
    }()
}
