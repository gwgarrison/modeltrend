import Foundation

/// How a field is shown: display units, color scales, words. Spec units -> °F, inches, mph.
public struct FieldDisplay: Sendable {
    public let id: String
    public let name: String          // "Precip", "Snow (10:1)", ...
    public let unitLabel: String     // "″", "°", " mph", ...
    /// Spec units -> display units. Always affine, so the GPU can apply it (and in Change
    /// mode the offset cancels: a·v₁+b − (a·v₂+b) = a·(v₁−v₂)).
    public let affine: Affine
    public let forecastScale: ColorScale
    public let changeLimit: Float    // ± display units for the Change map
    /// True when a positive change should be blue (wetter/snowier); false when red (warmer, windier...).
    public let positiveIsBlue: Bool

    public func convert(_ v: Float) -> Float { affine.apply(v) }

    /// Values labelled under the Forecast legend (display units).
    public var legendTicks: [Float] {
        switch id {
        case FieldID.apcp: return [0.1, 0.5, 1, 2, 4, 10]
        case FieldID.snow10: return [1, 3, 6, 12, 24]
        case FieldID.t2m: return [0, 32, 50, 70, 90]
        case FieldID.refc: return [10, 20, 30, 40, 50, 60, 70]
        case FieldID.gust: return [15, 25, 35, 45, 60, 80]
        case FieldID.z500: return [510, 540, 570, 595]
        default: return []
        }
    }

    /// Overlay opacity in Forecast mode: fields that cover everything are lighter so roads
    /// and labels show through; sparse fields (precip, radar...) are stronger.
    public var overlayAlpha: Float {
        id == FieldID.t2m || id == FieldID.z500 ? 0.65 : 0.85
    }

    public static let changeOverlayAlpha: Float = 0.85

    /// Units as words, for the legend (the field name is already on the selected chip).
    public var unitName: String {
        switch id {
        case FieldID.apcp: return "inches"
        case FieldID.snow10: return "inches · 10:1 ratio"
        case FieldID.t2m: return "°F"
        case FieldID.refc: return "dBZ"
        case FieldID.gust: return "mph"
        case FieldID.z500: return "dam"
        default: return unitLabel.trimmingCharacters(in: .whitespaces)
        }
    }

    public var changeScale: ColorScale { .diverging(limit: changeLimit, positiveIsBlue: positiveIsBlue) }

    public static func of(_ field: String) -> FieldDisplay {
        switch field {
        case FieldID.apcp:
            return FieldDisplay(id: field, name: "Precip", unitLabel: "″", affine: .init(scale: 1 / 25.4),
                                forecastScale: .precip, changeLimit: 1.0, positiveIsBlue: true)
        case FieldID.snow10:
            return FieldDisplay(id: field, name: "Snow (10:1)", unitLabel: "″", affine: .init(scale: 1 / 2.54),
                                forecastScale: .snow, changeLimit: 6.0, positiveIsBlue: true)
        case FieldID.t2m:
            return FieldDisplay(id: field, name: "Temperature", unitLabel: "°", affine: .init(scale: 1.8, offset: 32),
                                forecastScale: .temperature, changeLimit: 10, positiveIsBlue: false)
        case FieldID.refc:
            return FieldDisplay(id: field, name: "Radar", unitLabel: " dBZ", affine: .identity,
                                forecastScale: .reflectivity, changeLimit: 30, positiveIsBlue: false)
        case FieldID.gust:
            return FieldDisplay(id: field, name: "Wind gust", unitLabel: " mph", affine: .init(scale: 2.236_936),
                                forecastScale: .gust, changeLimit: 20, positiveIsBlue: false)
        case FieldID.z500:
            return FieldDisplay(id: field, name: "500 mb height", unitLabel: " dam", affine: .identity,
                                forecastScale: .heights, changeLimit: 12, positiveIsBlue: false)
        default:
            return FieldDisplay(id: field, name: field, unitLabel: "", affine: .identity,
                                forecastScale: .heights, changeLimit: 10, positiveIsBlue: false)
        }
    }

    /// Format a display-unit value for text, e.g. 0.84″, 1.4″, 41°, 25 mph.
    public func format(_ v: Float) -> String {
        switch id {
        case FieldID.apcp:
            return abs(v) < 1 ? String(format: "%.2f″", v) : String(format: "%.1f″", v)
        case FieldID.snow10:
            return abs(v) < 1 ? String(format: "%.1f″", v) : String(format: "%.0f″", v)
        default:
            return String(format: "%.0f", v) + unitLabel
        }
    }
}

/// display = scale · v + offset
public struct Affine: Sendable, Equatable {
    public let scale: Float
    public let offset: Float
    public init(scale: Float, offset: Float = 0) { self.scale = scale; self.offset = offset }
    public static let identity = Affine(scale: 1)
    public func apply(_ v: Float) -> Float { v * scale + offset }
}

public enum ModelName {
    public static func display(_ model: String) -> String {
        ["gfs": "GFS", "ecmwf": "ECMWF", "hrrr": "HRRR"][model] ?? model.uppercased()
    }
}

/// Value -> RGBA (premultiplied, 0...255). Values are in display units.
public struct ColorScale: Sendable {
    public struct Stop: Sendable {
        public let value: Float
        public let rgba: (UInt8, UInt8, UInt8, UInt8)
        public init(_ value: Float, _ hex: UInt32, alpha: UInt8 = 255) {
            self.value = value
            rgba = (UInt8(hex >> 16 & 0xff), UInt8(hex >> 8 & 0xff), UInt8(hex & 0xff), alpha)
        }
    }

    public let stops: [Stop]
    /// Stepped (bins, like NWS precip) or continuous interpolation between stops.
    public let stepped: Bool
    /// Values below the first stop are transparent (e.g. no precip).
    public let transparentBelow: Bool

    public func color(_ v: Float) -> (UInt8, UInt8, UInt8, UInt8) {
        guard !v.isNaN, let first = stops.first, let last = stops.last else { return (0, 0, 0, 0) }
        if v < first.value { return transparentBelow ? (0, 0, 0, 0) : premultiply(first.rgba) }
        if v >= last.value { return premultiply(last.rgba) }
        // largest k with stops[k].value <= v
        var lo = 0, hi = stops.count - 1
        while hi - lo > 1 {
            let mid = (lo + hi) / 2
            if stops[mid].value <= v { lo = mid } else { hi = mid }
        }
        if stepped { return premultiply(stops[lo].rgba) }
        let a = stops[lo], b = stops[hi]
        let t = (v - a.value) / (b.value - a.value)
        func mix(_ x: UInt8, _ y: UInt8) -> UInt8 { UInt8((Float(x) + (Float(y) - Float(x)) * t).rounded()) }
        return premultiply((mix(a.rgba.0, b.rgba.0), mix(a.rgba.1, b.rgba.1),
                            mix(a.rgba.2, b.rgba.2), mix(a.rgba.3, b.rgba.3)))
    }

    /// Stop values and straight (non-premultiplied) RGBA packed r | g<<8 | b<<16 | a<<24,
    /// for the GPU renderer (same data `color` uses).
    public var packedStops: (values: [Float], colors: [UInt32]) {
        (stops.map(\.value), stops.map {
            UInt32($0.rgba.0) | UInt32($0.rgba.1) << 8 | UInt32($0.rgba.2) << 16 | UInt32($0.rgba.3) << 24
        })
    }

    private func premultiply(_ c: (UInt8, UInt8, UInt8, UInt8)) -> (UInt8, UInt8, UInt8, UInt8) {
        guard c.3 < 255 else { return c }
        let a = UInt16(c.3)
        return (UInt8(UInt16(c.0) * a / 255), UInt8(UInt16(c.1) * a / 255), UInt8(UInt16(c.2) * a / 255), c.3)
    }

    // NWS-style precip, inches
    public static let precip = ColorScale(stops: [
        .init(0.01, 0x04e9e7), .init(0.1, 0x019ff4), .init(0.25, 0x0300f4), .init(0.5, 0x02fd02),
        .init(0.75, 0x01c501), .init(1, 0x008e00), .init(1.5, 0xfdf802), .init(2, 0xe5bc00),
        .init(2.5, 0xfd9500), .init(3, 0xfd0000), .init(4, 0xd40000), .init(5, 0xbc0000),
        .init(6, 0xf800fd), .init(8, 0x9854c6), .init(10, 0xfdfdfd),
    ], stepped: true, transparentBelow: true)

    // snow, inches
    public static let snow = ColorScale(stops: [
        .init(0.1, 0x9ecae1), .init(1, 0x6baed6), .init(2, 0x3787c0), .init(3, 0x08519c),
        .init(4, 0x6a51a3), .init(6, 0x9e9ac8), .init(8, 0xe7298a), .init(12, 0xce1256),
        .init(18, 0x91003f), .init(24, 0x7a0177),
    ], stepped: true, transparentBelow: true)

    // °F. Two stops at 32: blue below freezing, green from 32 up (a hard line, not a blend).
    public static let temperature = ColorScale(stops: [
        .init(-20, 0xf0e6ff), .init(0, 0x9e6bd9), .init(15, 0x3b4cc0), .init(32, 0x7fb6f0),
        .init(32, 0x9ad9a0), .init(50, 0xf3e98a), .init(70, 0xf39b4a), .init(90, 0xd7301f),
        .init(110, 0x67000d),
    ], stepped: false, transparentBelow: false)

    // dBZ, NWS radar
    public static let reflectivity = ColorScale(stops: [
        .init(5, 0x04e9e7), .init(10, 0x019ff4), .init(15, 0x0300f4), .init(20, 0x02fd02),
        .init(25, 0x01c501), .init(30, 0x008e00), .init(35, 0xfdf802), .init(40, 0xe5bc00),
        .init(45, 0xfd9500), .init(50, 0xfd0000), .init(55, 0xd40000), .init(60, 0xbc0000),
        .init(65, 0xf800fd), .init(70, 0x9854c6),
    ], stepped: true, transparentBelow: true)

    // mph
    public static let gust = ColorScale(stops: [
        .init(15, 0xffffb2, alpha: 140), .init(25, 0xfecc5c), .init(35, 0xfd8d3c), .init(45, 0xf03b20),
        .init(60, 0xbd0026), .init(80, 0x6a0026),
    ], stepped: false, transparentBelow: true)

    // dam
    public static let heights = ColorScale(stops: [
        .init(510, 0x3b0f70), .init(530, 0x2c7fb8), .init(550, 0x41b6c4), .init(565, 0xa1dab4),
        .init(580, 0xfdae61), .init(595, 0xd7191c),
    ], stepped: false, transparentBelow: false)

    /// Symmetric diverging scale for Change maps; near-zero is transparent.
    public static func diverging(limit: Float, positiveIsBlue: Bool) -> ColorScale {
        let blue: [UInt32] = [0xd1e5f0, 0x92c5de, 0x4393c3, 0x2166ac, 0x053061]
        let red: [UInt32] = [0xfddbc7, 0xf4a582, 0xd6604d, 0xb2182b, 0x67001f]
        let pos = positiveIsBlue ? blue : red, neg = positiveIsBlue ? red : blue
        let deadband = limit * 0.05
        var stops: [Stop] = []
        // The palest tints (k = 0) are half-transparent, so small changes stay subtle on both
        // light and dark maps instead of washing large areas white.
        let inner: UInt8 = 140
        for (k, c) in neg.enumerated().reversed() {  // most negative first
            stops.append(.init(-limit * Float(k + 1) / Float(neg.count), c, alpha: k == 0 ? inner : 255))
        }
        stops.append(.init(-deadband, 0xf7f7f7, alpha: 0))
        stops.append(.init(deadband, 0xf7f7f7, alpha: 0))
        for (k, c) in pos.enumerated() {
            stops.append(.init(limit * Float(k + 1) / Float(pos.count), c, alpha: k == 0 ? inner : 255))
        }
        return ColorScale(stops: stops, stepped: false, transparentBelow: false)
    }
}
