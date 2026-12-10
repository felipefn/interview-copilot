// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "InterviewCopilot",
    platforms: [.macOS(.v26)],
    products: [.executable(name: "InterviewCopilot", targets: ["InterviewCopilot"])],
    targets: [
        .target(name: "InterviewCopilotCore"),
        .executableTarget(name: "InterviewCopilot", dependencies: ["InterviewCopilotCore"]),
        .testTarget(name: "InterviewCopilotCoreTests", dependencies: ["InterviewCopilotCore"]),
    ]
)
