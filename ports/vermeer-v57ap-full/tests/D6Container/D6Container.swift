// A local, no-account installation test. Writes only its own sandbox marker.
// Each process runs exactly one transaction, even after a background/foreground cycle.
import Foundation
import SwiftUI

// This identity lives in the compiled code, independently of Info.plist.
// A bundle-only version update must not satisfy the upgrade test.
private enum Executable {
#if D6_RELEASE_2
    static let build = 2
    static let identity = "K70-D6-Executable-Release-2"
#else
    static let build = 1
    static let identity = "K70-D6-Executable-Release-1"
#endif
}

private struct Marker: Codable, Equatable {
    let installation: UUID
    let launches: Int
    let firstBuild: Int
    let latestBuild: Int
}

private struct Foreground: Codable, Equatable {
    let marker: Marker
    let executable: String
    let previousBuild: Int?
    let pid: Int32
    let active: Bool
    let launchRequest: UUID?
}

private struct Check {
    let build: Int
    let count: Int
    let previous: Int?
    let preserved: Bool
    let readBack: Bool
    let error: String?
    let marker: Marker?

    func confirmForeground() throws {
        guard readBack, let marker else { throw CocoaError(.fileReadCorruptFile) }
        let folder = try FileManager.default.url(for: .applicationSupportDirectory,
                        in: .userDomainMask, appropriateFor: nil, create: false)
        let current = try JSONDecoder().decode(Marker.self, from: Data(contentsOf:
            folder.appendingPathComponent("D6ContainerVerification.json")))
        guard current == marker else { throw CocoaError(.fileReadCorruptFile) }
        // A receipt from a different process must not confirm a new launch,
        // even if a PID is reused. Manual launches do not have a host request.
        let proc = ProcessInfo.processInfo
        let request = proc.environment["K70_D6_FOREGROUND_REQUEST"].flatMap(UUID.init(uuidString:))
        let result = Foreground(marker: marker, executable: Executable.identity, previousBuild: previous,
                                pid: proc.processIdentifier, active: true, launchRequest: request)
        let url = folder.appendingPathComponent("D6Foreground.json")
        try JSONEncoder().encode(result).write(to: url, options: [.atomic, .completeFileProtection])
        let read = try JSONDecoder().decode(Foreground.self, from: Data(contentsOf: url))
        guard read == result else { throw CocoaError(.fileReadCorruptFile) }
    }

    static func run() -> Check {
        let build = Int(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "") ?? 0
        do {
            guard build == Executable.build else { throw CocoaError(.fileReadCorruptFile) }
            let fm = FileManager.default
            let folder = try fm.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                    appropriateFor: nil, create: true)
            let marker = folder.appendingPathComponent("D6ContainerVerification.json")
            var previous: Marker?
            if fm.fileExists(atPath: marker.path) {
                let info = try marker.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
                guard info.isRegularFile == true, info.isSymbolicLink != true,
                      (info.fileSize ?? Int.max) < 2048 else { throw CocoaError(.fileReadCorruptFile) }
                previous = try JSONDecoder().decode(Marker.self, from: Data(contentsOf: marker))
            }
            guard build > 0, (previous?.launches ?? 0) >= 0, (previous?.launches ?? 0) < 1_000_000,
                  (previous?.latestBuild ?? 0) <= build,
                  (previous?.firstBuild ?? build) > 0,
                  (previous?.firstBuild ?? build) <= (previous?.latestBuild ?? build),
                  (previous?.launches ?? 1) > 0
            else { throw CocoaError(.fileReadCorruptFile) }
            let value = Marker(installation: previous?.installation ?? UUID(),
                               launches: (previous?.launches ?? 0) + 1,
                               firstBuild: previous?.firstBuild ?? build, latestBuild: build)
            let data = try JSONEncoder().encode(value)
            try data.write(to: marker, options: [.atomic, .completeFileProtection])
            let stored = try JSONDecoder().decode(Marker.self, from: Data(contentsOf: marker))
            guard stored == value else { throw CocoaError(.fileReadCorruptFile) }
            return Check(build: build, count: stored.launches, previous: previous?.latestBuild,
                         preserved: previous != nil && stored.firstBuild < build, readBack: true,
                         error: nil, marker: stored)
        } catch {
            let e = error as NSError
            return Check(build: build, count: 0, previous: nil, preserved: false, readBack: false,
                         error: e.domain + " " + String(e.code), marker: nil)
        }
    }
}

@main
struct D6Container: App {
    private static let result = Check.run()
    @Environment(\.scenePhase) private var phase
    @State private var confirmed = false
    @State private var foregroundError: String?
    var body: some Scene {
        WindowGroup {
            let test = Self.result
            NavigationStack {
                List {
                    Section("本次启动") {
                        LabeledContent("构建号", value: String(test.build))
                        LabeledContent("程序内版本", value: String(Executable.build))
                        LabeledContent("容器写入及回读", value: test.readBack ? "通过" : "失败")
                        LabeledContent("前台记录回读", value: confirmed ? "通过" : "待验证")
                        if let error = test.error { Text(error).foregroundStyle(.red) }
                        if let error = foregroundError { Text(error).foregroundStyle(.red) }
                    }
                    if test.readBack {
                        Section("跨进程记录") {
                            LabeledContent("累计进程启动", value: String(test.count))
                            LabeledContent("上次构建号", value: test.previous.map(String.init) ?? "无记录")
                            LabeledContent("旧版本数据保留", value: test.preserved ? "已读回" : "未验证")
                        }
                    }
                    Section {
                        Text("首次安装后打开，完全退出再重开，最后安装较高构建号的版本。只有实际读到旧版本记录才确认升级保留。")
                    }
                }
                .navigationTitle("K70 安装测试")
                .task(id: phase) {
                    guard phase == .active, test.readBack, !confirmed else { return }
                    do {
                        try await Task.sleep(nanoseconds: 1_000_000_000)
                        try Task.checkCancellation()
                        guard phase == .active else { return }
                        try test.confirmForeground()
                        confirmed = true
                        foregroundError = nil
                    } catch is CancellationError {
                        return
                    } catch {
                        let e = error as NSError
                        foregroundError = e.domain + " " + String(e.code)
                    }
                }
            }
        }
    }
}
