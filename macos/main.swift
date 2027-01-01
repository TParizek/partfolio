// Partfolio.app: starts the local Partfolio server and shows its page in a window of its own.
// The work is done by the `partfolio` command, which ships inside the app (Contents/Resources/cli).
import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    private let environment = ProcessInfo.processInfo.environment
    private var window: NSWindow!
    private var web: WKWebView!
    private var headline = NSTextField(labelWithString: "Starting Partfolio…")
    private var detail = NSTextField(labelWithString: "")
    private var spinner = NSProgressIndicator()
    private var server: Process?
    private var quitting = false
    private var saved: [WKDownload: URL] = [:]

    private var cli: String? {
        [environment["PARTFOLIO_CLI"], Bundle.main.resourceURL?.appendingPathComponent("cli/partfolio").path, "/opt/homebrew/bin/partfolio"]
            .compactMap { $0 }.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = menu()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 880),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Partfolio"
        window.minSize = NSSize(width: 640, height: 480)
        window.center()
        window.setFrameAutosaveName("Partfolio")
        window.contentView = progressView()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        DispatchQueue.global().async { self.prepareAndServe() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        guard let server, server.isRunning else { return }
        // An interrupt lets the server close its terminal sessions before it exits.
        kill(server.processIdentifier, SIGINT)
        server.waitUntilExit()
    }

    // MARK: Setup and server

    private func prepareAndServe() {
        guard let cli else {
            return fail("Partfolio is incomplete.", "Reinstall with: brew reinstall --cask tparizek/partfolio/partfolio")
        }
        if run(cli, ["needs-setup"]).status == 0 {
            say("Installing the CAD packages", "A large download that happens once. This can take a few minutes.")
            let setup = run(cli, ["setup"]) { line in self.say("Installing the CAD packages", line) }
            // setup ends with a check that also fails when Blender is absent; only the packages matter here.
            if run(cli, ["needs-setup"]).status == 0 {
                return fail("The CAD packages could not be installed.", setup.tail)
            }
        }
        if environment["PARTFOLIO_HOME"] == nil, run(cli, ["list"]).status != 0 {
            say("Creating your workshop folder", "~/Partfolio")
            let created = run(cli, ["init"])
            if created.status != 0 { return fail("The workshop folder could not be created.", created.tail) }
        }
        say("Starting Partfolio…", "")
        let process = Process(), output = Pipe()
        process.executableURL = URL(fileURLWithPath: cli)
        process.arguments = ["serve", "--port", String(freePort())]
        process.environment = childEnvironment()
        process.standardOutput = output
        process.standardError = output
        var log = ""
        output.fileHandleForReading.readabilityHandler = { handle in
            guard let text = String(data: handle.availableData, encoding: .utf8), !text.isEmpty else { return }
            log += text
            if let range = text.range(of: #"http://127\.0\.0\.1:\d+"#, options: .regularExpression), let url = URL(string: String(text[range])) {
                DispatchQueue.main.async { self.show(url) }
            }
        }
        process.terminationHandler = { _ in
            if !self.quitting { self.fail("Partfolio stopped unexpectedly.", String(log.suffix(600))) }
        }
        do { try process.run() } catch { return fail("Partfolio could not be started.", error.localizedDescription) }
        server = process
    }

    private func childEnvironment() -> [String: String] {
        var values = environment
        // Apps started from the Dock have no locale; terminals inside Partfolio need one for Unicode.
        if values["LANG"] == nil { values["LANG"] = "en_US.UTF-8" }
        return values
    }

    private func run(_ path: String, _ arguments: [String], progress: ((String) -> Void)? = nil) -> (status: Int32, tail: String) {
        let process = Process(), output = Pipe()
        process.executableURL = URL(fileURLWithPath: path)
        process.arguments = arguments
        process.environment = childEnvironment()
        process.standardOutput = output
        process.standardError = output
        var text = ""
        do { try process.run() } catch { return (127, error.localizedDescription) }
        while true {
            let data = output.fileHandleForReading.availableData
            if data.isEmpty { break }
            let chunk = String(decoding: data, as: UTF8.self)
            text += chunk
            if let line = chunk.split(whereSeparator: \.isNewline).last(where: { !$0.trimmingCharacters(in: .whitespaces).isEmpty }) {
                progress?(String(line.prefix(90)))
            }
        }
        process.waitUntilExit()
        return (process.terminationStatus, String(text.suffix(600)))
    }

    private func freePort() -> Int {
        let descriptor = socket(AF_INET, SOCK_STREAM, 0)
        defer { close(descriptor) }
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_addr.s_addr = inet_addr("127.0.0.1")
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let bound = withUnsafeMutablePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { pointer -> Bool in
                Darwin.bind(descriptor, pointer, length) == 0 && getsockname(descriptor, pointer, &length) == 0
            }
        }
        return bound ? Int(UInt16(bigEndian: address.sin_port)) : 8766
    }

    // MARK: Views

    private func progressView() -> NSView {
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        headline.font = .systemFont(ofSize: 20, weight: .semibold)
        detail.textColor = .secondaryLabelColor
        detail.lineBreakMode = .byTruncatingMiddle
        detail.alignment = .center
        detail.maximumNumberOfLines = 6
        spinner.style = .spinning
        spinner.startAnimation(nil)
        let stack = NSStackView(views: [icon, headline, detail, spinner])
        stack.orientation = .vertical
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        let view = NSView()
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 112), icon.heightAnchor.constraint(equalToConstant: 112),
            detail.widthAnchor.constraint(lessThanOrEqualToConstant: 560),
            stack.centerXAnchor.constraint(equalTo: view.centerXAnchor), stack.centerYAnchor.constraint(equalTo: view.centerYAnchor),
        ])
        return view
    }

    private func say(_ title: String, _ text: String) {
        DispatchQueue.main.async { self.headline.stringValue = title; self.detail.stringValue = text }
    }

    private func fail(_ title: String, _ text: String) {
        DispatchQueue.main.async {
            if self.window.contentView === self.web { self.window.contentView = self.progressView() }
            self.spinner.stopAnimation(nil)
            self.spinner.isHidden = true
            self.headline.stringValue = title
            self.detail.stringValue = text.trimmingCharacters(in: .whitespacesAndNewlines)
            if self.environment["PARTFOLIO_APP_SELFTEST"] != nil { print("SELFTEST failed: \(title) \(text)"); exit(1) }
        }
    }

    private func show(_ url: URL) {
        guard web == nil else { return }
        web = WKWebView(frame: window.contentView!.bounds, configuration: WKWebViewConfiguration())
        web.uiDelegate = self
        web.navigationDelegate = self
        web.allowsBackForwardNavigationGestures = true
        window.contentView = web
        window.makeFirstResponder(web)
        web.load(URLRequest(url: url))
    }

    private func menu() -> NSMenu {
        func item(_ title: String, _ action: Selector?, _ key: String, _ modifiers: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
            entry.keyEquivalentModifierMask = modifiers
            return entry
        }
        func submenu(_ title: String, _ items: [NSMenuItem]) -> NSMenuItem {
            let holder = NSMenuItem(), menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            holder.submenu = menu
            return holder
        }
        let main = NSMenu()
        main.addItem(submenu("Partfolio", [
            item("About Partfolio", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""), .separator(),
            item("Hide Partfolio", #selector(NSApplication.hide(_:)), "h"), .separator(),
            item("Quit Partfolio", #selector(NSApplication.terminate(_:)), "q"),
        ]))
        // Copy and paste reach the page, and the terminal in it, only through these standard items.
        main.addItem(submenu("Edit", [
            item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "z", [.command, .shift]), .separator(),
            item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a"),
        ]))
        main.addItem(submenu("View", [
            item("Reload", #selector(WKWebView.reload(_:)), "r"), .separator(),
            item("Back", #selector(WKWebView.goBack(_:)), "["), item("Forward", #selector(WKWebView.goForward(_:)), "]"),
        ]))
        let windows = submenu("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), item("Zoom", #selector(NSWindow.performZoom(_:)), ""),
        ])
        main.addItem(windows)
        NSApp.windowsMenu = windows.submenu
        return main
    }

    // MARK: What a browser would do for the page

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.shouldPerformDownload { return decisionHandler(.download) }
        if let url = navigationAction.request.url, let host = url.host, host != "127.0.0.1", navigationAction.navigationType == .linkActivated {
            NSWorkspace.shared.open(url)
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (navigationResponse.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        decisionHandler(disposition.hasPrefix("attachment") || !navigationResponse.canShowMIMEType ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        let name = URL(fileURLWithPath: suggestedFilename)
        var target = folder.appendingPathComponent(suggestedFilename), count = 2
        while FileManager.default.fileExists(atPath: target.path) {
            target = folder.appendingPathComponent("\(name.deletingPathExtension().lastPathComponent) \(count).\(name.pathExtension)")
            count += 1
        }
        saved[download] = target
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let url = saved.removeValue(forKey: download) { NSWorkspace.shared.activateFileViewerSelecting([url]) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        saved[download] = nil
        let alert = NSAlert(error: error)
        alert.beginSheetModal(for: window)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard environment["PARTFOLIO_APP_SELFTEST"] != nil else { return }
        // Used by the build script's check: report what the page can do inside this window, then quit.
        let probe = "JSON.stringify({title: document.title, tools: document.querySelectorAll('.tools button').length, webgl2: !!document.createElement('canvas').getContext('webgl2'), terminal: typeof Terminal, socket: typeof WebSocket})"
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            webView.evaluateJavaScript(probe) { result, error in
                print("SELFTEST \(result ?? error?.localizedDescription ?? "nothing")")
                NSApp.terminate(nil)
            }
        }
    }
}

let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()
