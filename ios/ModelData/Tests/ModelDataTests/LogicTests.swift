import Foundation
import Testing
@testable import ModelData

private func run(_ id: String, steps: [Int]) -> RunInfo { RunInfo(run: id, complete: true, steps: steps) }
private let gfsSteps = Array(0...120) + Array(stride(from: 123, through: 168, by: 3))

@Suite struct TrendTests {
    let runs = [run("2026120418", steps: gfsSteps), run("2026120412", steps: gfsSteps),
                run("2026120406", steps: gfsSteps), run("2026120400", steps: gfsSteps)]

    @Test func sameValidTimeNotSameForecastHour() throws {
        let valid = try #require(RunInfo.parse("2026120700"))  // f054 of 18z, f072 of 00z
        let comp = Trend.comparableRuns(runs, valid: valid, kind: .instant, windowStart: runs[0].initTime)
        #expect(comp.map(\.run) == runs.map(\.run))
        #expect(comp.map { $0.step(at: valid)! } == [54, 60, 66, 72])
    }

    @Test func accumWindowIsTwoTotalsAtMost() throws {
        let valid = try #require(RunInfo.parse("2026120500"))
        let ws = runs[0].initTime  // 18z
        // newest run: window starts at its init, acc = 0 there -> one file
        #expect(Trend.requiredSteps(runs[0], kind: .accum, valid: valid, windowStart: ws) == [6])
        #expect(Trend.accumSteps(runs[0], valid: valid, windowStart: ws)! == (nil, 6))
        // 00z run: same window = f018 -> f024
        #expect(Trend.requiredSteps(runs[3], kind: .accum, valid: valid, windowStart: ws) == [18, 24])
    }

    @Test func threeHourlyStepsBeyondF120() throws {
        let valid = try #require(RunInfo.parse("2026121000"))  // 00z run f144; 18z run f126
        #expect(Trend.requiredSteps(runs[3], kind: .accum, valid: valid, windowStart: runs[0].initTime) == [18, 144])
        // a window start that isn't one of the run's steps (f121) can't be computed
        let ws121 = runs[3].validTime(121)
        #expect(Trend.accumSteps(runs[3], valid: valid, windowStart: ws121) == nil)
    }

    @Test func emptyWindowHasNoSteps() throws {
        let ws = runs[0].initTime
        #expect(Trend.requiredSteps(runs[0], kind: .accum, valid: ws, windowStart: ws).isEmpty)
    }

    @Test func runsStartingAfterWindowStartAreExcluded() throws {
        let valid = try #require(RunInfo.parse("2026120600"))
        let ws = runs[2].initTime  // user window starting at 06z
        let comp = Trend.comparableRuns(runs, valid: valid, kind: .accum, windowStart: ws)
        #expect(comp.map(\.run) == ["2026120406", "2026120400"])
        // instant fields don't care about the window
        #expect(Trend.comparableRuns(runs, valid: valid, kind: .instant, windowStart: ws).count == 4)
    }

    @Test func runMissingTheValidStepIsExcluded() throws {
        let short = [run("2026120418", steps: Array(0...12)), runs[1]]
        let valid = try #require(RunInfo.parse("2026120512"))
        #expect(Trend.comparableRuns(short, valid: valid, kind: .instant, windowStart: short[0].initTime)
            .map(\.run) == ["2026120412"])
    }

    @Test func validTimesSkipFirstStepForAccumFields() {
        let r = run("2026120418", steps: [0, 1, 2])
        #expect(Trend.validTimes(newest: r, kind: .accum) == [r.validTime(1), r.validTime(2)])
        #expect(Trend.validTimes(newest: r, kind: .instant).count == 3)
    }
}

@Suite struct GridTests {
    let def = GridDef(lonMin: -100, latMax: 40, dlon: 1, dlat: 1, nx: 3, ny: 3)

    @Test func bilinearLookup() throws {
        // value = 10*col + row  (linear, so bilinear is exact)
        let g = Grid(def: def, values: (0..<9).map { Float(10 * ($0 % 3) + $0 / 3) })
        #expect(g.value(lat: 40, lon: -100) == 0)
        #expect(g.value(lat: 38, lon: -98) == 22)
        let mid = try #require(g.value(lat: 39.5, lon: -99.25))  // row 0.5, col 0.75
        #expect(abs(mid - 8.0) < 1e-5)
        #expect(g.value(lat: 41, lon: -99) == nil)
        #expect(g.value(lat: 39, lon: -101) == nil)
    }

    @Test func missingNeighbourGivesNil() {
        var vals = [Float](repeating: 1, count: 9)
        vals[4] = .nan
        let g = Grid(def: def, values: vals)
        #expect(g.value(lat: 39.5, lon: -99.5) == nil)
        #expect(g.value(lat: 40, lon: -100) == 1)
    }

    @Test func clampAndDifference() throws {
        let a = Grid.filled(def, 2), b = Grid.filled(def, 0.5)
        let c = Grid(def: def, values: [-0.25, .nan, 0, 1, 2, 3, 4, 5, 6]).clampedNonNegative()
        #expect(c.values[0] == 0 && c.values[1].isNaN && c.values[3] == 1)
        #expect((a - b).values.allSatisfy { $0 == 1.5 })
    }
}

@Suite struct RasterizerTests {
    @Test func mercatorRoundTrip() {
        for lat in stride(from: -80.0, through: 80, by: 10) {
            #expect(abs(Rasterizer.latitude(mercatorY: Rasterizer.mercatorY(lat)) - lat) < 1e-9)
        }
    }

    @Test func rowsLandOnTheRightLatitudes() {
        let def = GridDef(lonMin: -126, latMax: 51, dlon: 0.25, dlat: 0.25, nx: 241, ny: 117)
        let h = Rasterizer.outputHeight(def)
        #expect(Rasterizer.sourceRow(outputRow: 0, height: h, def: def) == 0)
        #expect(Rasterizer.sourceRow(outputRow: h - 1, height: h, def: def) == def.ny - 1)
        // Mercator stretches the north: the northern half of the image covers fewer degrees
        // than the southern half, so the middle output row maps north of the middle grid row.
        #expect(Rasterizer.sourceRow(outputRow: h / 2, height: h, def: def) < def.ny / 2)
        // Each output row samples the grid row nearest to its own latitude.
        let yN = Rasterizer.mercatorY(def.edgeNorth), yS = Rasterizer.mercatorY(def.edgeSouth)
        for r in stride(from: 0, to: h, by: 7) {
            let lat = Rasterizer.latitude(mercatorY: yN - (Double(r) + 0.5) * (yN - yS) / Double(h))
            let j = Rasterizer.sourceRow(outputRow: r, height: h, def: def)
            #expect(abs(def.lat(j) - lat) <= def.dlat / 2 + 1e-9)
        }
    }

    @Test func nanIsTransparentAndColorsApply() {
        let def = GridDef(lonMin: 0, latMax: 1, dlon: 1, dlat: 1, nx: 2, ny: 2)
        let img = Rasterizer.render(Grid(def: def, values: [.nan, 0.005, 0.3, 50]), scale: .precip)
        #expect(img.width == 2 && img.rgba.count == img.width * img.height * 4)
        #expect(img.rgba[3] == 0)        // NaN
        #expect(img.rgba[7] == 0)        // below 0.01″: transparent
        let last = img.rgba.count - 4
        #expect(img.rgba[last + 3] == 255)  // 50″ clamps to the top color
        #expect(Rasterizer.cgImage(img) != nil)
    }

    @Test func divergingScaleSignConvention() {
        let wetter = ColorScale.diverging(limit: 1, positiveIsBlue: true).color(0.8)
        #expect(wetter.2 > wetter.0)  // blue > red
        let warmer = ColorScale.diverging(limit: 10, positiveIsBlue: false).color(8)
        #expect(warmer.0 > warmer.2)
        #expect(ColorScale.diverging(limit: 1, positiveIsBlue: true).color(0.01).3 == 0)  // deadband
    }
}

@Suite struct HeadlineTests {
    let valid = RunInfo.parse("2026120518")!  // Sat Dec 5, 18z
    let utc = TimeZone(identifier: "UTC")!

    @Test func precip() {
        let mm: [Float?] = [1.4, 1.5, 2.2, 3.5].map { $0 * 25.4 }
        let s = Headline.sentence(field: "apcp", kind: .accum, model: "gfs", valid: valid, values: mm, timeZone: utc)
        #expect(s == "Precip through Sat 6pm: 1.4″ → 1.5″ → 2.2″ → 3.5″ over the last 4 GFS runs.")
    }

    @Test func snowLikeTheBrief() {
        let cm: [Float?] = [8, 5, 3].map { $0 * 2.54 }
        let s = Headline.sentence(field: "snow10", kind: .accum, model: "gfs", valid: valid, values: cm, timeZone: utc)
        #expect(s == "Snow (10:1) through Sat 6pm: 8″ → 5″ → 3″ over the last 3 GFS runs.")
    }

    @Test func temperatureSmallPrecipAndMissing() {
        let t = Headline.sentence(field: "t2m", kind: .instant, model: "hrrr", valid: valid,
                                  values: [5, nil, 1.6667], timeZone: utc)
        #expect(t == "Temperature Sat 6pm: 41° → – → 35° over the last 3 HRRR runs.")
        let p = Headline.sentence(field: "apcp", kind: .accum, model: "ecmwf", valid: valid,
                                  values: [0.84 * 25.4], timeZone: utc)
        #expect(p == "Precip through Sat 6pm: 0.84″ (ECMWF).")
        let none = Headline.sentence(field: "t2m", kind: .instant, model: "hrrr", valid: valid,
                                     values: [nil, nil], timeZone: utc)
        #expect(none == "Temperature Sat 6pm: no HRRR data at this location.")
    }
}
