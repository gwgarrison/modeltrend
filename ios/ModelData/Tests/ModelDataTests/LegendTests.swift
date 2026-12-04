import Foundation
import Testing
@testable import ModelData

@Suite struct LegendTests {
    static let fields = [FieldID.apcp, FieldID.snow10, FieldID.t2m, FieldID.refc, FieldID.gust, FieldID.z500]

    @Test(arguments: fields) func forecastTicksAreOrderedAndInside(_ f: String) {
        let l = LegendLayout.make(display: .of(f), change: false)
        let pos = l.ticks.map(\.position)
        #expect(!pos.isEmpty && pos == pos.sorted() && Set(pos).count == pos.count)
        #expect(pos.allSatisfy { $0 >= 0 && $0 <= 1 })
        #expect(l.caption == FieldDisplay.of(f).unitName)
        #expect(l.segments.isEmpty != l.gradient.isEmpty)
    }

    @Test func steppedTicksSitOnBinBoundaries() {
        let l = LegendLayout.make(display: .of(FieldID.apcp), change: false)
        let n = Double(ColorScale.precip.stops.count)  // 15 bins
        #expect(l.segments.count == 15)
        // 0.1″ is stop 1, 1″ is stop 5, 10″ is the last stop (left edge of the top bin)
        #expect(l.ticks.first == .init(position: 1 / n, label: "0.1"))
        #expect(l.ticks.first { $0.label == "1" }?.position == 5 / n)
        #expect(l.ticks.last == .init(position: 14 / n, label: "10"))
    }

    @Test func changeTicksAreSymmetricWithZeroInTheMiddle() {
        let l = LegendLayout.make(display: .of(FieldID.apcp), change: true)
        #expect(l.ticks.map(\.label) == ["−1", "−0.5", "0", "+0.5", "+1"])
        #expect(abs(l.ticks[2].position - 0.5) < 1e-9)
        for k in 0..<2 { #expect(abs(l.ticks[k].position + l.ticks[4 - k].position - 1) < 1e-9) }
        #expect(l.caption == "blue = newer run wetter")
        #expect(LegendLayout.make(display: .of(FieldID.t2m), change: true).caption == "red = newer run higher")
    }

    @Test func freezingLineIsAHardEdge() {
        let t = ColorScale.temperature
        let below = t.color(31.99), at = t.color(32), above = t.color(32.5)
        #expect(below.2 > below.1)            // blue side: blue > green
        #expect(at.1 > at.2 && at == (0x9a, 0xd9, 0xa0, 255))  // green from exactly 32
        #expect(above.1 > above.2)
        // gradient has two stops at the same position -> hard edge in the legend
        let g = LegendLayout.make(display: .of(FieldID.t2m), change: false).gradient
        #expect(g.indices.dropFirst().contains { g[$0].position == g[$0 - 1].position })
    }
}
