import AppKit

// Render every icon size locally so the build needs no downloaded assets.
let directory = URL(fileURLWithPath: CommandLine.arguments[1])
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let size = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        let context = NSGraphicsContext(bitmapImageRep: bitmap)!
        NSGraphicsContext.current = context
        context.cgContext.scaleBy(x: CGFloat(size) / 128, y: CGFloat(size) / 128)
        let tile = NSBezierPath(roundedRect: NSRect(x: 7, y: 7, width: 114, height: 114),
                                xRadius: 27, yRadius: 27)
        NSGradient(starting: NSColor(red: 0.32, green: 0.73, blue: 1, alpha: 1),
                   ending: NSColor(red: 0.04, green: 0.29, blue: 0.85, alpha: 1))!
            .draw(in: tile, angle: -90)
        let symbol = NSImage(systemSymbolName: "arrow.triangle.2.circlepath", accessibilityDescription: nil)!
            .withSymbolConfiguration(.init(paletteColors: [.white]))!
        let ratio = symbol.size.height / symbol.size.width
        symbol.draw(in: NSRect(x: 24, y: 64 - 40 * ratio, width: 80, height: 80 * ratio))
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 2 ? "@2x" : ""
        let url = directory.appendingPathComponent("icon_\(points)x\(points)\(suffix).png")
        try bitmap.representation(using: .png, properties: [:])!.write(to: url)
    }
}
