import ModelData
import SwiftUI

struct AdvancedSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var urlText = DataSource.baseURL.absoluteString

    private func use(_ url: URL) {
        urlText = url.absoluteString
        Task { await app.setBaseURL(url) }
    }

    var body: some View {
        @Bindable var app = app
        NavigationStack {
            Form {
                Section("Model") {
                    Picker("Model", selection: $app.model) {
                        ForEach(app.availableModels, id: \.self) { Text(ModelName.display($0)).tag($0) }
                    }
                    .pickerStyle(.segmented)
                    if app.availableFields.contains(FieldID.z500) {
                        Button("Show 500 mb height") { app.field = FieldID.z500; dismiss() }
                    }
                }
                Section("Change map") {
                    Picker("Compare against", selection: $app.compareTo) {
                        ForEach(CompareTo.allCases) { Text($0.rawValue).tag($0) }
                    }
                }
                Section {
                    Toggle("Show grid cells", isOn: $app.showGridCells)
                    Toggle("Run names in Z time", isOn: $app.showZTimes)
                } header: {
                    Text("Display")
                } footer: {
                    Text("Grid cells shows each model grid point as a flat square instead of blending between them.")
                }
                Section {
                    NavigationLink("About & data credits") { AboutView() }
                }
                #if DEBUG
                Section {
                    TextField("Base URL", text: $urlText)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    Button("Use this URL") {
                        if let u = URL(string: urlText) { Task { await app.setBaseURL(u) } }
                    }
                    if let cloud = DataSource.cloudURL {
                        Button("Use cloud data") { use(cloud) }
                    }
                    Button("Use Mac dev server") { use(DataSource.devURL) }
                } header: {
                    Text("Data source")
                } footer: {
                    Text("Mac dev server: run `python3 -m http.server 8000 --bind 0.0.0.0 -d pipeline/out` on the Mac.")
                }
                #endif
            }
            .navigationTitle("Advanced")
            .toolbar { Button("Done") { dismiss() } }
        }
    }
}
