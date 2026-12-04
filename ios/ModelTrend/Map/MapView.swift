import MapKit
import ModelData
import SwiftUI

/// MKMapView wrapper: SwiftUI's `Map` can't host a custom overlay renderer.
struct MapView: UIViewRepresentable {
    var image: CGImage?
    var def: GridDef?
    var point: CLLocationCoordinate2D
    var onLongPress: (CLLocationCoordinate2D) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onLongPress: onLongPress) }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        map.delegate = context.coordinator
        map.showsUserLocation = true
        map.pointOfInterestFilter = .excludingAll
        map.preferredConfiguration = MKStandardMapConfiguration(emphasisStyle: .muted)
        map.setRegion(MKCoordinateRegion(center: .init(latitude: 38.5, longitude: -96),
                                         span: .init(latitudeDelta: 30, longitudeDelta: 60)), animated: false)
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
        if let def, c.overlay?.def != def {
            if let old = c.overlay { map.removeOverlay(old) }
            let o = GridOverlay(def: def)
            c.overlay = o
            c.renderer = nil
            map.addOverlay(o, level: .aboveRoads)
        }
        c.image = image
        c.renderer?.image = image
    }

    @MainActor
    final class Coordinator: NSObject, MKMapViewDelegate {
        var onLongPress: (CLLocationCoordinate2D) -> Void
        var overlay: GridOverlay?
        var renderer: GridOverlayRenderer?
        var image: CGImage?
        let pin = MKPointAnnotation()

        init(onLongPress: @escaping (CLLocationCoordinate2D) -> Void) {
            self.onLongPress = onLongPress
        }

        func mapView(_ mapView: MKMapView, rendererFor overlay: any MKOverlay) -> MKOverlayRenderer {
            let r = GridOverlayRenderer(overlay: overlay)
            r.alpha = 0.8
            r.image = image
            renderer = r
            return r
        }

        @objc func longPress(_ g: UILongPressGestureRecognizer) {
            guard g.state == .began, let map = g.view as? MKMapView else { return }
            onLongPress(map.convert(g.location(in: map), toCoordinateFrom: map))
        }
    }
}
