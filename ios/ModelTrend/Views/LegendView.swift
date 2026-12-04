import ModelData
import SwiftUI

/// Color bar + tick labels + caption. The bar sits on an opaque backing so pale low-end
/// colors read as colors, not as the frosted panel showing through.
struct LegendView: View {
    let layout: LegendLayout

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            bar
                .frame(height: 10)
                .background(Color(.systemBackground), in: Capsule())
                .clipShape(Capsule())
                .overlay(Capsule().strokeBorder(Color.primary.opacity(0.2), lineWidth: 0.5))
            ticks.frame(height: 14)
            Text(layout.caption)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Legend: \(layout.caption), " + layout.ticks.map(\.label).joined(separator: ", "))
    }

    @ViewBuilder private var bar: some View {
        if !layout.segments.isEmpty {
            GeometryReader { g in
                ForEach(Array(layout.segments.enumerated()), id: \.offset) { _, s in
                    Rectangle()
                        .fill(Self.color(s.rgba))
                        .frame(width: g.size.width * (s.end - s.start))
                        .offset(x: g.size.width * s.start)
                }
            }
        } else {
            LinearGradient(stops: layout.gradient.map { .init(color: Self.color($0.rgba), location: $0.position) },
                           startPoint: .leading, endPoint: .trailing)
        }
    }

    private var ticks: some View {
        GeometryReader { g in
            ForEach(Array(layout.ticks.enumerated()), id: \.offset) { _, t in
                let half: CGFloat = 16  // keep end labels inside the bar's width
                Text(t.label)
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .fixedSize()
                    .frame(width: half * 2)
                    .position(x: min(max(g.size.width * t.position, half), g.size.width - half), y: g.size.height / 2)
            }
        }
    }

    /// Fully transparent stops (Change mode's "no change" band) show as neutral grey,
    /// not as the backing (which would read as white or black).
    static func color(_ c: LegendLayout.RGBA) -> Color {
        if c.3 == 0 { return Color.gray.opacity(0.35) }
        return Color(.sRGB, red: Double(c.0) / 255, green: Double(c.1) / 255, blue: Double(c.2) / 255,
              opacity: Double(c.3) / 255)
    }
}
