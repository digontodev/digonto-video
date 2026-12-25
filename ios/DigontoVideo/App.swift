import SwiftUI
import UIKit

// Digonto Video for iPhone and iPad: edit a video, go live, or make a podcast. Same look as the other Digonto apps.

enum Dg {
    /// cards and bars: white in light mode, dark plum in dark mode
    static let card = dyn(0xFFFFFF, 0x221A36)
    static let wineFixed = Color(red: 0x8A / 255, green: 0x21 / 255, blue: 0x50 / 255)
    /// a colour that follows the device: light-mode value, dark-mode value
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func c(_ v: UInt32) -> UIColor { UIColor(red: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1) }
        return Color(UIColor { $0.userInterfaceStyle == .dark ? c(dark) : c(light) })
    }
    static let night = Color(red: 0x1D / 255, green: 0x15 / 255, blue: 0x48 / 255)
    static let plum = Color(red: 0x4A / 255, green: 0x1F / 255, blue: 0x6E / 255)
    static let wine = dyn(0x8A2150, 0xFF8FA8)      // text/icons: wine in light, soft rose in dark
    static let ink = dyn(0x1B1040, 0xF3EEFA)
    static let soft = dyn(0x8A7FA6, 0xA99FC4)
    static let paper = dyn(0xF6F2FA, 0x2B2240)
    static let rose = Color(red: 1, green: 0x6F / 255, blue: 0x8E / 255)
    static let amber = Color(red: 1, green: 0xB0 / 255, blue: 0x5A / 255)
    static let deep = dyn(0x2A1241, 0xFFFFFF)
    static let dusk = LinearGradient(colors: [night, plum, wineFixed], startPoint: .topLeading, endPoint: .bottomTrailing)
    static let main = LinearGradient(colors: [rose, amber], startPoint: .leading, endPoint: .trailing)
}

@main
struct DigontoVideoApp: App {
    var body: some Scene {
        WindowGroup {
            OpeningHost(title: "Digonto Video") {
     HomeView().tint(Dg.wine) 
            }
        }
    }
}

struct HomeView: View {
    @State private var editing = false
    @State private var live: LiveMode?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 12) {
                    Image(systemName: "video.fill").font(.system(size: 28)).foregroundColor(.white)
                    VStack(alignment: .leading) {
                        Text("Digonto Video").font(.title2.bold()).foregroundColor(.white)
                        Text("Edit, go live, podcast").font(.subheadline).foregroundColor(.white.opacity(0.85))
                    }
                    Spacer()
                }
                .padding(16).background(Dg.dusk).clipShape(RoundedRectangle(cornerRadius: 18))

                card("Edit a video", "Put clips together, trim them, add music and a title, export MP4") { editing = true }
                card("Go live", "YouTube, Twitch, Facebook, Instagram, TikTok, Kick … - record at the same time, your logo in the corner") { live = .live }
                card("Podcast", "Record (and go live if you like) with the camera, or sound only with a cover picture. Pause any time.") { live = .podcast }

                Text("Videos go to Photos. Sound-only podcasts are in Files › On My iPhone › Digonto Video. A Bluetooth or USB microphone is used by itself.")
                    .font(.caption).foregroundColor(Dg.soft).padding(.top, 10)
            }
            .padding(18)
        }
        .background(Dg.paper.ignoresSafeArea())
        .fullScreenCover(isPresented: $editing) { EditorView() }
        .fullScreenCover(item: $live) { m in LiveView(mode: m) }
    }

    private func card(_ title: String, _ about: String, go: @escaping () -> Void) -> some View {
        Button(action: go) {
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.title3.bold()).foregroundColor(Dg.wine)
                Text(about).font(.footnote).foregroundColor(Dg.soft).multilineTextAlignment(.leading)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16).background(Dg.card).clipShape(RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).stroke(Color(white: 0.9)))
        }
    }
}

enum LiveMode: String, Identifiable { case live, podcast; var id: String { rawValue } }

/// where you can go live: the same list as the desktop Live studio and Android
struct Platform: Identifiable, Hashable {
    let id: String, name: String, url: String, page: String, help: String
    static let all: [Platform] = [
        .init(id: "youtube", name: "YouTube", url: "rtmps://a.rtmps.youtube.com:443/live2", page: "https://studio.youtube.com", help: "YouTube Studio > Create > Go live > Stream: copy the stream key."),
        .init(id: "twitch", name: "Twitch", url: "rtmp://euc10.contribute.live-video.net/app", page: "https://dashboard.twitch.tv/settings/stream", help: "Creator dashboard > Settings > Stream: copy the primary stream key."),
        .init(id: "facebook", name: "Facebook", url: "rtmps://rtmp-api.facebook.com:443/rtmp", page: "https://www.facebook.com/live/producer", help: "Live Producer > Go live > Streaming software: copy the stream key."),
        .init(id: "instagram", name: "Instagram", url: "", page: "https://www.instagram.com/", help: "Instagram (professional account) on a computer: Create > Live video: copy the stream URL and key. They change each time."),
        .init(id: "tiktok", name: "TikTok", url: "", page: "https://livecenter.tiktok.com/producer", help: "TikTok LIVE Center > Producer: copy the server URL and stream key."),
        .init(id: "kick", name: "Kick", url: "", page: "https://kick.com/", help: "Creator dashboard > Channel > Stream URL and Key: copy both."),
        .init(id: "x", name: "X (Twitter)", url: "", page: "https://studio.x.com/producer", help: "Media Studio > Producer > Sources: copy the RTMP URL and key."),
        .init(id: "linkedin", name: "LinkedIn", url: "", page: "https://www.linkedin.com/", help: "Create a Live event with 'Streaming tool', copy the stream URL and key."),
        .init(id: "custom", name: "Other (RTMP)", url: "", page: "", help: "Any RTMP or RTMPS server: paste its address and key.")
    ]
    static func byId(_ id: String?) -> Platform { all.first { $0.id == id } ?? all[0] }
}

/// stream addresses and keys stay on this phone
enum LiveSettings {
    static let d = UserDefaults.standard
    static var chosen: Platform {
        get { Platform.byId(d.string(forKey: "platform")) }
        set { d.set(newValue.id, forKey: "platform") }
    }
    static func server(_ p: Platform) -> String { d.string(forKey: "url-\(p.id)") ?? p.url }
    static func key(_ p: Platform) -> String { d.string(forKey: "key-\(p.id)") ?? "" }
    static func save(_ p: Platform, server: String, key: String) {
        chosen = p
        d.set(server.trimmingCharacters(in: .whitespaces), forKey: "url-\(p.id)")
        d.set(key.trimmingCharacters(in: .whitespaces), forKey: "key-\(p.id)")
    }
}

func clock(_ seconds: Double) -> String {
    let s = Int(max(0, seconds))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}

func stamp(_ prefix: String) -> String {
    let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd HH.mm.ss"
    return "\(prefix) \(f.string(from: Date()))"
}
