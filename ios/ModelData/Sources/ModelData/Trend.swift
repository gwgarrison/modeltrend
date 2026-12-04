import Foundation

/// Same-valid-time comparisons across runs (spec §5). Pure functions over manifest data.
public enum Trend {
    /// Valid times offered by the slider: the newest run's steps.
    /// An accum total at the first step is 0 by definition, so it's skipped for them.
    public static func validTimes(newest: RunInfo, kind: FieldKind) -> [Date] {
        let steps = kind == .accum ? Array(newest.steps.dropFirst()) : newest.steps
        return steps.map(newest.validTime)
    }

    /// Index of `date` in `times`, or of the closest time (ties: the earlier one). Used to keep
    /// the user's valid time when the list changes (a new run arrives).
    public static func nearestIndex(to date: Date, in times: [Date]) -> Int? {
        times.firstIndex(of: date) ?? times.indices.min {
            abs(times[$0].timeIntervalSince(date)) < abs(times[$1].timeIntervalSince(date))
        }
    }

    /// Default window start: the newest run's init time.
    public static func defaultWindowStart(runs: [RunInfo]) -> Date? { runs.first?.initTime }

    /// Runs that can be compared at `valid`, newest first.
    /// - instant fields: the run has a step exactly at `valid`;
    /// - accum fields: additionally the run started no later than `windowStart`, and the
    ///   window start is one of its steps (so `acc[valid] − acc[windowStart]` covers
    ///   exactly `[windowStart, valid]`).
    public static func comparableRuns(_ runs: [RunInfo], valid: Date, kind: FieldKind,
                                      windowStart: Date) -> [RunInfo] {
        runs.filter { r in
            guard r.step(at: valid) != nil else { return false }
            guard kind == .accum else { return true }
            guard r.initTime <= windowStart, valid > windowStart else { return false }
            return r.initTime == windowStart || r.step(at: windowStart) != nil
        }
    }

    /// The two totals whose difference is the window total over `[windowStart, valid]` (spec §5):
    /// `to` = valid − init, `from` = windowStart − init, or nil when the window starts at init
    /// (acc = 0 there, no file). Nil if either isn't one of the run's steps or the window is empty.
    public static func accumSteps(_ run: RunInfo, valid: Date, windowStart: Date) -> (from: Int?, to: Int)? {
        guard let to = run.step(at: valid), let lo = run.step(at: windowStart), lo < to else { return nil }
        return (lo == run.steps.first ? nil : lo, to)
    }

    /// The files needed to show `field` for `run` at `valid` (1 or 2), in order [from, to].
    public static func requiredSteps(_ run: RunInfo, kind: FieldKind, valid: Date, windowStart: Date) -> [Int] {
        switch kind {
        case .instant: return run.step(at: valid).map { [$0] } ?? []
        case .accum:
            guard let s = accumSteps(run, valid: valid, windowStart: windowStart) else { return [] }
            return (s.from.map { [$0] } ?? []) + [s.to]
        }
    }
}
