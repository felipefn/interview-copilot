import AppKit
import AVFoundation

let input = URL(fileURLWithPath: CommandLine.arguments[1])
let player = try AVAudioPlayer(contentsOf: input)
player.numberOfLoops = -1
player.volume = Float(CommandLine.arguments[2]) ?? 1
let application = NSApplication.shared
application.setActivationPolicy(.regular)
precondition(player.play())
application.run()
