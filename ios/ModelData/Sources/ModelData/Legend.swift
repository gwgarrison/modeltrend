import Foundation

/// What the legend bar shows, as positions 0…1 along the bar. Pure, so it's unit-tested;
/// the SwiftUI view only draws it.
public struct LegendLayout: Sendable {
    public typealias RGBA = (UInt8, UInt8, UInt8, UInt8)  // straight (not premultiplied)

    /// Stepped scales: one equal-width bin per stop, so narrow value ranges (0.01–0.1″)
    /// stay visible.
    public struct Segment: Sendable {
        public let start: Double
        public let end: Double
        public let rgba: RGBA
    }

    /// Continuous scales: gradient stops placed by value. Two stops at the same position
    /// make a hard edge (the temperature freezing line).
    public struct GradientStop: Sendable {
        public let position: Double
        public let rgba: RGBA
    }

    public struct Tick: Sendable, Equatable {
        public let position: Double
        public let label: String
    }

    public let segments: [Segment]       // non-empty for stepped scales
    public let gradient: [GradientStop]   // non-empty for continuous scales
    public let ticks: [Tick]
    public let caption: String

    public static func make(display: FieldDisplay, change: Bool) -> LegendLayout {
        let scale = change ? display.changeScale : display.forecastScale
        let values: [Float]
        if change {
            let l = display.changeLimit
            values = [-l, -l / 2, 0, l / 2, l]
        } else {
            values = display.legendTicks
        }
        let ticks = values.map { Tick(position: position(of: $0, in: scale), label: label($0, signed: change)) }
        let caption = change
            ? (display.positiveIsBlue ? "blue = newer run wetter" : "red = newer run higher")
            : display.unitName
        if scale.stepped {
            let n = Double(scale.stops.count)
            let segs = scale.stops.enumerated().map { k, s in
                Segment(start: Double(k) / n, end: Double(k + 1) / n, rgba: s.rgba)
            }
            return LegendLayout(segments: segs, gradient: [], ticks: ticks, caption: caption)
        }
        let grad = scale.stops.map { GradientStop(position: position(of: $0.value, in: scale), rgba: $0.rgba) }
        return LegendLayout(segments: [], gradient: grad, ticks: ticks, caption: caption)
    }

    /// Where value `v` sits on the bar.
    /// - stepped: bin k spans [k/n, (k+1)/n] for stop values [s_k, s_k+1); linear inside a bin.
    /// - continuous: linear in value between the first and last stop.
    public static func position(of v: Float, in scale: ColorScale) -> Double {
        let s = scale.stops.map(\.value)
        guard let first = s.first, let last = s.last, last > first else { return 0 }
        if !scale.stepped {
            return min(max(Double((v - first) / (last - first)), 0), 1)
        }
        let n = Double(s.count)
        if v <= first { return 0 }
        if v >= last { return (n - 1) / n }  // left edge of the open-ended top bin
        let k = s.lastIndex { $0 <= v }!
        let frac = Double((v - s[k]) / (s[k + 1] - s[k]))
        return (Double(k) + frac) / n
    }

    /// Compact tick label: 0.1, 2, 32, −0.5, +1 (units are in the caption).
    public static func label(_ v: Float, signed: Bool) -> String {
        if v == 0 { return "0" }
        let body = String(format: "%g", abs(v))
        if v < 0 { return "−" + body }
        return signed ? "+" + body : body
    }
}
