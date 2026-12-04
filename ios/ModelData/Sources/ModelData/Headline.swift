import Foundation

/// The location sentence, e.g.
/// "Precip through Sat 6pm: 1.4″ → 1.5″ → 2.2″ → 3.5″ over the last 4 GFS runs."
public enum Headline {
    /// `values` are in spec units, one per run, **oldest → newest**; nil = no data at the point.
    public static func sentence(field: String, kind: FieldKind, model: String, valid: Date,
                                values: [Float?], timeZone: TimeZone = .current) -> String {
        let d = FieldDisplay.of(field)
        let when = shortTime(valid, timeZone: timeZone)
        let lead = kind == .accum ? "\(d.name) through \(when)" : "\(d.name) \(when)"
        let name = ModelName.display(model)
        guard values.contains(where: { $0 != nil }) else {
            return "\(lead): no \(name) data at this location."
        }
        let seq = values.map { $0.map { d.format(d.convert($0)) } ?? "–" }.joined(separator: " → ")
        let tail = values.count == 1 ? "(\(name))" : "over the last \(values.count) \(name) runs"
        return "\(lead): \(seq) \(tail)."
    }

    /// "Sat 6pm", "Sun 12am".
    public static func shortTime(_ date: Date, timeZone: TimeZone = .current) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = timeZone
        f.dateFormat = "EEE h"
        let ampm = DateFormatter()
        ampm.locale = f.locale
        ampm.timeZone = timeZone
        ampm.dateFormat = "a"
        return f.string(from: date) + ampm.string(from: date).lowercased()
    }
}
