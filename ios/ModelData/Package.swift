// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "ModelData",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [.library(name: "ModelData", targets: ["ModelData"])],
    targets: [
        .target(name: "ModelData"),
        .testTarget(name: "ModelDataTests", dependencies: ["ModelData"]),
    ]
)
