import Foundation

/// Fetches and caches grids. Grid files are immutable (spec §1), so they're cached on
/// disk by path forever; the manifest is always refetched. Decoding runs off the
/// actor in child tasks, so the caller's main actor is never blocked.
public actor GridStore {
    public nonisolated let baseURL: URL
    private let signer: S3Signer?             // private bucket: sign every GET
    private let session: URLSession
    private let cacheDir: URL?
    private var memory: [String: Grid] = [:]   // computed map grids (sums / single steps)
    private var memoryOrder: [String] = []
    private var memoryBytes = 0
    private let memoryLimit: Int

    public init(baseURL: URL, signer: S3Signer? = nil, session: URLSession = .shared,
                cacheDir: URL? = GridStore.defaultCacheDir, memoryLimitBytes: Int = 200 << 20) {
        self.baseURL = baseURL
        self.signer = signer
        self.session = session
        self.cacheDir = cacheDir
        self.memoryLimit = memoryLimitBytes
    }

    public static var defaultCacheDir: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent("ModelData", isDirectory: true)
    }

    /// Deletes cached files from older spec layouts (`<host>/v2/…`) that this build can't read.
    public nonisolated static func removeObsoleteCaches(in dir: URL? = defaultCacheDir) {
        let fm = FileManager.default
        guard let dir, let hosts = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) else { return }
        for host in hosts {
            for sub in (try? fm.contentsOfDirectory(at: host, includingPropertiesForKeys: nil)) ?? []
            where sub.lastPathComponent.hasPrefix("v") && sub.lastPathComponent != GridPath.prefix {
                try? fm.removeItem(at: sub)
            }
        }
    }

    public enum StoreError: Error, LocalizedError {
        case http(Int, String, body: String = "")

        public var errorDescription: String? {
            switch self {
            // B2's free tier refuses downloads once the daily cap is reached
            case .http(let code, _, let body) where code == 403 && body.lowercased().contains("cap"):
                return "Data limit reached for today — try again later."
            case .http(403, _, _), .http(401, _, _):
                return "The data server refused access (check the date and time on this device)."
            case .http(404, let path, _): return "Not found on the server: \(path)"
            case .http(let code, _, _): return "The data server answered \(code)."
            }
        }
    }

    private func request(_ path: String) -> URLRequest {
        var req = URLRequest(url: baseURL.appendingPathComponent(path))
        signer?.sign(&req)
        return req
    }

    /// Disk cache folder for this base URL: host plus the URL's path, so two buckets on the
    /// same host (B2's /file/<bucket>/ URLs) never share a cache.
    private var cacheRoot: URL? {
        guard let cacheDir else { return nil }
        let host = baseURL.host() ?? "local"
        let path = baseURL.path().split(separator: "/").joined(separator: "_")
        let hostDir = cacheDir.appendingPathComponent(host, isDirectory: true)
        return path.isEmpty ? hostDir : hostDir.appendingPathComponent(path, isDirectory: true)
    }

    /// Deletes cached runs that are no longer in the manifest (grids are immutable, so
    /// anything cached for a listed run stays valid). Returns the number of runs removed.
    @discardableResult
    public func pruneCache(keeping manifest: Manifest) -> Int {
        guard let root = cacheRoot?.appendingPathComponent(GridPath.prefix, isDirectory: true) else { return 0 }
        let fm = FileManager.default
        var removed = 0
        for modelDir in (try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? [] {
            let keep = Set(manifest.runs(modelDir.lastPathComponent).map(\.run))
            for runDir in (try? fm.contentsOfDirectory(at: modelDir, includingPropertiesForKeys: nil)) ?? []
            where !keep.contains(runDir.lastPathComponent) {
                if (try? fm.removeItem(at: runDir)) != nil { removed += 1 }
            }
        }
        return removed
    }

    // MARK: manifest

    public func manifest() async throws -> Manifest {
        var req = request(GridPath.manifest)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let (data, resp) = try await session.data(for: req)
        try Self.check(resp, data, GridPath.manifest)
        return try Manifest.decode(data)
    }

    // MARK: grids

    /// One raw `.bin` file's bytes, from disk cache or network.
    public func fileData(_ path: String) async throws -> Data {
        let local = cacheRoot?.appendingPathComponent(path)
        if let local, let d = try? Data(contentsOf: local) { return d }
        let (data, resp) = try await session.data(for: request(path))
        try Self.check(resp, data, path)
        if let local {
            try? FileManager.default.createDirectory(at: local.deletingLastPathComponent(),
                                                     withIntermediateDirectories: true)
            try? data.write(to: local, options: .atomic)
        }
        return data
    }

    /// The grid shown for one run: a single step (instant), or for accum fields the window
    /// total `acc[to] − acc[from]` clamped ≥ 0 (spec §5) — at most two files.
    public func mapGrid(model: String, run: RunInfo, field: String, kind: FieldKind,
                        valid: Date, windowStart: Date, def: GridDef) async throws -> Grid? {
        let steps = Trend.requiredSteps(run, kind: kind, valid: valid, windowStart: windowStart)
        guard !steps.isEmpty else { return nil }
        let key = "\(model)/\(run.run)/\(field)/\(steps.first!)-\(steps.last!)"
        if let g = memory[key] { touch(key); return g }

        let paths = steps.map { GridPath.grid(model: model, run: run.run, field: field, step: $0) }
        var grids = [Grid?](repeating: nil, count: paths.count)
        try await withThrowingTaskGroup(of: (Int, Grid).self) { group in
            var next = 0
            func add() {
                let k = next, p = paths[next]
                next += 1
                group.addTask { [self] in
                    let data = try await self.fileData(p)
                    return (k, try GridDecoder.decode(data, def: def))  // decodes in the child task
                }
            }
            for _ in 0..<min(8, paths.count) { add() }
            while let (k, g) = try await group.next() {
                grids[k] = g
                if next < paths.count { add() }
            }
        }
        let got = grids.compactMap { $0 }
        guard got.count == paths.count, let last = got.last else { return nil }
        let result: Grid
        switch kind {
        case .instant: result = last
        case .accum: result = (got.count == 2 ? last - got[0] : last).clampedNonNegative()
        }
        remember(key, result)
        return result
    }

    private func remember(_ key: String, _ g: Grid) {
        memory[key] = g
        memoryOrder.append(key)
        memoryBytes += g.values.count * 4
        while memoryBytes > memoryLimit, let oldest = memoryOrder.first {
            memoryOrder.removeFirst()
            if let old = memory.removeValue(forKey: oldest) { memoryBytes -= old.values.count * 4 }
        }
    }

    private func touch(_ key: String) {
        if let i = memoryOrder.firstIndex(of: key) {
            memoryOrder.remove(at: i)
            memoryOrder.append(key)
        }
    }

    private static func check(_ resp: URLResponse, _ data: Data, _ path: String) throws {
        if let h = resp as? HTTPURLResponse, !(200..<300).contains(h.statusCode) {
            throw StoreError.http(h.statusCode, path, body: String(decoding: data.prefix(500), as: UTF8.self))
        }
    }
}
