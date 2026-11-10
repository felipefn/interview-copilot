// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "swift-capture",
    platforms: [
        .macOS(.v13)
    ],
    targets: [
        .executableTarget(
            name: "swift-capture",
            path: "Sources/swift-capture"
        )
    ]
)
