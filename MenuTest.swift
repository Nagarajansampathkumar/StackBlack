import AppKit
import ApplicationServices

let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
let p = Process()
p.executableURL = URL(fileURLWithPath: CommandLine.arguments[1])
p.environment = ProcessInfo.processInfo.environment.merging(["HB_HOME": folder.path]) { _, b in b }
try p.run()
defer {
  if p.isRunning {
    p.terminate()
    p.waitUntilExit()
  }
}
func attr(_ o: AXUIElement, _ k: String) -> AnyObject? {
  var r: CFTypeRef?
  AXUIElementCopyAttributeValue(o, k as CFString, &r)
  return r
}
func children(_ o: AXUIElement) -> [AXUIElement] { attr(o, "AXChildren") as? [AXUIElement] ?? [] }
Thread.sleep(forTimeInterval: 3)
let app = AXUIElementCreateApplication(p.processIdentifier)
if let menu = attr(app, "AXExtrasMenuBar") {
  let items = children(menu as! AXUIElement)
  print("Extras", items.count)
  if let item = items.first {
    AXUIElementSetMessagingTimeout(item, 0.4)
    AXUIElementPerformAction(item, kAXPressAction as CFString)
    Thread.sleep(forTimeInterval: 0.45)
    for list in children(item) {
      let names = children(list).map { attr($0, "AXTitle") as? String ?? "" }
      print(names)
      AXUIElementPerformAction(list, kAXCancelAction as CFString)
    }
  }
}
print("app active", p.isRunning)
