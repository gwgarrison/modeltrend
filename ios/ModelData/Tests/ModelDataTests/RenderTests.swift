import Foundation
import Testing
@testable import ModelData

/// Synthetic grid: a smooth field with a NaN hole and an HRRR-like NaN border on the west.
private func testGrid(_ def: GridDef, seed: Float = 0) -> Grid {
    var v = [Float](repeating: 0, count: def.nx * def.ny)
    for j in 0..<def.ny {
        for i in 0..<def.nx {
            let x = Float(i) / Float(def.nx), y = Float(j) / Float(def.ny)
            v[j * def.nx + i] = 40 * x * x + 25 * sin(6 * y + seed) + 10 * x * y - 5 + seed
        }
    }
    for j in 0..<def.ny { for i in 0..<3 { v[j * def.nx + i] = .nan } }     // west border
    v[(def.ny / 2) * def.nx + def.nx / 2] = .nan                              // hole
    return Grid(def: def, values: v)
}

private let def = GridDef(lonMin: -126, latMax: 51, dlon: 0.25, dlat: 0.25, nx: 241, ny: 117)

/// A tile covering lon/lat box [w, e] × [s, n] at the given pixel size.
private func tile(w: Double, e: Double, s: Double, n: Double, width: Int, height: Int) -> TileGeometry {
    let yN = Rasterizer.mercatorY(n), yS = Rasterizer.mercatorY(s)
    return TileGeometry(west: w, northY: yN, dLon: (e - w) / Double(width), dY: (yN - yS) / Double(height),
                        width: width, height: height)
}

private let tiles: [TileGeometry] = [
    tile(w: -127, e: -65, s: 21, n: 52, width: 300, height: 200),        // CONUS-wide
    tile(w: -100.3, e: -99.1, s: 39.2, n: 40.1, width: 256, height: 256),  // zoomed in
    tile(w: -128, e: -122, s: 46, n: 53, width: 128, height: 160),        // across the NW grid edge
    tile(w: -90, e: -70, s: 25, n: 31, width: 97, height: 61),            // odd, non-square
]

@Suite struct TileGeometryTests {
    @Test func mercatorRoundTrip() {
        for lat in stride(from: -80.0, through: 80, by: 10) {
            #expect(abs(Rasterizer.latitude(mercatorY: Rasterizer.mercatorY(lat)) - lat) < 1e-9)
        }
    }

    @Test func mapRectCornersMapToTheRightPlace() {
        // MKMapRect for the whole world: center pixel of a 2x2 tile is at ±90° lon, ±66.5° lat.
        let w = TileGeometry.worldSize
        let t = TileGeometry(mapX: 0, mapY: 0, mapWidth: w, mapHeight: w, width: 2, height: 2)
        #expect(abs(t.west + 180) < 1e-12 && abs(t.northY - .pi) < 1e-12)
        let (lon, lat) = t.lonLat(x: 1, y: 1)
        #expect(abs(lon - 90) < 1e-9)
        #expect(abs(lat + Rasterizer.latitude(mercatorY: .pi / 2)) < 1e-9)
        // the tile helper used below agrees with lonLat at the edges
        let z = tiles[1]
        #expect(abs(z.lonLat(x: 0, y: 0).lon - (-100.3 + z.dLon / 2)) < 1e-9)
    }
}

@Suite struct SamplingTests {
    @Test func bilinearMatchesPointLookup() {
        let g = testGrid(def)
        var checked = 0
        for k in 0..<500 {
            let fx = Double(k % 37) * 6.3 + 0.17, fy = Double(k % 23) * 4.9 + 0.31
            let lon = def.lonMin + fx * def.dlon, lat = def.latMax - fy * def.dlat
            let b = GridSampling.bilinear(g, fx: fx, fy: fy)
            if let p = g.value(lat: lat, lon: lon) { #expect(b == p); checked += 1 } else { #expect(b.isNaN) }
        }
        #expect(checked > 300)
    }

    @Test func nanCornersAndEdges() {
        let g = testGrid(def)
        #expect(GridSampling.bilinear(g, fx: 2.5, fy: 10).isNaN)      // touches the NaN border
        #expect(!GridSampling.bilinear(g, fx: 3.0, fy: 10).isNaN)     // exactly on a good column
        #expect(GridSampling.nearest(g, fx: 240.49, fy: 0) == g[0, 240])
        #expect(GridSampling.nearest(g, fx: 240.5, fy: 0).isNaN)      // past the outer cell edge
        #expect(GridSampling.bilinear(g, fx: 240.4, fy: -0.4) == g[0, 240])  // outer half cell: edge value
    }
}

@Suite struct CPURendererTests {
    @Test func forecastChangeNaNAndOutside() throws {
        let d = GridDef(lonMin: 0, latMax: 1, dlon: 1, dlat: 1, nx: 2, ny: 2)
        let a = LayerGrid(id: "a", grid: Grid(def: d, values: [.nan, 0.005 * 25.4, 0.3 * 25.4, 50 * 25.4]))
        let b = LayerGrid(id: "b", grid: Grid(def: d, values: [0, 0, 0.3 * 25.4, 49 * 25.4]))
        // 4x4 pixels over [-0.5, 1.5] x [-0.5, 1.5]: each cell is a 2x2 block (nearest)
        let t = tile(w: -0.5, e: 1.5, s: -0.5, n: 1.5, width: 4, height: 4)
        let fx = FieldDisplay.of(FieldID.apcp)
        let fc = MapLayer(a: a, b: nil, params: .init(mode: .forecast, affine: fx.affine, smooth: false), scale: fx.forecastScale)
        let img = try #require(CPUTileRenderer.render(fc, tile: t))
        func px(_ i: Rasterizer.Image, _ x: Int, _ y: Int) -> [UInt8] { Array(i.rgba[(4 * (y * 4 + x))..<(4 * (y * 4 + x) + 4)]) }
        #expect(px(img, 0, 0)[3] == 0)        // NaN
        #expect(px(img, 3, 0)[3] == 0)        // 0.005″ below the first stop: transparent
        #expect(px(img, 3, 3)[3] == 255)      // 50″ -> top color
        let top = fx.forecastScale.color(50)
        #expect(px(img, 3, 3) == [top.0, top.1, top.2, top.3])
        // change: 0.3-0.3 = 0 (deadband, transparent); 50-49 = +1″ -> top of the blue side
        let ch = MapLayer(a: a, b: b, params: .init(mode: .change, affine: fx.affine, smooth: false), scale: fx.changeScale)
        let ci = try #require(CPUTileRenderer.render(ch, tile: t))
        #expect(px(ci, 0, 3)[3] == 0)
        let one = fx.changeScale.color(1)
        #expect(px(ci, 3, 3) == [one.0, one.1, one.2, one.3])
        // change without a compare grid draws nothing
        #expect(CPUTileRenderer.render(MapLayer(a: a, b: nil, params: ch.params, scale: ch.scale), tile: t) == nil)
        // a tile entirely outside the grid is transparent
        let away = try #require(CPUTileRenderer.render(fc, tile: tile(w: 10, e: 12, s: 10, n: 12, width: 4, height: 4)))
        #expect(away.rgba.allSatisfy { $0 == 0 })
    }
}

@Suite struct GPUParityTests {
    struct Case: CustomStringConvertible {
        let field: String; let mode: RenderParams.Mode; let smooth: Bool
        var description: String { "\(field) \(mode) smooth=\(smooth)" }
    }

    static let cases: [Case] = [FieldID.apcp, FieldID.t2m, FieldID.gust].flatMap { f in
        [RenderParams.Mode.forecast, .change].flatMap { m in [true, false].map { Case(field: f, mode: m, smooth: $0) } }
    }

    @Test(arguments: cases) func gpuMatchesCPU(_ c: Case) throws {
        let gpu = LayerRenderer(preferGPU: true)
        #if os(macOS)
        #expect(gpu.usesGPU, "this Mac should have Metal; parity would otherwise be skipped")
        #endif
        guard gpu.usesGPU else { return }
        let d = FieldDisplay.of(c.field)
        // grids in spec units chosen so display values span each scale
        let spread: Float = c.field == FieldID.apcp ? 3 : 1
        let ga = testGrid(def).map { $0 * spread }, gb = testGrid(def, seed: 0.7).map { $0 * spread }
        let layer = MapLayer(a: LayerGrid(id: "a-\(c)", grid: ga), b: LayerGrid(id: "b-\(c)", grid: gb),
                             params: .init(mode: c.mode, affine: d.affine, smooth: c.smooth),
                             scale: c.mode == .forecast ? d.forecastScale : d.changeScale)
        var pixels = 0, off = 0, worst = 0
        for t in tiles {
            let g = try #require(gpu.render(layer, tile: t))
            let r = try #require(CPUTileRenderer.render(layer, tile: t))
            #expect(g.width == r.width && g.height == r.height)
            for p in stride(from: 0, to: g.rgba.count, by: 4) {
                pixels += 1
                let diff = (0..<4).map { abs(Int(g.rgba[p + $0]) - Int(r.rgba[p + $0])) }.max()!
                if diff > 1 { off += 1; worst = max(worst, diff) }
            }
        }
        print("parity \(c): \(off)/\(pixels) pixels differ by >1 (worst \(worst))")
        // ±1 everywhere except pixels within float rounding of a bin edge or NaN/edge boundary
        #expect(Double(off) / Double(pixels) < 0.001, "\(c): \(off)/\(pixels) pixels differ (worst \(worst))")
    }
}
