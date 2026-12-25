// Thermal.app: runs the local print service and shows its web app in a native window.
//
// The service is a child process, so macOS asks for Bluetooth on behalf of Thermal rather than
// Terminal. Closing the window leaves Thermal in the menu bar, ready to print.

import Cocoa
import ServiceManagement
import UniformTypeIdentifiers
import WebKit

let port = 8787
let baseURL = URL(string: "http://127.0.0.1:\(port)")!

// MARK: - The print service

struct Health: Decodable {
    let ok: Bool
    let features: [String]
}

struct APIError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

enum API {
    static func send(_ path: String, body: [String: Any]? = nil) async throws -> Data {
        var request = URLRequest(url: baseURL.appendingPathComponent(path), timeoutInterval: 10)
        if let body {
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"]
            throw APIError(message: detail as? String ?? "Thermal couldn’t do that.")
        }
        return data
    }

    static func object(_ path: String) async -> [String: Any]? {
        guard let data = try? await send(path) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    static func health() async -> Health? {
        guard let data = try? await send("api/health") else { return nil }
        return try? JSONDecoder().decode(Health.self, from: data)
    }
}

@MainActor
final class Service {
    private var process: Process?
    private var stopping = false
    private var quickExits = 0

    static let logURL = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/Thermal.log")

    private static var executable: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Thermal/venv/bin/thermal")
    }

    /// Start the service, or use one that is already running, and wait until it answers.
    func start() async throws {
        if let health = await API.health() {
            guard health.features.contains("queue") else {
                throw APIError(message: "An older Thermal is still running, probably in Terminal. "
                    + "Quit it there, then open Thermal again.")
            }
            return
        }
        try launch()
        for _ in 0..<150 {
            try await Task.sleep(nanoseconds: 200_000_000)
            if await API.health() != nil { return }
        }
        throw APIError(message: "The print service didn’t start. Details are in \(Self.logURL.path).")
    }

    private func launch() throws {
        guard FileManager.default.isExecutableFile(atPath: Self.executable.path) else {
            throw APIError(message: "Part of Thermal is missing. Double-click “Install Thermal” again.")
        }
        FileManager.default.createFile(atPath: Self.logURL.path, contents: nil)
        let log = try FileHandle(forWritingTo: Self.logURL)
        let child = Process()
        child.executableURL = Self.executable
        child.arguments = ["serve", "--port", String(port), "--exit-with-parent"]
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONUNBUFFERED"] = "1"
        child.environment = environment
        child.standardOutput = log
        child.standardError = log
        let started = Date()
        child.terminationHandler = { [weak self] _ in
            Task { @MainActor in self?.ended(after: Date().timeIntervalSince(started)) }
        }
        try child.run()
        process = child
    }

    /// Bring the service back if it crashes, but not in an endless loop.
    private func ended(after seconds: TimeInterval) {
        process = nil
        guard !stopping else { return }
        quickExits = seconds < 20 ? quickExits + 1 : 0
        if quickExits < 3 { try? launch() }
    }

    func stop() {
        stopping = true
        guard let process, process.isRunning else { return }
        process.terminate()
        // Let it release the printer, but never hold up quitting: --exit-with-parent is the backstop.
        // (waitUntilExit can hang here, because it runs the main loop while the app is ending.)
        let deadline = Date().addingTimeInterval(4)
        while process.isRunning, Date() < deadline { usleep(50_000) }
    }
}

// MARK: - The app

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private let service = Service()
    private var window: NSWindow?
    private var webView: WKWebView?
    private var statusItem: NSStatusItem!
    private let statusLine = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    private let loginItem = NSMenuItem(
        title: "Open at Login", action: #selector(toggleLogin), keyEquivalent: "")
    private var startup: Task<Void, Error>!

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMainMenu()
        buildStatusItem()
        NSApp.servicesProvider = self

        let event = NSAppleEventManager.shared().currentAppleEvent
        let openedAtLogin = event?.eventID == kAEOpenApplication
            && event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem

        startup = Task { try await service.start() }
        if openedAtLogin {
            NSApp.setActivationPolicy(.accessory)
        } else {
            showWindow(nil)
        }
    }

    func applicationWillTerminate(_ notification: Notification) { service.stop() }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        showWindow(nil)
        return true
    }

    // MARK: Window

    @objc func showWindow(_ sender: Any?) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        if let window {
            window.makeKeyAndOrderFront(nil)
            return
        }

        let configuration = WKWebViewConfiguration()
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.underPageBackgroundColor = .windowBackgroundColor
        view.setValue(false, forKey: "drawsBackground")

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1080, height: 820),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false)
        window.title = "Thermal"
        window.titlebarAppearsTransparent = true
        window.contentView = view
        window.contentMinSize = NSSize(width: 380, height: 560)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("Main")
        window.makeKeyAndOrderFront(nil)
        self.window = window
        webView = view
        loadPage()
    }

    private func loadPage() {
        Task {
            do {
                try await startup.value
                webView?.load(URLRequest(url: baseURL))
            } catch {
                report("Thermal Couldn’t Start", error)
            }
        }
    }

    func windowWillClose(_ notification: Notification) {
        // Leave the Dock but stay in the menu bar.
        NSApp.setActivationPolicy(.accessory)
    }

    @objc private func reload(_ sender: Any?) { loadPage() }

    private func report(_ title: String, _ error: Error) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = error.localizedDescription
        alert.runModal()
    }

    // MARK: Menu bar

    private func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = NSImage(
            systemSymbolName: "printer.fill", accessibilityDescription: "Thermal")
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Open Thermal", action: #selector(showWindow), keyEquivalent: "")
        menu.addItem(withTitle: "Print Clipboard", action: #selector(printClipboard), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(loginItem)
        menu.addItem(
            withTitle: "Quit Thermal", action: #selector(NSApplication.terminate), keyEquivalent: "")
        statusItem.menu = menu
    }

    func menuWillOpen(_ menu: NSMenu) {
        loginItem.state = SMAppService.mainApp.status == .enabled ? .on : .off
        Task { statusLine.title = await Self.statusText() }
    }

    private static func statusText() async -> String {
        guard let status = await API.object("api/status") else { return "Thermal isn’t running" }
        let items = (await API.object("api/queue"))?["items"] as? [[String: Any]] ?? []
        let states = items.compactMap { $0["state"] as? String }
        if states.contains("printing") { return "Printing…" }
        let waiting = states.filter { $0 == "waiting" }.count
        if waiting > 0 { return waiting == 1 ? "1 print waiting" : "\(waiting) prints waiting" }
        guard status["connected"] as? Bool == true else { return "Printer asleep or not connected" }
        if let battery = status["battery"] as? Int { return "Printer ready · \(battery)%" }
        return "Printer ready"
    }

    @objc private func toggleLogin(_ sender: Any?) {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            report("Couldn’t Change Open at Login", error)
        }
    }

    // MARK: Printing from other apps

    private func enqueue(_ content: [String: Any]) {
        Task {
            do {
                try await startup.value
                var body = content
                body["saved_style"] = true
                _ = try await API.send("api/queue", body: body)
            } catch {
                report("Couldn’t Print", error)
            }
        }
    }

    private func printText(_ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        guard trimmed.count <= 8000 else {
            report("Couldn’t Print", APIError(message: "That’s too long. Thermal prints up to 8,000 characters at a time."))
            return
        }
        enqueue(["message": trimmed])
    }

    private func printImage(_ image: NSImage) {
        // Shrink to what the printer can show, on white so transparency does not turn black.
        guard let source = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return }
        let scale = min(1, 1200 / CGFloat(source.width))
        let width = max(1, Int(CGFloat(source.width) * scale))
        let height = max(1, Int(CGFloat(source.height) * scale))
        guard let context = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { return }
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        context.setFillColor(.white)
        context.fill(frame)
        context.interpolationQuality = .high
        context.draw(source, in: frame)
        guard let small = context.makeImage(),
            let jpeg = NSBitmapImageRep(cgImage: small)
                .representation(using: .jpeg, properties: [.compressionFactor: 0.9])
        else { return }
        enqueue(["image_base64": jpeg.base64EncodedString()])
    }

    private func printContents(of pasteboard: NSPasteboard) -> Bool {
        if let text = pasteboard.string(forType: .string), !text.isEmpty {
            printText(text)
        } else if let image = NSImage(pasteboard: pasteboard) {
            printImage(image)
        } else {
            return false
        }
        return true
    }

    @objc private func printClipboard(_ sender: Any?) {
        if !printContents(of: .general) {
            report("Nothing to Print", APIError(message: "Copy some text or a picture first."))
        }
    }

    /// Services menu: select text in any app, then Services > Print with Thermal.
    @objc func printService(
        _ pasteboard: NSPasteboard, userData: String, error: AutoreleasingUnsafeMutablePointer<NSString>
    ) {
        if !printContents(of: pasteboard) { error.pointee = "There is nothing to print." }
    }

    /// Files dropped on the Dock icon or opened with Thermal.
    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls where url.isFileURL {
            if let image = NSImage(contentsOf: url) {
                printImage(image)
            } else if let text = try? String(contentsOf: url, encoding: .utf8) {
                printText(text)
            } else {
                report("Couldn’t Print", APIError(message: "\(url.lastPathComponent) isn’t a picture or a text file."))
            }
        }
    }

    // MARK: Main menu, which also makes the keyboard shortcuts work

    private func buildMainMenu() {
        let main = NSMenu()
        func add(_ title: String, _ items: [NSMenuItem]) -> NSMenu {
            let menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            let holder = NSMenuItem()
            holder.submenu = menu
            main.addItem(holder)
            return menu
        }
        func item(_ title: String, _ action: Selector?, _ key: String = "") -> NSMenuItem {
            NSMenuItem(title: title, action: action, keyEquivalent: key)
        }
        let redo = item("Redo", Selector(("redo:")), "Z")
        let services = item("Services", nil)
        services.submenu = NSMenu(title: "Services")
        NSApp.servicesMenu = services.submenu
        _ = add("Thermal", [
            item("About Thermal", #selector(NSApplication.orderFrontStandardAboutPanel(_:))),
            .separator(), services, .separator(),
            item("Hide Thermal", #selector(NSApplication.hide), "h"),
            item("Quit Thermal", #selector(NSApplication.terminate), "q"),
        ])
        _ = add("File", [
            item("Open Window", #selector(showWindow), "0"),
            item("Print Clipboard", #selector(printClipboard)),
            item("Close Window", #selector(NSWindow.performClose), "w"),
        ])
        _ = add("Edit", [
            item("Undo", Selector(("undo:")), "z"), redo, .separator(),
            item("Cut", #selector(NSText.cut), "x"),
            item("Copy", #selector(NSText.copy), "c"),
            item("Paste", #selector(NSText.paste), "v"),
            item("Select All", #selector(NSText.selectAll), "a"),
        ])
        _ = add("View", [item("Reload", #selector(reload), "r")])
        NSApp.windowsMenu = add("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize), "m"),
            item("Zoom", #selector(NSWindow.performZoom)),
        ])
        NSApp.mainMenu = main
    }
}

// MARK: - Web view

extension AppDelegate: WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    func webView(
        _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        if action.shouldPerformDownload {
            decisionHandler(.download)
        } else if let url = action.request.url, let host = url.host, host != baseURL.host {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(
        _ download: WKDownload, decideDestinationUsing response: URLResponse,
        suggestedFilename: String, completionHandler: @escaping (URL?) -> Void
    ) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        // The panel has already asked about replacing an existing file.
        guard panel.runModal() == .OK, let url = panel.url else { return completionHandler(nil) }
        try? FileManager.default.removeItem(at: url)
        completionHandler(url)
    }

    func webView(
        _ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        completionHandler(panel.runModal() == .OK ? panel.urls : nil)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }
}

@main
enum Main {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
