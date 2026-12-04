import Compression
import Foundation

/// One decoded grid (spec §2): `values[row * nx + col]`, row 0 = north. NaN = missing.
public struct Grid: Sendable {
    public let def: GridDef
    public var values: [Float]

    public init(def: GridDef, values: [Float]) {
        precondition(values.count == def.nx * def.ny, "values count \(values.count) != nx*ny")
        self.def = def
        self.values = values
    }

    public static func filled(_ def: GridDef, _ v: Float) -> Grid {
        Grid(def: def, values: [Float](repeating: v, count: def.nx * def.ny))
    }

    public subscript(row: Int, col: Int) -> Float { values[row * def.nx + col] }

    /// Bilinear value at a lat/lon. Returns nil outside the grid or if any surrounding point
    /// that carries weight is missing (so a domain edge never invents data).
    public func value(lat: Double, lon: Double) -> Float? {
        let fx = (lon - def.lonMin) / def.dlon
        let fy = (def.latMax - lat) / def.dlat
        guard fx >= 0, fy >= 0, fx <= Double(def.nx - 1), fy <= Double(def.ny - 1) else { return nil }
        let i0 = min(Int(fx), def.nx - 2), j0 = min(Int(fy), def.ny - 2)
        let wx = fx - Double(i0), wy = fy - Double(j0)
        let corners: [(Int, Int, Double)] = [(j0, i0, (1 - wx) * (1 - wy)), (j0, i0 + 1, wx * (1 - wy)),
                                             (j0 + 1, i0, (1 - wx) * wy), (j0 + 1, i0 + 1, wx * wy)]
        var acc = 0.0
        for (j, i, w) in corners where w > 0 {
            let v = self[j, i]
            if v.isNaN { return nil }
            acc += w * Double(v)
        }
        return Float(acc)
    }

    /// Negative values -> 0; NaN stays NaN. Window totals are clamped this way (spec §2, §5).
    public func clampedNonNegative() -> Grid {
        map { $0.isNaN || $0 >= 0 ? $0 : 0 }
    }

    public static func - (a: Grid, b: Grid) -> Grid {
        precondition(a.def == b.def, "grid definitions differ")
        var out = a
        for k in out.values.indices { out.values[k] = a.values[k] - b.values[k] }
        return out
    }

    public func map(_ f: (Float) -> Float) -> Grid {
        Grid(def: def, values: values.map(f))
    }
}

public enum GridDecodeError: Error, Equatable {
    case decompressionFailed
    case wrongSize(got: Int, expected: Int)
}

public enum GridDecoder {
    /// Raw DEFLATE (RFC 1951, no header) -> little-endian Float16 -> Float. Spec §2.
    /// Throws unless the payload decompresses to exactly `nx * ny * 2` bytes.
    public static func decode(_ data: Data, def: GridDef) throws -> Grid {
        let expected = def.nx * def.ny * 2
        // One spare byte so an oversized payload is detected instead of silently truncated.
        var raw = [UInt8](repeating: 0, count: expected + 1)
        let written = data.withUnsafeBytes { (src: UnsafeRawBufferPointer) -> Int in
            guard let base = src.bindMemory(to: UInt8.self).baseAddress else { return 0 }
            return compression_decode_buffer(&raw, raw.count, base, src.count, nil, COMPRESSION_ZLIB)
        }
        if written == 0 && expected > 0 { throw GridDecodeError.decompressionFailed }
        guard written == expected else {
            throw GridDecodeError.wrongSize(got: written == raw.count ? -1 : written, expected: expected)
        }
        var values = [Float](repeating: .nan, count: def.nx * def.ny)
        raw.withUnsafeBytes { buf in
            for k in values.indices {
                let bits = UInt16(littleEndian: buf.loadUnaligned(fromByteOffset: 2 * k, as: UInt16.self))
                values[k] = Float(Float16(bitPattern: bits))
            }
        }
        return Grid(def: def, values: values)
    }
}
