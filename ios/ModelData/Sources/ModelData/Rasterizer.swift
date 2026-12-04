import CoreGraphics
import Foundation

/// Turns a lat-lon grid into an RGBA image whose rows are spaced evenly in Web Mercator y,
/// so it can be stretched over the grid's map rect without north/south distortion.
public enum Rasterizer {
    public struct Image: Sendable {
        public let width: Int
        public let height: Int
        public let rgba: [UInt8]  // premultiplied RGBA, row 0 = north edge
    }

    public static func mercatorY(_ latDeg: Double) -> Double {
        log(tan(.pi / 4 + latDeg * .pi / 360))
    }

    public static func latitude(mercatorY y: Double) -> Double {
        (2 * atan(exp(y)) - .pi / 2) * 180 / .pi
    }

    /// Output height giving roughly the grid's own pixel density at mid-latitude.
    public static func outputHeight(_ def: GridDef) -> Int {
        let spanY = mercatorY(def.edgeNorth) - mercatorY(def.edgeSouth)
        let spanX = (def.edgeEast - def.edgeWest) * .pi / 180
        return max(1, Int((Double(def.nx) * spanY / spanX).rounded()))
    }

    /// Grid row sampled by output row `r` (nearest neighbour; cells stay crisp and honest).
    public static func sourceRow(outputRow r: Int, height: Int, def: GridDef) -> Int {
        let yN = mercatorY(def.edgeNorth), yS = mercatorY(def.edgeSouth)
        let y = yN - (Double(r) + 0.5) * (yN - yS) / Double(height)
        let lat = latitude(mercatorY: y)
        let j = Int(((def.latMax - lat) / def.dlat).rounded())
        return min(max(j, 0), def.ny - 1)
    }

    /// `values` are in display units already.
    public static func render(_ grid: Grid, scale: ColorScale) -> Image {
        let def = grid.def
        let w = def.nx, h = outputHeight(def)
        // Precompute one color row per source row actually used.
        var rowCache: [Int: [UInt8]] = [:]
        var out = [UInt8](repeating: 0, count: w * h * 4)
        for r in 0..<h {
            let j = sourceRow(outputRow: r, height: h, def: def)
            let row: [UInt8]
            if let cached = rowCache[j] {
                row = cached
            } else {
                var tmp = [UInt8](repeating: 0, count: w * 4)
                for i in 0..<w {
                    let c = scale.color(grid[j, i])
                    tmp[4 * i] = c.0; tmp[4 * i + 1] = c.1; tmp[4 * i + 2] = c.2; tmp[4 * i + 3] = c.3
                }
                rowCache[j] = tmp
                row = tmp
            }
            out.replaceSubrange((r * w * 4)..<((r + 1) * w * 4), with: row)
        }
        return Image(width: w, height: h, rgba: out)
    }

    public static func cgImage(_ img: Image) -> CGImage? {
        let data = Data(img.rgba) as CFData
        guard let provider = CGDataProvider(data: data) else { return nil }
        return CGImage(width: img.width, height: img.height, bitsPerComponent: 8, bitsPerPixel: 32,
                       bytesPerRow: img.width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                       bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    }
}
