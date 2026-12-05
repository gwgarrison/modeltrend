import ModelData
import SwiftUI

struct ContentView: View {
    @Environment(AppModel.self) private var app
    @State private var showAdvanced = false
    @State private var showAbout = DevHooks.bool("showAbout")  // screenshot hook

    var body: some View {
        ZStack {
            MapView(layer: app.layer, point: app.point) { app.setPoint($0) }
                .ignoresSafeArea()
            VStack(spacing: 0) {
                HeadlineCard(showAdvanced: $showAdvanced)
                if let notice = app.notice {
                    Text(notice)
                        .font(.footnote.weight(.semibold))
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(.thinMaterial, in: Capsule())
                        .padding(.top, 6)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
                Spacer()
                if let status = app.status {
                    Text(status)
                        .font(.callout)
                        .multilineTextAlignment(.center)
                        .padding()
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                        .padding()
                    Button("Retry") { Task { await app.refreshManifest() } }
                        .buttonStyle(.borderedProminent)
                    Spacer()
                }
                ControlsPanel()
            }
        }
        .animation(.easeInOut, value: app.notice)
        .sheet(isPresented: $showAdvanced) { AdvancedSheet() }
        .sheet(isPresented: $showAbout) { NavigationStack { AboutView() } }
    }
}

struct HeadlineCard: View {
    @Environment(AppModel.self) private var app
    @Binding var showAdvanced: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                Text(app.headline.isEmpty ? " " : app.headline)
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                Text(subtitle)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            if app.isLoading { ProgressView() }
            Button { showAdvanced = true } label: {
                Image(systemName: "slider.horizontal.3").font(.title3)
            }
            .accessibilityLabel("Advanced")
        }
        .padding(12)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
        .padding(.horizontal)
        .padding(.top, 4)
    }

    private var subtitle: String {
        let place = app.pointName ?? String(format: "%.2f, %.2f", app.point.latitude, app.point.longitude)
        let model = app.model == "ecmwf" ? "ECMWF data © ECMWF, CC BY 4.0" : ModelName.display(app.model)
        return "\(place) · \(model) · long-press the map to move the point"
    }
}
