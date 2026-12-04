import Foundation
@preconcurrency import Metal

/// Colors raw grids on the GPU, one map tile per call. The kernel mirrors `CPUTileRenderer`
/// (sampling, affine units, change subtraction, `ColorScale.color`) step for step; the
/// parity tests hold the two together.
///
/// Thread-safe: MapKit draws tiles on several background threads at once. Each call gets
/// its own command buffer and output buffer; textures are read-only after upload.
public final class MetalTileRenderer: @unchecked Sendable {
    public let device: MTLDevice
    private let queue: MTLCommandQueue
    private let pipeline: MTLComputePipelineState

    /// Nil when the device has no Metal support (the caller falls back to the CPU).
    public init?() {
        guard let device = MTLCreateSystemDefaultDevice(), let queue = device.makeCommandQueue() else { return nil }
        let options = MTLCompileOptions()
        options.mathMode = .safe  // keep NaN checks and IEEE behaviour (fast math may drop isnan)
        do {
            let lib = try device.makeLibrary(source: Self.source, options: options)
            guard let fn = lib.makeFunction(name: "colorTile") else { return nil }
            pipeline = try device.makeComputePipelineState(function: fn)
        } catch {
            assertionFailure("Metal shader failed to compile: \(error)")
            return nil
        }
        self.device = device
        self.queue = queue
    }

    /// Uploads a grid as an r32Float texture (row 0 = north, as in the spec).
    public func makeTexture(_ grid: Grid) -> MTLTexture? {
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .r32Float, width: grid.def.nx,
                                                         height: grid.def.ny, mipmapped: false)
        d.usage = .shaderRead
        d.storageMode = .shared
        guard let t = device.makeTexture(descriptor: d) else { return nil }
        grid.values.withUnsafeBytes { raw in
            t.replace(region: MTLRegionMake2D(0, 0, grid.def.nx, grid.def.ny), mipmapLevel: 0,
                      withBytes: raw.baseAddress!, bytesPerRow: grid.def.nx * 4)
        }
        return t
    }

    /// Must match `struct Uniforms` in the shader: 4-byte fields only, same order.
    private struct Uniforms {
        var west: Float, northY: Float, dLon: Float, dY: Float
        var lonMin: Float, latMax: Float, dlon: Float, dlat: Float
        var nx: Int32, ny: Int32, width: UInt32, height: UInt32
        var a: Float, b: Float, change: Int32, smooth: Int32
        var nstops: Int32, stepped: Int32, transparentBelow: Int32, pad: Int32
    }

    public func render(a: MTLTexture, b: MTLTexture?, def: GridDef, params: RenderParams,
                       scale: ColorScale, tile: TileGeometry) -> Rasterizer.Image? {
        let change = params.mode == .change
        if change, b == nil { return nil }
        let stops = scale.packedStops
        guard !stops.values.isEmpty, tile.width > 0, tile.height > 0 else { return nil }
        var u = Uniforms(west: 0, northY: 0, dLon: 0, dY: 0, lonMin: 0, latMax: 0, dlon: 0, dlat: 0,
                         nx: 0, ny: 0, width: 0, height: 0, a: 0, b: 0, change: 0, smooth: 0,
                         nstops: 0, stepped: 0, transparentBelow: 0, pad: 0)
        u.west = Float(tile.west); u.northY = Float(tile.northY)
        u.dLon = Float(tile.dLon); u.dY = Float(tile.dY)
        u.lonMin = Float(def.lonMin); u.latMax = Float(def.latMax)
        u.dlon = Float(def.dlon); u.dlat = Float(def.dlat)
        u.nx = Int32(def.nx); u.ny = Int32(def.ny)
        u.width = UInt32(tile.width); u.height = UInt32(tile.height)
        u.a = params.affine.scale; u.b = params.affine.offset
        u.change = change ? 1 : 0
        u.smooth = params.smooth ? 1 : 0
        u.nstops = Int32(stops.values.count)
        u.stepped = scale.stepped ? 1 : 0
        u.transparentBelow = scale.transparentBelow ? 1 : 0
        let bytes = tile.width * tile.height * 4
        guard let out = device.makeBuffer(length: bytes, options: .storageModeShared),
              let cmd = queue.makeCommandBuffer(), let enc = cmd.makeComputeCommandEncoder() else { return nil }
        enc.setComputePipelineState(pipeline)
        enc.setTexture(a, index: 0)
        enc.setTexture(b ?? a, index: 1)
        enc.setBytes(&u, length: MemoryLayout<Uniforms>.stride, index: 0)
        stops.values.withUnsafeBytes { enc.setBytes($0.baseAddress!, length: $0.count, index: 1) }
        stops.colors.withUnsafeBytes { enc.setBytes($0.baseAddress!, length: $0.count, index: 2) }
        enc.setBuffer(out, offset: 0, index: 3)
        let tg = MTLSize(width: 16, height: 16, depth: 1)
        enc.dispatchThreads(MTLSize(width: tile.width, height: tile.height, depth: 1), threadsPerThreadgroup: tg)
        enc.endEncoding()
        cmd.commit()
        cmd.waitUntilCompleted()
        guard cmd.status == .completed else { return nil }
        let rgba = [UInt8](UnsafeRawBufferPointer(start: out.contents(), count: bytes))
        return Rasterizer.Image(width: tile.width, height: tile.height, rgba: rgba)
    }

    static let source = """
    #include <metal_stdlib>
    using namespace metal;

    struct Uniforms {
        float west, northY, dLon, dY;
        float lonMin, latMax, dlon, dlat;
        int nx, ny; uint width, height;
        float a, b; int change, smooth;
        int nstops, stepped, transparentBelow, pad;
    };

    constant float kNaN = as_type<float>(0x7fc00000u);

    // GridSampling.nearest / GridSampling.bilinear
    static float sampleGrid(texture2d<float, access::read> t, constant Uniforms& u, float fx, float fy) {
        if (fx < -0.5f || fy < -0.5f || fx >= float(u.nx) - 0.5f || fy >= float(u.ny) - 0.5f) return kNaN;
        if (u.smooth == 0) {
            return t.read(uint2(uint(floor(fx + 0.5f)), uint(floor(fy + 0.5f)))).r;
        }
        fx = clamp(fx, 0.0f, float(u.nx - 1));
        fy = clamp(fy, 0.0f, float(u.ny - 1));
        int i0 = min(int(fx), u.nx - 2), j0 = min(int(fy), u.ny - 2);
        float wx = fx - float(i0), wy = fy - float(j0);
        float w[4] = {(1 - wx) * (1 - wy), wx * (1 - wy), (1 - wx) * wy, wx * wy};
        int2 c[4] = {int2(i0, j0), int2(i0 + 1, j0), int2(i0, j0 + 1), int2(i0 + 1, j0 + 1)};
        float acc = 0;
        for (int k = 0; k < 4; k++) {
            if (w[k] > 0) {
                float v = t.read(uint2(c[k])).r;
                if (isnan(v)) return kNaN;
                acc += w[k] * v;
            }
        }
        return acc;
    }

    static uchar4 premultiply(uchar4 c) {
        if (c.a == 255) return c;
        uint a = c.a;
        return uchar4(uchar(uint(c.r) * a / 255), uchar(uint(c.g) * a / 255), uchar(uint(c.b) * a / 255), c.a);
    }

    // ColorScale.color
    static uchar4 colorFor(float v, constant Uniforms& u, constant float* sv, constant uchar4* sc) {
        int n = u.nstops;
        if (isnan(v)) return uchar4(0);
        if (v < sv[0]) return u.transparentBelow != 0 ? uchar4(0) : premultiply(sc[0]);
        if (v >= sv[n - 1]) return premultiply(sc[n - 1]);
        int lo = 0, hi = n - 1;
        while (hi - lo > 1) {
            int mid = (lo + hi) / 2;
            if (sv[mid] <= v) lo = mid; else hi = mid;
        }
        if (u.stepped != 0) return premultiply(sc[lo]);
        float t = (v - sv[lo]) / (sv[hi] - sv[lo]);
        float4 x = float4(sc[lo]), y = float4(sc[hi]);
        return premultiply(uchar4(round(x + (y - x) * t)));
    }

    kernel void colorTile(texture2d<float, access::read> ta [[texture(0)]],
                          texture2d<float, access::read> tb [[texture(1)]],
                          constant Uniforms& u [[buffer(0)]],
                          constant float* stopValues [[buffer(1)]],
                          constant uchar4* stopColors [[buffer(2)]],
                          device uchar4* out [[buffer(3)]],
                          uint2 gid [[thread_position_in_grid]]) {
        if (gid.x >= u.width || gid.y >= u.height) return;
        float lon = u.west + (float(gid.x) + 0.5f) * u.dLon;
        float lat = (2.0f * atan(exp(u.northY - (float(gid.y) + 0.5f) * u.dY)) - M_PI_F / 2.0f) * 180.0f / M_PI_F;
        float fx = (lon - u.lonMin) / u.dlon;
        float fy = (u.latMax - lat) / u.dlat;
        float va = sampleGrid(ta, u, fx, fy);
        float v = u.change != 0 ? u.a * (va - sampleGrid(tb, u, fx, fy)) : va * u.a + u.b;
        out[gid.y * u.width + gid.x] = colorFor(v, u, stopValues, stopColors);
    }
    """
}

/// Draws `MapLayer`s into tiles: Metal when available (textures cached by grid id),
/// otherwise `CPUTileRenderer`.
public final class LayerRenderer: @unchecked Sendable {
    private let metal: MetalTileRenderer?
    private let lock = NSLock()
    private var textures: [String: MTLTexture] = [:]
    private var order: [String] = []
    private let capacity: Int

    public var usesGPU: Bool { metal != nil }

    public init(preferGPU: Bool = true, textureCapacity: Int = 12) {
        metal = preferGPU ? MetalTileRenderer() : nil
        capacity = textureCapacity
    }

    public func render(_ layer: MapLayer, tile: TileGeometry) -> Rasterizer.Image? {
        guard let metal else { return CPUTileRenderer.render(layer, tile: tile) }
        guard let a = texture(layer.a, metal) else { return nil }
        let b = layer.b.flatMap { texture($0, metal) }
        return metal.render(a: a, b: b, def: layer.def, params: layer.params, scale: layer.scale, tile: tile)
    }

    private func texture(_ g: LayerGrid, _ metal: MetalTileRenderer) -> MTLTexture? {
        lock.lock()
        defer { lock.unlock() }
        if let t = textures[g.id] {
            order.removeAll { $0 == g.id }
            order.append(g.id)
            return t
        }
        guard let t = metal.makeTexture(g.grid) else { return nil }
        textures[g.id] = t
        order.append(g.id)
        while order.count > capacity { textures.removeValue(forKey: order.removeFirst()) }
        return t
    }
}
