import SwiftUI

/// The Digonto opening, the same horizon as on the desktop and Android: the sun rises over moving water,
/// the Digonto banner fades in and the app's name stands big on the water. A tap skips it.
struct OpeningHost<Content: View>: View {
    let title: String
    let content: Content
    @State private var show = true
    init(title: String, @ViewBuilder content: () -> Content) { self.title = title; self.content = content() }
    var body: some View {
        ZStack {
            content
            if show {
                DigontoOpening(title: title) { withAnimation(.easeOut(duration: 0.45)) { show = false } }
                    .ignoresSafeArea()
                    .transition(.opacity.combined(with: .offset(y: 160)))
                    .zIndex(1)
            }
        }
    }
}

struct DigontoOpening: View {
    let title: String
    let done: () -> Void
    @State private var start = Date()
    @State private var finished = false

    var body: some View {
        TimelineView(.animation) { tl in
            let t = CGFloat(min(2.1, tl.date.timeIntervalSince(start)))
            Canvas { c, size in DigontoOpening.draw(&c, size, t, title) }
        }
        .contentShape(Rectangle())
        .onTapGesture { finish() }
        .onAppear { start = Date() }
        .task { try? await Task.sleep(nanoseconds: 2_100_000_000); finish() }
    }

    private func finish() { if !finished { finished = true; done() } }

    private static func col(_ a: Double, _ r: Double, _ g: Double, _ b: Double) -> Color {
        Color(red: r / 255, green: g / 255, blue: b / 255).opacity(max(0, min(1, a / 255)))
    }

    static func draw(_ c: inout GraphicsContext, _ size: CGSize, _ t: CGFloat, _ title: String) {
        // the desktop Digonto horizon (sshkit/horizon.py), with the sun rising during the opening
        let w = size.width, h = size.height
        let horizon = h * 0.64
        let u = h / 800
        c.fill(Path(CGRect(origin: .zero, size: size)), with: .linearGradient(
            Gradient(stops: [.init(color: col(255, 0x1D, 0x15, 0x48), location: 0), .init(color: col(255, 0x4A, 0x1F, 0x6E), location: 0.6),
                             .init(color: col(255, 0x8A, 0x21, 0x50), location: 1)]),
            startPoint: .zero, endPoint: CGPoint(x: 0, y: h)))
        c.fill(Path(CGRect(x: 0, y: horizon, width: w, height: h - horizon)), with: .linearGradient(
            Gradient(colors: [col(255, 110, 30, 90), col(255, 0x1D, 0x15, 0x48)]),
            startPoint: CGPoint(x: 0, y: horizon), endPoint: CGPoint(x: 0, y: h)))
        let r = 70 * u
        let lift = min(1, t / 1.5)
        let ease = lift * lift * (3 - 2 * lift)
        let sx = w / 2
        let sy = horizon + r - ease * (r + 120 * u)
        // the sun's glow
        if ease > 0.01 {
            c.fill(Path(CGRect(origin: .zero, size: size)), with: .radialGradient(
                Gradient(colors: [col(150 * Double(ease), 255, 176, 90), col(0, 255, 111, 142)]),
                center: CGPoint(x: sx, y: sy), startRadius: 0, endRadius: 420 * u))
        }
        // the sun, above the water only
        var sun = c
        sun.clip(to: Path(CGRect(x: 0, y: 0, width: w, height: horizon)))
        sun.fill(Path(ellipseIn: CGRect(x: sx - r, y: sy - r, width: 2 * r, height: 2 * r)), with: .linearGradient(
            Gradient(colors: [col(255, 255, 176, 90), col(255, 255, 111, 142)]),
            startPoint: CGPoint(x: 0, y: sy - r), endPoint: CGPoint(x: 0, y: sy + r)))
        // stars, brighter while the sun is down
        for i in 0..<70 {
            let x = CGFloat((i * 89) % 400) / 400 * w
            let y = CGFloat((i * 53) % 97) / 97 * horizon * 0.75 + 6
            let a = (70 + 70 * sin(Double(t) * 1.6 + Double(i))) * (1.15 - Double(ease))
            let s: CGFloat = (i % 5 == 0 ? 1.7 : 1.1) * max(1, u)
            c.fill(Path(ellipseIn: CGRect(x: x - s, y: y - s, width: 2 * s, height: 2 * s)), with: .color(col(a, 255, 255, 255)))
        }
        // horizon line and moving waves
        var line = Path(); line.move(to: CGPoint(x: 0, y: horizon)); line.addLine(to: CGPoint(x: w, y: horizon))
        c.stroke(line, with: .color(col(220, 255, 190, 130)), lineWidth: max(1.5, 2 * u))
        for k in 0..<9 {
            let kk = CGFloat(k)
            let y = horizon + (10 + kk * kk * 5.5) * u
            let amp = (1.5 + kk * 0.7) * u
            var p = Path(); p.move(to: CGPoint(x: 0, y: y))
            var x: CGFloat = 0
            while x <= w + 16 {
                p.addLine(to: CGPoint(x: x, y: y + amp * sin(x / ((30 + kk * 6) * u) + t * (0.9 + kk * 0.2) * 2.4 + kk)))
                x += 8
            }
            c.stroke(p, with: .color(col(Double(max(10, 80 - k * 8)), 255, 160, 120)), lineWidth: 1.2)
        }
        // the sun's reflection
        let vis = max(0, min(1, (horizon - (sy - r)) / (2 * r)))
        for k in 0..<12 {
            let kk = CGFloat(k)
            let rw = (r * 1.6 - kk * 8 * u) + 8 * u * sin(t * 2.4 * 2 + kk * 1.7)
            if rw <= 4 { continue }
            let yy = horizon + (6 + kk * (7 + kk * 0.9)) * u
            let cx = sx + 4 * u * sin(t * 1.6 * 2 + kk)
            c.fill(Path(roundedRect: CGRect(x: cx - rw / 2, y: yy, width: rw, height: 3 * u), cornerRadius: 1.5),
                   with: .color(col((150 - Double(k) * 11) * Double(vis), 255, 180, 110)))
        }
        // the Digonto banner and the app's name, big and white on the water
        let fade = max(0, min(1, (t - 0.6) / 0.7))
        if fade > 0 {
            var b = c
            b.opacity = Double(fade)
            let bw = min(w * 0.78, 320), bh = bw * 232 / 512
            let top = h * 0.2 + (1 - fade) * 14
            b.draw(Image("DigontoBanner"), in: CGRect(x: (w - bw) / 2, y: top, width: bw, height: bh))
            var s = b
            s.addFilter(.shadow(color: .black.opacity(0.6), radius: 8, x: 0, y: 2))
            s.draw(Text(title).font(.system(size: 32, weight: .bold)).foregroundColor(.white), at: CGPoint(x: w / 2, y: h * 0.87 - 12))
        }
    }
}
