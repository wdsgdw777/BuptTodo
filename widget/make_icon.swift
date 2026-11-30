// 生成应用图标：蓝色圆角底 + 白色清单线条
// 用法: swift make_icon.swift <输出iconset目录>

import AppKit

let outDir = CommandLine.arguments.count > 1
    ? CommandLine.arguments[1]
    : "AppIcon.iconset"

try? FileManager.default.createDirectory(atPath: outDir,
                                         withIntermediateDirectories: true)

func draw(size s: CGFloat) -> NSImage {
    let img = NSImage(size: NSSize(width: s, height: s))
    img.lockFocus()
    defer { img.unlockFocus() }

    // 底板
    let inset = s * 0.06
    let rect = NSRect(x: inset, y: inset, width: s - inset * 2, height: s - inset * 2)
    let bg = NSBezierPath(roundedRect: rect, xRadius: s * 0.225, yRadius: s * 0.225)
    NSColor(calibratedRed: 0.36, green: 0.49, blue: 0.98, alpha: 1).setFill()
    bg.fill()

    // 三行清单：第一行画勾（已完成），后两行画圆点 + 横条
    NSColor.white.setFill()
    let rows: [CGFloat] = [0.66, 0.50, 0.34]
    let dotR = s * 0.042
    let barH = s * 0.055

    for (i, y) in rows.enumerated() {
        let cy = s * y
        if i == 0 {
            // 勾：白色描边，圆头
            let check = NSBezierPath()
            check.move(to: NSPoint(x: s * 0.196, y: cy + s * 0.004))
            check.line(to: NSPoint(x: s * 0.229, y: cy - s * 0.032))
            check.line(to: NSPoint(x: s * 0.288, y: cy + s * 0.040))
            check.lineWidth = max(1.2, s * 0.032)
            check.lineCapStyle = .round
            check.lineJoinStyle = .round
            NSColor.white.setStroke()
            check.stroke()
        } else {
            let dot = NSBezierPath(ovalIn: NSRect(x: s * 0.24 - dotR, y: cy - dotR,
                                                  width: dotR * 2, height: dotR * 2))
            dot.fill()
        }
        // 横条：第一行短一点，像"已办完"的行
        let endX = i == 0 ? s * 0.68 : s * 0.76
        let bar = NSBezierPath(roundedRect: NSRect(x: s * 0.36, y: cy - barH / 2,
                                                   width: endX - s * 0.36, height: barH),
                               xRadius: barH / 2, yRadius: barH / 2)
        NSColor.white.setFill()
        bar.fill()
    }

    return img
}

func writePNG(_ image: NSImage, to path: String) {
    guard let tiff = image.tiffRepresentation,
          let rep = NSBitmapImageRep(data: tiff),
          let png = rep.representation(using: .png, properties: [:]) else { return }
    try? png.write(to: URL(fileURLWithPath: path))
}

// iconset 需要 @1x / @2x 成对
let specs: [(base: Int, scale: Int)] = [
    (16, 1), (16, 2), (32, 1), (32, 2),
    (128, 1), (128, 2), (256, 1), (256, 2),
    (512, 1), (512, 2),
]

for spec in specs {
    let px = spec.base * spec.scale
    let name = spec.scale == 1
        ? "icon_\(spec.base)x\(spec.base).png"
        : "icon_\(spec.base)x\(spec.base)@2x.png"
    let image = draw(size: CGFloat(px))
    writePNG(image, to: (outDir as NSString).appendingPathComponent(name))
}

print("图标已生成：\(outDir)")
