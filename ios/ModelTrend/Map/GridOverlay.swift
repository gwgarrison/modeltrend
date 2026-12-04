import MapKit
import ModelData
import UIKit

/// Covers a spec grid's cell-edge box. The image drawn into it is already resampled to
/// Mercator rows (Rasterizer), so stretching it over this rect is geometrically correct.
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

/// MapKit calls `draw` on background threads, so the image is guarded by a lock.
final class GridOverlayRenderer: MKOverlayRenderer, @unchecked Sendable {
    private let lock = NSLock()
    private var _image: CGImage?

    var image: CGImage? {
        get { lock.withLock { _image } }
        set {
            lock.withLock { _image = newValue }
            setNeedsDisplay()
        }
    }

    override func draw(_ mapRect: MKMapRect, zoomScale: MKZoomScale, in context: CGContext) {
        guard let img = image else { return }
        let rect = self.rect(for: overlay.boundingMapRect)
        context.interpolationQuality = .none  // show grid cells as they are
        UIGraphicsPushContext(context)
        UIImage(cgImage: img).draw(in: rect)  // UIKit drawing handles the flipped CG origin
        UIGraphicsPopContext()
    }
}
