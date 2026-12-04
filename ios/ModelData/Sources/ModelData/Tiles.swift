import Foundation

/// One map tile to render: its edges in lon / Web-Mercator y and its pixel size.
/// Built from MapKit map points (x east from −180°, y south from the top of the world).
public struct TileGeometry: Sendable, Equatable {
    public static let worldSize = 268_435_456.0  // MKMapSize.world.width (2^28 map points)

    public let west: Double     // lon of the left edge, degrees
    public let northY: Double   // Mercator y (radians) of the top edge
    public let dLon: Double     // degrees per pixel
    public let dY: Double       // Mercator y per pixel (y decreases going down)
    public let width: Int
    public let height: Int

    public init(west: Double, northY: Double, dLon: Double, dY: Double, width: Int, height: Int) {
        self.west = west; self.northY = northY; self.dLon = dLon; self.dY = dY
        self.width = width; self.height = height
    }

    /// From an MKMapRect's origin and size (map points).
    public init(mapX: Double, mapY: Double, mapWidth: Double, mapHeight: Double, width: Int, height: Int) {
        let w = TileGeometry.worldSize
        self.init(west: mapX / w * 360 - 180,
                  northY: .pi * (1 - 2 * mapY / w),
                  dLon: mapWidth / w * 360 / Double(width),
                  dY: 2 * .pi * mapHeight / w / Double(height),
                  width: width, height: height)
    }

    /// Lon/lat at the center of pixel (x, y).
    public func lonLat(x: Int, y: Int) -> (lon: Double, lat: Double) {
        (west + (Double(x) + 0.5) * dLon, Rasterizer.latitude(mercatorY: northY - (Double(y) + 0.5) * dY))
    }
}

/// Grid sampling shared by the point headline, the CPU renderer and (mirrored) the shader.
/// `fx`/`fy` are fractional column/row coordinates: 0 = the first cell center.
public enum GridSampling {
    /// The cell containing the point; NaN outside the grid's cell edges.
    public static func nearest(_ g: Grid, fx: Double, fy: Double) -> Float {
        let i = Int((fx + 0.5).rounded(.down)), j = Int((fy + 0.5).rounded(.down))
        guard i >= 0, j >= 0, i < g.def.nx, j < g.def.ny else { return .nan }
        return g[j, i]
    }

    /// Bilinear between cell centers. NaN outside the cell edges, or if any corner that
    /// carries weight is NaN (so a domain edge never invents data). Within the outer half
    /// cell it uses the edge value, so coverage matches `nearest`.
    public static func bilinear(_ g: Grid, fx: Double, fy: Double) -> Float {
        let nx = g.def.nx, ny = g.def.ny
        guard fx >= -0.5, fy >= -0.5, fx < Double(nx) - 0.5, fy < Double(ny) - 0.5 else { return .nan }
        return interpolate(g, fx: min(max(fx, 0), Double(nx - 1)), fy: min(max(fy, 0), Double(ny - 1)))
    }

    /// Bilinear for 0 ≤ fx ≤ nx−1, 0 ≤ fy ≤ ny−1 (callers check the range).
    static func interpolate(_ g: Grid, fx: Double, fy: Double) -> Float {
        let i0 = min(Int(fx), g.def.nx - 2), j0 = min(Int(fy), g.def.ny - 2)
        let wx = fx - Double(i0), wy = fy - Double(j0)
        let corners: [(Int, Int, Double)] = [(j0, i0, (1 - wx) * (1 - wy)), (j0, i0 + 1, wx * (1 - wy)),
                                             (j0 + 1, i0, (1 - wx) * wy), (j0 + 1, i0 + 1, wx * wy)]
        var acc = 0.0
        for (j, i, w) in corners where w > 0 {
            let v = g[j, i]
            if v.isNaN { return .nan }
            acc += w * Double(v)
        }
        return Float(acc)
    }
}

/// How a layer is drawn.
public struct RenderParams: Sendable, Equatable {
    public enum Mode: Sendable, Equatable { case forecast, change }
    public var mode: Mode
    public var affine: Affine
    public var smooth: Bool

    public init(mode: Mode, affine: Affine, smooth: Bool) {
        self.mode = mode; self.affine = affine; self.smooth = smooth
    }
}

/// A grid with a stable identity, so renderers can cache its GPU texture.
public final class LayerGrid: Sendable {
    public let id: String
    public let grid: Grid
    public init(id: String, grid: Grid) { self.id = id; self.grid = grid }
}

/// Everything needed to draw the map overlay: `a` (forecast), or `a − b` (change).
public struct MapLayer: Sendable {
    public let a: LayerGrid
    public let b: LayerGrid?
    public let params: RenderParams
    public let scale: ColorScale
    public let alpha: Float  // overlay opacity (light appearance)

    public init(a: LayerGrid, b: LayerGrid?, params: RenderParams, scale: ColorScale, alpha: Float = 0.85) {
        self.a = a; self.b = b; self.params = params; self.scale = scale; self.alpha = alpha
    }

    public var def: GridDef { a.grid.def }
}

/// Reference renderer: the per-pixel math in plain Swift. Used when Metal is unavailable
/// and as the oracle the GPU renderer is tested against.
public enum CPUTileRenderer {
    public static func render(_ layer: MapLayer, tile: TileGeometry) -> Rasterizer.Image? {
        let def = layer.def
        if layer.params.mode == .change, layer.b == nil { return nil }
        let w = tile.width, h = tile.height
        let fxs = (0..<w).map { x in (tile.west + (Double(x) + 0.5) * tile.dLon - def.lonMin) / def.dlon }
        let fys = (0..<h).map { y in
            (def.latMax - Rasterizer.latitude(mercatorY: tile.northY - (Double(y) + 0.5) * tile.dY)) / def.dlat
        }
        let smooth = layer.params.smooth
        func sample(_ g: Grid, _ fx: Double, _ fy: Double) -> Float {
            smooth ? GridSampling.bilinear(g, fx: fx, fy: fy) : GridSampling.nearest(g, fx: fx, fy: fy)
        }
        let aff = layer.params.affine
        var out = [UInt8](repeating: 0, count: w * h * 4)
        for y in 0..<h {
            for x in 0..<w {
                let va = sample(layer.a.grid, fxs[x], fys[y])
                let v: Float
                if layer.params.mode == .change, let b = layer.b {
                    v = aff.scale * (va - sample(b.grid, fxs[x], fys[y]))
                } else {
                    v = aff.apply(va)
                }
                let c = layer.scale.color(v)
                let k = 4 * (y * w + x)
                out[k] = c.0; out[k + 1] = c.1; out[k + 2] = c.2; out[k + 3] = c.3
            }
        }
        return Rasterizer.Image(width: w, height: h, rgba: out)
    }
}
