import SwiftUI
import AVFoundation
import Photos
import PhotosUI
import HaishinKit
import RTMPHaishinKit

/// Live and podcast: camera + microphone (or the microphone with a cover picture) to YouTube, Twitch … and/or recorded.
@MainActor
final class LiveModel: ObservableObject {
    let mixer = MediaMixer()
    let connection = RTMPConnection()
    lazy var stream = RTMPStream(connection: connection)
    let recorder = StreamRecorder()

    @Published var live = false
    @Published var connecting = false
    @Published var recording = false
    @Published var muted = false
    @Published var light = false
    @Published var soundOnly = false
    @Published var upright = true
    @Published var status = "Ready"
    @Published var problem: String?
    @Published var saved: String?
    var liveSince: Date?
    var recSince: Date?
    var back = true
    var logo: UIImage?
    let podcast: Bool

    init(podcast: Bool) {
        self.podcast = podcast
        upright = UserDefaults.standard.object(forKey: podcast ? "podcast-upright" : "upright") as? Bool ?? !podcast
        if let d = UserDefaults.standard.data(forKey: "logo") { logo = UIImage(data: d) }
    }

    var size: CGSize { upright ? CGSize(width: 720, height: 1280) : CGSize(width: 1280, height: 720) }

    func start(view: MTHKView) async {
        await AVCaptureDevice.requestAccess(for: .video)
        await AVCaptureDevice.requestAccess(for: .audio)
        try? AVAudioSession.sharedInstance().setCategory(.playAndRecord, mode: podcast ? .voiceChat : .videoRecording,
                                                         options: [.defaultToSpeaker, .allowBluetooth, .allowBluetoothA2DP])
        try? AVAudioSession.sharedInstance().setActive(true)
        try? await stream.setVideoSettings(VideoCodecSettings(videoSize: size, bitRate: 3_000_000))
        await mixer.setVideoOrientation(upright ? .portrait : .landscapeRight)
        await setScreenSize(size)
        do { try await mixer.attachAudio(AVCaptureDevice.default(for: .audio)) } catch { problem = "The microphone could not start." }
        await attachCamera()
        await mixer.addOutput(stream)
        await mixer.addOutput(recorder)
        await mixer.addOutput(view)
        await mixer.startRunning()
        await applyLogo()
    }

    func stop() async {
        if recording { await toggleRecord() }
        if live { await toggleLive() }
        await mixer.stopRunning()
        try? await mixer.attachVideo(nil)
        try? await mixer.attachAudio(nil)
    }

    func attachCamera() async {
        let cam = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: back ? .back : .front)
        do { try await mixer.attachVideo(soundOnly ? nil : cam) } catch { problem = "The camera could not start." }
    }

    func switchCamera() async { back.toggle(); light = false; await attachCamera() }

    func toggleMute() async {
        var s = await mixer.audioMixerSettings
        s.isMuted.toggle()
        await mixer.setAudioMixerSettings(s)
        muted = s.isMuted
    }

    func toggleLight() async { light.toggle(); await mixer.setTorchEnabled(light) }

    /// podcast without camera: the microphone with a cover picture (your logo or the Digonto one)
    func toggleSoundOnly() async {
        soundOnly.toggle()
        await attachCamera()
        await applyLogo()
    }

    // ---- going live
    func toggleLive() async {
        if live || connecting {
            _ = try? await stream.close()
            try? await connection.close()
            live = false; connecting = false; liveSince = nil
            return
        }
        let p = LiveSettings.chosen
        let server = LiveSettings.server(p), key = LiveSettings.key(p)
        guard server.hasPrefix("rtmp://") || server.hasPrefix("rtmps://") else { problem = "Set where to go live first (server and stream key)."; return }
        connecting = true; status = "Connecting to \(p.name) …"
        do {
            _ = try await connection.connect(server)
            _ = try await stream.publish(key)
            live = true; liveSince = Date()
        } catch {
            problem = "Could not go live: \(error.localizedDescription)\n\nCheck the server address and stream key."
        }
        connecting = false
    }

    // ---- recording (video to Photos, sound-only podcast to Files)
    func toggleRecord() async {
        if recording {
            recording = false; recSince = nil
            guard let url = try? await recorder.stopRecording() else { problem = "The recording could not be saved."; return }
            if podcast && soundOnly {
                let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
                let dst = docs.appendingPathComponent(stamp("Podcast") + ".m4a")
                try? FileManager.default.moveItem(at: url, to: dst)
                saved = "Saved in Files › On My iPhone › Digonto Video"
            } else {
                do {
                    try await PHPhotoLibrary.shared().performChanges { PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: url) }
                    saved = "Saved in Photos"
                } catch {
                    let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
                    try? FileManager.default.moveItem(at: url, to: docs.appendingPathComponent(url.lastPathComponent))
                    saved = "Saved in Files › On My iPhone › Digonto Video"
                }
            }
            return
        }
        do {
            var settings = StreamRecorder.defaultSettings
            if podcast && soundOnly { settings.removeValue(forKey: .video) }
            let url = FileManager.default.temporaryDirectory.appendingPathComponent(stamp(podcast ? "Podcast" : "Video") + ".mp4")
            try await recorder.startRecording(url, settings: settings)
            recording = true; recSince = Date()
        } catch { problem = "Recording could not start: \(error.localizedDescription)" }
    }

    // ---- logo in the corner, cover picture for sound-only
    func setLogo(_ img: UIImage?) async {
        logo = img
        if let img, let d = img.pngData() { UserDefaults.standard.set(d, forKey: "logo") } else { UserDefaults.standard.removeObject(forKey: "logo") }
        await applyLogo()
    }

    func applyLogo() async {
        let screen = await mixer.screen
        let cover = soundOnly ? (logo ?? UIImage(named: "PodcastCover")) : nil
        await Self.place(on: screen, logo: soundOnly ? nil : logo, cover: cover, size: size)
    }

    @ScreenActor
    static func place(on screen: Screen, logo: UIImage?, cover: UIImage?, size: CGSize) {
        for id in ["digonto-logo", "digonto-cover"] { if let o = screen.findById(id) { screen.removeChild(o) } }
        if let cover, let ci = CIImage(image: cover) {
            let o = ImageScreenObject(id: "digonto-cover")
            o.ciImage = ci
            let side = min(size.width, size.height) * 0.5
            o.size = CGSize(width: side, height: side * cover.size.height / max(cover.size.width, 1))
            o.horizontalAlignment = .center
            o.verticalAlignment = .middle
            try? screen.addChild(o)
        }
        if let logo, let ci = CIImage(image: logo) {
            let o = ImageScreenObject(id: "digonto-logo")
            o.ciImage = ci
            let w = size.width * (size.height > size.width ? 0.28 : 0.16)
            o.size = CGSize(width: w, height: w * logo.size.height / max(logo.size.width, 1))
            o.horizontalAlignment = .right
            o.verticalAlignment = .top
            o.layoutMargin = UIEdgeInsets(top: 24, left: 0, bottom: 0, right: 24)
            try? screen.addChild(o)
        }
    }

    @ScreenActor
    static func resize(_ screen: Screen, _ size: CGSize) { screen.size = size }

    func setScreenSize(_ size: CGSize) async { let s = await mixer.screen; await Self.resize(s, size) }
}

struct LiveView: View {
    let mode: LiveMode
    @Environment(\.dismiss) private var dismiss
    @StateObject private var model: LiveModel
    @State private var settings = false
    @State private var logoPick: PhotosPickerItem?
    @State private var now = Date()
    private let tick = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    init(mode: LiveMode) {
        self.mode = mode
        _model = StateObject(wrappedValue: LiveModel(podcast: mode == .podcast))
    }

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            Preview(model: model).ignoresSafeArea()
            VStack {
                HStack {
                    glass("✕") { Task { await model.stop(); dismiss() } }
                    Button { settings = true } label: {
                        Text("Live to: \(LiveSettings.chosen.name) ▾").foregroundColor(.white).padding(.horizontal, 14).padding(.vertical, 9)
                            .background(.ultraThinMaterial.opacity(0.6)).clipShape(Capsule())
                    }
                    Spacer()
                }.padding(12)
                Text(statusLine).font(.footnote).foregroundColor(.white).padding(.horizontal, 12).padding(.vertical, 5)
                    .background(Color.black.opacity(0.5)).clipShape(Capsule())
                Spacer()
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        glass("Camera ⟲") { Task { await model.switchCamera() } }
                        glass(model.muted ? "Mic: off" : "Mic: on") { Task { await model.toggleMute() } }
                        glass(model.light ? "Light: on" : "Light: off") { Task { await model.toggleLight() } }
                        PhotosPicker(selection: $logoPick, matching: .images) {
                            Text(model.logo == nil ? "Logo" : "Logo ✓").foregroundColor(.white).padding(.horizontal, 14).padding(.vertical, 9)
                                .background(.ultraThinMaterial.opacity(0.6)).clipShape(Capsule())
                        }
                        if model.logo != nil { glass("No logo") { Task { await model.setLogo(nil) } } }
                        if mode == .podcast { glass(model.soundOnly ? "Sound only: on" : "Sound only: off") { Task { await model.toggleSoundOnly() } } }
                    }.padding(.horizontal, 12)
                }
                HStack(spacing: 14) {
                    glass(model.recording ? "■ Stop" : "● Record") { Task { await model.toggleRecord() } }
                    Button { Task { await model.toggleLive() } } label: {
                        Text(model.live ? "■ Stop live" : (model.connecting ? "Connecting …" : "Go live")).bold().foregroundColor(Dg.deep)
                            .padding(.horizontal, 26).padding(.vertical, 14).background(Dg.main).clipShape(Capsule())
                    }
                }.padding(.bottom, 24).padding(.top, 8)
            }
        }
        .task { }
        .onReceive(tick) { now = $0 }
        .onChange(of: logoPick) { _, item in
            guard let item else { return }
            Task {
                if let d = try? await item.loadTransferable(type: Data.self), let img = UIImage(data: d) { await model.setLogo(img) }
                logoPick = nil
            }
        }
        .sheet(isPresented: $settings) { WhereView() }
        .alert(model.problem ?? "", isPresented: Binding(get: { model.problem != nil }, set: { if !$0 { model.problem = nil } })) {
            Button("Settings") { settings = true }; Button("OK", role: .cancel) {}
        }
        .alert(model.saved ?? "", isPresented: Binding(get: { model.saved != nil }, set: { if !$0 { model.saved = nil } })) { Button("OK", role: .cancel) {} }
        .statusBarHidden()
    }

    private var statusLine: String {
        var parts: [String] = []
        if model.live, let s = model.liveSince { parts.append("● LIVE \(clock(now.timeIntervalSince(s)))") }
        if model.recording, let s = model.recSince { parts.append("● REC \(clock(now.timeIntervalSince(s)))") }
        if parts.isEmpty { return model.connecting ? model.status : (mode == .podcast ? (model.soundOnly ? "Podcast · sound only" : "Podcast · ready") : "Ready") }
        return parts.joined(separator: "   ")
    }

    private func glass(_ t: String, _ go: @escaping () -> Void) -> some View {
        Button(action: go) {
            Text(t).foregroundColor(.white).padding(.horizontal, 14).padding(.vertical, 9)
                .background(.ultraThinMaterial.opacity(0.6)).clipShape(Capsule())
        }
    }
}

/// the camera picture (HaishinKit's Metal view), started once it is on screen
struct Preview: UIViewRepresentable {
    let model: LiveModel
    func makeUIView(context: Context) -> MTHKView {
        let v = MTHKView(frame: .zero)
        v.videoGravity = .resizeAspect
        Task { await model.start(view: v) }
        return v
    }
    func updateUIView(_ uiView: MTHKView, context: Context) {}
}

struct WhereView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var platform = LiveSettings.chosen
    @State private var server = LiveSettings.server(LiveSettings.chosen)
    @State private var key = LiveSettings.key(LiveSettings.chosen)

    var body: some View {
        NavigationStack {
            Form {
                Picker("Where", selection: $platform) { ForEach(Platform.all) { Text($0.name).tag($0) } }
                    .onChange(of: platform) { _, p in server = LiveSettings.server(p); key = LiveSettings.key(p) }
                TextField("Server (rtmp:// or rtmps://)", text: $server).textInputAutocapitalization(.never).autocorrectionDisabled()
                SecureField("Stream key", text: $key)
                Text(platform.help).font(.footnote).foregroundColor(Dg.soft)
                if let u = URL(string: platform.page), !platform.page.isEmpty { Link("Open \(platform.name)", destination: u) }
            }
            .navigationTitle("Where to go live").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Save") { LiveSettings.save(platform, server: server, key: key); dismiss() }.bold() }
            }
        }
    }
}
