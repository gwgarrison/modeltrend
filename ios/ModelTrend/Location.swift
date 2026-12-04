import CoreLocation

enum Location {
    static let fallback = CLLocationCoordinate2D(latitude: 39.74, longitude: -104.99)  // Denver
    static let fallbackName = "Denver"

    /// One When-In-Use location fix, or nil if denied/unavailable (caller falls back).
    static func currentFix(timeout: Duration = .seconds(10)) async -> CLLocationCoordinate2D? {
        let session = CLServiceSession(authorization: .whenInUse)
        defer { session.invalidate() }
        return await withTaskGroup(of: CLLocationCoordinate2D?.self) { group in
            group.addTask {
                do {
                    for try await update in CLLocationUpdate.liveUpdates() {
                        if update.authorizationDenied || update.authorizationDeniedGlobally { return nil }
                        if let loc = update.location { return loc.coordinate }
                    }
                } catch {}
                return nil
            }
            group.addTask {
                try? await Task.sleep(for: timeout)
                return nil
            }
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
    }
}
