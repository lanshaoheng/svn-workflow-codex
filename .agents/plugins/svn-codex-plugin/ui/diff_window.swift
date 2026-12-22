import AppKit
import CoreGraphics
import WebKit

final class DifferencePanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override func keyDown(with event: NSEvent) {
        if event.keyCode == 53 { close() }
        else { super.keyDown(with: event) }
    }
}

final class BackdropView: NSView {
    weak var panel: NSWindow?
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event: NSEvent) { panel?.makeKeyAndOrderFront(nil) }
}

final class DiffWindow: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var window: NSWindow?
    var backdrop: NSPanel?
    var ownerWindowID: CGWindowID?
    var frameTimer: Timer?
    var ownerPID: pid_t?
    var activationObserver: NSObjectProtocol?
    let file: URL

    init(file: URL) {
        self.file = file
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let view = WKWebView(frame: .zero)
        ownerPID = NSWorkspace.shared.frontmostApplication?.processIdentifier
        let window = DifferencePanel(
            contentRect: NSRect(x: 0, y: 0, width: 1200, height: 780),
            styleMask: [.titled, .closable, .resizable, .nonactivatingPanel],
            backing: .buffered, defer: false)
        window.title = "SVN 文件差异"
        window.isFloatingPanel = true
        window.level = NSWindow.Level(rawValue: NSWindow.Level.floating.rawValue + 2)
        window.hidesOnDeactivate = false
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        window.becomesKeyOnlyIfNeeded = false
        window.minSize = NSSize(width: 600, height: 400)
        window.delegate = self
        window.contentView = view
        let pointer = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { $0.frame.contains(pointer) } ?? NSScreen.main
        if let area = screen?.visibleFrame {
            let width = min(1100, area.width * 0.85)
            let height = min(740, area.height * 0.82)
            window.setFrame(NSRect(x: area.midX - width / 2, y: area.midY - height / 2,
                                   width: width, height: height), display: false)
        } else {
            window.center()
        }
        self.window = window
        view.loadFileURL(file, allowingReadAccessTo: file.deletingLastPathComponent())
        let shade = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                            backing: .buffered, defer: false)
        shade.level = NSWindow.Level(rawValue: NSWindow.Level.floating.rawValue + 1)
        shade.isOpaque = false
        shade.backgroundColor = NSColor.black.withAlphaComponent(0.22)
        shade.hasShadow = false
        shade.hidesOnDeactivate = false
        shade.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        let surface = BackdropView(frame: .zero)
        surface.panel = window
        shade.contentView = surface
        backdrop = shade
        updateBackdrop()
        window.makeKeyAndOrderFront(nil)
        frameTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            self?.updateBackdrop()
        }
        activationObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] notification in
            guard let self = self,
                  let app = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            else { return }
            if app.processIdentifier == self.ownerPID {
                self.updateBackdrop()
                self.window?.makeKeyAndOrderFront(nil)
            } else if app.processIdentifier == ProcessInfo.processInfo.processIdentifier {
                return
            } else {
                self.backdrop?.orderOut(nil)
                self.window?.orderOut(nil)
            }
        }
    }

    func updateBackdrop() {
        guard let pid = ownerPID,
              NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else {
            backdrop?.orderOut(nil)
            return
        }
        guard let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                       kCGNullWindowID) as? [[String: Any]],
              let primary = NSScreen.screens.first else { return }
        let candidates: [(CGWindowID, CGRect)] = windows.compactMap { info in
            guard (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == pid,
                  (info[kCGWindowLayer as String] as? NSNumber)?.intValue == 0,
                  let id = info[kCGWindowNumber as String] as? NSNumber,
                  let bounds = info[kCGWindowBounds as String] as? NSDictionary,
                  let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary),
                  rect.width > 200, rect.height > 150 else { return nil }
            return (id.uint32Value, rect)
        }
        let point = NSEvent.mouseLocation
        let cgPoint = CGPoint(x: point.x, y: primary.frame.maxY - point.y)
        let match = candidates.first { $0.0 == ownerWindowID }
            ?? candidates.first { $0.1.contains(cgPoint) }
            ?? candidates.first
        guard let (id, rect) = match else {
            backdrop?.orderOut(nil)
            return
        }
        ownerWindowID = id
        let frame = NSRect(x: rect.minX, y: primary.frame.maxY - rect.maxY,
                           width: rect.width, height: rect.height)
        if backdrop?.frame != frame { backdrop?.setFrame(frame, display: true) }
        backdrop?.orderFrontRegardless()
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.terminate(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        frameTimer?.invalidate()
        backdrop?.orderOut(nil)
        if let observer = activationObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
        }
        let directory = file.deletingLastPathComponent().standardizedFileURL
        let temporary = FileManager.default.temporaryDirectory.standardizedFileURL
        if file.lastPathComponent == "diff.html" &&
            directory.lastPathComponent.hasPrefix("svn-diff-") &&
            directory.deletingLastPathComponent() == temporary {
            try? FileManager.default.removeItem(at: directory)
        }
    }
}

guard CommandLine.arguments.count == 2 else { exit(1) }
let app = NSApplication.shared
let delegate = DiffWindow(file: URL(fileURLWithPath: CommandLine.arguments[1]))
app.setActivationPolicy(.accessory)
app.delegate = delegate
app.run()
