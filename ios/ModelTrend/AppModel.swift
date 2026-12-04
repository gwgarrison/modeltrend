import CoreGraphics
import CoreLocation
import Foundation
import ModelData
import Observation

enum MapMode: String, CaseIterable, Identifiable {
    case forecast = "Forecast", change = "Change"
    var id: String { rawValue }
}

enum CompareTo: String, CaseIterable, Identifiable {
    case previous = "Previous run", oldest = "Oldest run"
    var id: String { rawValue }
}

/// All app state. Heavy work (fetch, decode, rasterize) happens off the main actor.
@MainActor @Observable
final class AppModel {
    // Data
    private(set) var manifest: Manifest?
    private(set) var status: String? = "Loading…"
    private var store = GridStore(baseURL: DataSource.baseURL)

    // Selections
    var model = "gfs" { didSet { if oldValue != model { selectionChanged(resetTime: true) } } }
    var field = FieldID.apcp { didSet { if oldValue != field { selectionChanged(resetTime: true) } } }
    var validIndex = 0 { didSet { if oldValue != validIndex { reload() } } }
    var runIndex = 0 { didSet { if oldValue != runIndex { showFrame() } } }  // 0 = newest
    var mode = MapMode.forecast { didSet { if oldValue != mode { reload() } } }
    var compareTo = CompareTo.previous { didSet { if oldValue != compareTo { reload() } } }
    var showZTimes = false
    var point = Location.fallback { didSet { updateHeadline() } }
    private(set) var pointName: String? = Location.fallbackName

    // Output
    private(set) var image: CGImage?
    private(set) var gridDef: GridDef?
    private(set) var headline = ""
    private(set) var isLoading = false
    private(set) var isPlaying = false

    private var grids: [Grid?] = []            // per comparable run, newest first
    private var frames: [Int: CGImage] = [:]   // runIndex -> image (current mode)
    private var loadTask: Task<Void, Never>?
    private var playTask: Task<Void, Never>?

    // MARK: derived

    var runs: [RunInfo] { manifest?.runs(model) ?? [] }
    var kind: FieldKind { manifest?.fields[field]?.kind ?? .instant }
    var display: FieldDisplay { FieldDisplay.of(field) }
    var availableModels: [String] { ["gfs", "ecmwf", "hrrr"].filter { !(manifest?.runs($0).isEmpty ?? true) } }
    var availableFields: [String] { manifest?.fieldIDs(for: model) ?? [] }
    var basicFields: [String] { availableFields.filter { $0 != FieldID.z500 } }
    var validTimes: [Date] { runs.first.map { Trend.validTimes(newest: $0, kind: kind) } ?? [] }
    var valid: Date? { validTimes.indices.contains(validIndex) ? validTimes[validIndex] : nil }
    var windowStart: Date? { Trend.defaultWindowStart(runs: runs) }

    var comparable: [RunInfo] {
        guard let valid, let ws = windowStart else { return [] }
        return Trend.comparableRuns(runs, valid: valid, kind: kind, windowStart: ws)
    }

    /// Runs the run slider can show in the current mode (Change needs an older run to subtract).
    var frameCount: Int {
        mode == .forecast ? comparable.count : max(0, comparable.count - 1)
    }

    var scale: ColorScale { mode == .forecast ? display.forecastScale : display.changeScale }

    func runLabel(_ k: Int) -> String {
        guard comparable.indices.contains(k) else { return "" }
        let r = comparable[k]
        if showZTimes {
            let f = DateFormatter()
            f.locale = Locale(identifier: "en_US_POSIX")
            f.timeZone = TimeZone(identifier: "UTC")
            f.dateFormat = "HH'z' EEE"
            return "\(ModelName.display(model)) \(f.string(from: r.initTime))"
        }
        guard let newest = comparable.first else { return "" }
        let h = Int(newest.initTime.timeIntervalSince(r.initTime) / 3600)
        return h == 0 ? "Latest run" : "\(h) h earlier"
    }

    var changeLabel: String {
        guard mode == .change, comparable.indices.contains(runIndex),
              let other = compareIndex(for: runIndex) else { return "" }
        return "\(runLabel(runIndex)) minus \(runLabel(other).lowercased())"
    }

    var windowLabel: String {
        guard let ws = windowStart, let valid else { return "" }
        if kind == .instant { return "Valid \(Headline.shortTime(valid))" }
        return "Total \(Headline.shortTime(ws)) → \(Headline.shortTime(valid))"
    }

    // MARK: lifecycle

    func start() async {
        Task.detached(priority: .utility) { GridStore.removeObsoleteCaches() }
        await refreshManifest()
        applyLaunchArguments()
        if let fix = await Location.currentFix() {
            pointName = nil
            point = fix
        }
    }

    /// Dev hook for screenshots: `simctl launch … -initialModel hrrr -initialField t2m -initialMode Change`
    /// (launch arguments land in UserDefaults' argument domain; nothing is persisted).
    private func applyLaunchArguments() {
        let d = UserDefaults.standard
        if let m = d.string(forKey: "initialModel"), availableModels.contains(m) { model = m }
        if let f = d.string(forKey: "initialField"), availableFields.contains(f) { field = f }
        if let s = d.string(forKey: "initialMode"), let m = MapMode(rawValue: s) { mode = m }
        if d.object(forKey: "initialValidHours") != nil, let first = runs.first {
            let target = first.initTime.addingTimeInterval(Double(d.integer(forKey: "initialValidHours")) * 3600)
            if let k = validTimes.firstIndex(of: target) { validIndex = k }
        }
    }

    func refreshManifest() async {
        status = "Loading…"
        do {
            let m = try await store.manifest()
            manifest = m
            status = nil
            if !availableModels.contains(model), let first = availableModels.first { model = first }
            selectionChanged(resetTime: true)
        } catch {
            status = "Can't load data from \(store.baseURL.absoluteString)\n\(error.localizedDescription)"
        }
    }

    func setBaseURL(_ url: URL) async {
        DataSource.baseURL = url
        store = GridStore(baseURL: url)
        await refreshManifest()
    }

    func setPoint(_ c: CLLocationCoordinate2D) {
        pointName = nil
        point = c
    }

    private func selectionChanged(resetTime: Bool) {
        if !availableFields.contains(field), let f = availableFields.first { field = f; return }
        if resetTime {
            // Default valid time: about 3 days out, clamped to what exists.
            let target = (runs.first?.initTime ?? .now).addingTimeInterval(72 * 3600)
            validIndex = validTimes.enumerated().min(by: {
                abs($0.element.timeIntervalSince(target)) < abs($1.element.timeIntervalSince(target))
            })?.offset ?? 0
        }
        reload()
    }

    // MARK: loading

    private func compareIndex(for k: Int) -> Int? {
        switch compareTo {
        case .previous: return comparable.indices.contains(k + 1) ? k + 1 : nil
        case .oldest: return k < comparable.count - 1 ? comparable.count - 1 : nil
        }
    }

    func reload() {
        stop()
        loadTask?.cancel()
        guard let manifest, let valid, let ws = windowStart, let def = manifest.grids[model] else { return }
        let runs = comparable, model = model, field = field, kind = kind, store = store
        let mode = mode, scale = scale, convert = display.convert
        let pairs: [(Int, Int?)] = runs.indices.map { ($0, compareIndex(for: $0)) }
        isLoading = true
        loadTask = Task {
            do {
                var grids = [Grid?](repeating: nil, count: runs.count)
                try await withThrowingTaskGroup(of: (Int, Grid?).self) { group in
                    for (k, r) in runs.enumerated() {
                        group.addTask {
                            (k, try await store.mapGrid(model: model, run: r, field: field, kind: kind,
                                                        valid: valid, windowStart: ws, def: def))
                        }
                    }
                    for try await (k, g) in group { grids[k] = g }
                }
                try Task.checkCancellation()
                let loaded = grids  // immutable snapshot for the detached task
                // Rasterize every frame off the main actor, so the loop just swaps images.
                let images: [Int: Rasterizer.Image] = await Task.detached(priority: .userInitiated) {
                    var out: [Int: Rasterizer.Image] = [:]
                    for (k, other) in pairs {
                        guard let g = loaded[k] else { continue }
                        let shown: Grid
                        if mode == .forecast {
                            shown = g.map(convert)
                        } else {
                            guard let o = other, let og = loaded[o] else { continue }
                            shown = g.map(convert) - og.map(convert)
                        }
                        out[k] = Rasterizer.render(shown, scale: scale)
                    }
                    return out
                }.value
                try Task.checkCancellation()
                self.grids = loaded
                self.gridDef = def
                self.frames = images.compactMapValues { Rasterizer.cgImage($0) }
                self.isLoading = false
                if self.status?.hasPrefix("Couldn't load") == true { self.status = nil }
                if self.runIndex >= self.frameCount { self.runIndex = 0 }
                self.showFrame()
                self.updateHeadline()
            } catch {
                // A newer selection cancelled this load (URLSession reports that as URLError.cancelled).
                if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { return }
                self.isLoading = false
                self.status = "Couldn't load \(FieldDisplay.of(field).name.lowercased()): \(error.localizedDescription)"
            }
        }
    }

    private func showFrame() {
        image = frames[runIndex]
    }

    private func updateHeadline() {
        guard let valid, !grids.isEmpty else { headline = ""; return }
        let values = grids.reversed().map { $0?.value(lat: point.latitude, lon: point.longitude) }  // oldest first
        headline = Headline.sentence(field: field, kind: kind, model: model, valid: valid, values: values)
    }

    // MARK: trend loop

    func togglePlay() { isPlaying ? stop() : play() }

    func stop() {
        playTask?.cancel()
        playTask = nil
        isPlaying = false
    }

    private func play() {
        guard frameCount > 1 else { return }
        isPlaying = true
        playTask = Task {
            while !Task.isCancelled {
                for k in stride(from: frameCount - 1, through: 0, by: -1) {  // oldest -> newest
                    runIndex = k
                    try? await Task.sleep(for: k == 0 ? .milliseconds(1600) : .milliseconds(700))
                    if Task.isCancelled { return }
                }
            }
        }
    }
}
