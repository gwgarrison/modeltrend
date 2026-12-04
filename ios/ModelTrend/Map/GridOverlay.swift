import MapKit
import ModelData
import os
import UIKit

/// Covers a spec grid's cell-edge box; the renderer draws the tiles inside it.
final class GridOverlay: NSObject, MKOverlay, @unchecked Sendable {
    let def: GridDef
    let coordinate: CLLocationCoordinate2D
    let boundingMapRect: MKMapRect

    init(def: GridDef) {
        self.def = def
        let nw = MKMapPoint(CLLocationCoordinate2D(latitude: def.edgeNorth, longitude: def.edgeWest))
        let se = MKMapPoint(CLLocationCoordinate2D(latitude: def.edgeSouth, longitude: def.edgeEast))
        boundingMapRect = MKMapRect(x: nw.x, y: nw.y, width: se.x - nw.x, height: se.y - nw.y)
        coordinate = CLLocationCoordinate2D(latitude: (def.edgeNorth + def.edgeSouth) / 2,
                                            longitude: (def.edgeWest + def.edgeEast) / 2)
    }
}

/// Draws each MapKit tile on demand at its on-screen resolution: the GPU (or the CPU
/// fallback) colors the raw grid(s) for exactly that tile, so Mercator is exact per pixel
/// and detail follows the zoom. MapKit calls `draw` on background threads, concurrently.
final class GridOverlayRenderer: MKOverlayRenderer, @unchecked Sendable {
    /// Shared across renderers: compiled pipeline + texture cache. `-renderer cpu` forces the fallback.
    static let engine = LayerRenderer(preferGPU: UserDefaults.standard.string(forKey: "renderer") != "cpu")
    private static let log = Logger(subsystem: "com.manicmutt.modeltrend", category: "render")
    private static let maxTilePixels = 1024.0

    private let lock = NSLock()
    private var _layer: MapLayer?

    var layer: MapLayer? {
        get { lock.withLock { _layer } }
        set {
            lock.withLock { _layer = newValue }
            setNeedsDisplay()
        }
    }

    override func draw(_ mapRect: MKMapRect, zoomScale: MKZoomScale, in context: CGContext) {
        guard let layer else { return }
        let area = mapRect.intersection(overlay.boundingMapRect)
        guard !area.isEmpty else { return }
        let pxPerMapPoint = Double(zoomScale) * Double(contentScaleFactor)
        let w = Int(min((area.size.width * pxPerMapPoint).rounded(.up), Self.maxTilePixels))
        let h = Int(min((area.size.height * pxPerMapPoint).rounded(.up), Self.maxTilePixels))
        guard w > 0, h > 0 else { return }
        let tile = TileGeometry(mapX: area.origin.x, mapY: area.origin.y,
                                mapWidth: area.size.width, mapHeight: area.size.height, width: w, height: h)
        let t0 = ContinuousClock.now
        guard let img = Self.engine.render(layer, tile: tile), let cg = Rasterizer.cgImage(img) else { return }
        let ms = (ContinuousClock.now - t0) / .milliseconds(1)
        Self.log.debug("tile \(w)x\(h) \(Self.engine.usesGPU ? "gpu" : "cpu") \(ms, format: .fixed(precision: 1)) ms")
        #if DEBUG
        print(String(format: "render tile %dx%d %@ %.1f ms", w, h, Self.engine.usesGPU ? "gpu" : "cpu", ms))
        #endif
        context.interpolationQuality = .none  // already at screen resolution
        UIGraphicsPushContext(context)
        UIImage(cgImage: cg).draw(in: rect(for: area))  // UIKit drawing handles the flipped CG origin
        UIGraphicsPopContext()
    }
}
