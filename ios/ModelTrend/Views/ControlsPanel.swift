import ModelData
import SwiftUI

struct ControlsPanel: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var app = app
        VStack(alignment: .leading, spacing: 10) {
            // Field chips
            ScrollView(.horizontal, showsIndicators: false) {
                HStack {
                    ForEach(app.basicFields + (app.field == FieldID.z500 ? [FieldID.z500] : []), id: \.self) { f in
                        Button(FieldDisplay.of(f).name) { app.field = f }
                            .buttonStyle(.bordered)
                            .tint(app.field == f ? .accentColor : .secondary)
                            .controlSize(.small)
                    }
                }
            }

            Legend(scale: app.scale, display: app.display, mode: app.mode)

            // Valid time
            if app.validTimes.count > 1 {
                VStack(alignment: .leading, spacing: 2) {
                    Text(app.windowLabel).font(.subheadline.weight(.semibold))
                    Slider(value: Binding(get: { Double(app.validIndex) },
                                          set: { app.validIndex = Int($0.rounded()) }),
                           in: 0...Double(app.validTimes.count - 1), step: 1)
                }
            }

            // Run slider + trend loop
            if app.frameCount > 0 {
                HStack {
                    Button { app.togglePlay() } label: {
                        Image(systemName: app.isPlaying ? "pause.fill" : "play.fill")
                    }
                    .disabled(app.frameCount < 2)
                    .accessibilityLabel(app.isPlaying ? "Pause trend loop" : "Play trend loop")
                    VStack(alignment: .leading, spacing: 2) {
                        Text(app.mode == .change ? app.changeLabel : app.runLabel(app.runIndex))
                            .font(.caption)
                        if app.frameCount > 1 {
                            // Slider runs oldest (left) -> newest (right); runIndex 0 is newest.
                            Slider(value: Binding(get: { Double(app.frameCount - 1 - app.runIndex) },
                                                  set: { app.stop(); app.runIndex = app.frameCount - 1 - Int($0.rounded()) }),
                                   in: 0...Double(app.frameCount - 1), step: 1)
                        }
                    }
                }
            }

            Picker("Mode", selection: $app.mode) {
                ForEach(MapMode.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
        }
        .padding(12)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
        .padding(.horizontal)
        .padding(.bottom, 4)
    }
}

struct Legend: View {
    let scale: ColorScale
    let display: FieldDisplay
    let mode: MapMode

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 0) {
                ForEach(Array(scale.stops.enumerated()), id: \.offset) { _, s in
                    let c = scale.color(s.value + 1e-4)
                    Rectangle()
                        .fill(Color(red: Double(c.0) / 255, green: Double(c.1) / 255, blue: Double(c.2) / 255,
                                    opacity: max(Double(c.3) / 255, 0.08)))
                }
            }
            .frame(height: 8)
            .clipShape(Capsule())
            HStack {
                Text(label(scale.stops.first?.value))
                Spacer()
                Text(mode == .change ? changeHint : display.unitName)
                Spacer()
                Text(label(scale.stops.last?.value))
            }
            .font(.caption2)
            .foregroundStyle(.secondary)
        }
    }

    private var changeHint: String {
        display.positiveIsBlue ? "blue = newer run wetter" : "red = newer run higher"
    }

    private func label(_ v: Float?) -> String {
        guard let v else { return "" }
        let s = display.format(v)
        return mode == .change && v > 0 ? "+" + s : s
    }
}
