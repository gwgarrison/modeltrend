import CoreGraphics
import Foundation

/// RGBA images for map tiles (see `CPUTileRenderer`, `MetalTileRenderer`) and Mercator helpers.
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

    public static func cgImage(_ img: Image) -> CGImage? {
        let data = Data(img.rgba) as CFData
        guard let provider = CGDataProvider(data: data) else { return nil }
        return CGImage(width: img.width, height: img.height, bitsPerComponent: 8, bitsPerPixel: 32,
                       bytesPerRow: img.width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                       bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    }
}
