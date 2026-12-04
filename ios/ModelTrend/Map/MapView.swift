import MapKit
import ModelData
import SwiftUI

/// MKMapView wrapper: SwiftUI's `Map` can't host a custom overlay renderer.
struct MapView: UIViewRepresentable {
    var layer: MapLayer?
    var point: CLLocationCoordinate2D
    @Environment(\.colorScheme) private var colorScheme
    var onLongPress: (CLLocationCoordinate2D) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onLongPress: onLongPress) }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        map.delegate = context.coordinator
        map.showsUserLocation = !UserDefaults.standard.bool(forKey: "skipLocation")  // dev hook
        map.pointOfInterestFilter = .excludingAll
        map.preferredConfiguration = MKStandardMapConfiguration(emphasisStyle: .muted)
        var region = MKCoordinateRegion(center: .init(latitude: 38.5, longitude: -96),
                                        span: .init(latitudeDelta: 30, longitudeDelta: 60))
        // Dev hook for screenshots: `-initialRegion lat,lon,spanDegrees`
        if let r = UserDefaults.standard.string(forKey: "initialRegion")?.split(separator: ",").compactMap({ Double($0) }),
           r.count == 3 {
            region = MKCoordinateRegion(center: .init(latitude: r[0], longitude: r[1]),
                                        span: .init(latitudeDelta: r[2], longitudeDelta: r[2]))
        }
        map.setRegion(region, animated: false)
        let press = UILongPressGestureRecognizer(target: context.coordinator,
                                                 action: #selector(Coordinator.longPress(_:)))
        map.addGestureRecognizer(press)
        map.addAnnotation(context.coordinator.pin)
        return map
    }

    func updateUIView(_ map: MKMapView, context: Context) {
        let c = context.coordinator
        c.onLongPress = onLongPress
        c.pin.coordinate = point
        if let def = layer?.def, c.overlay?.def != def {
            if let old = c.overlay { map.removeOverlay(old) }
            let o = GridOverlay(def: def)
            c.overlay = o
            c.renderer = nil
            map.addOverlay(o, level: .aboveRoads)
        }
        // Colors blended over a dark basemap look muddy at the same opacity: a bit stronger there.
        c.alpha = CGFloat(min((layer?.alpha ?? 0.85) + (colorScheme == .dark ? 0.1 : 0), 1))
        c.renderer?.alpha = c.alpha
        c.layer = layer
        c.renderer?.layer = layer
    }

    @MainActor
    final class Coordinator: NSObject, MKMapViewDelegate {
        var onLongPress: (CLLocationCoordinate2D) -> Void
        var overlay: GridOverlay?
        var renderer: GridOverlayRenderer?
        var layer: MapLayer?
        var alpha: CGFloat = 0.85
        let pin = MKPointAnnotation()

        init(onLongPress: @escaping (CLLocationCoordinate2D) -> Void) {
            self.onLongPress = onLongPress
        }

        func mapView(_ mapView: MKMapView, rendererFor overlay: any MKOverlay) -> MKOverlayRenderer {
            let r = GridOverlayRenderer(overlay: overlay)
            r.alpha = alpha
            r.layer = layer
            renderer = r
            return r
        }

        @objc func longPress(_ g: UILongPressGestureRecognizer) {
            guard g.state == .began, let map = g.view as? MKMapView else { return }
            onLongPress(map.convert(g.location(in: map), toCoordinateFrom: map))
        }
    }
}
