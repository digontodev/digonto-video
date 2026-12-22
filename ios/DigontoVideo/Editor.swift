import SwiftUI
import AVFoundation
import AVKit
import PhotosUI
import Photos
import UniformTypeIdentifiers

/// a video file picked from Photos (copied into the app's temporary folder)
struct Movie: Transferable {
    let url: URL
    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { SentTransferredFile($0.url) } importing: { got in
            let dst = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + "-" + got.file.lastPathComponent)
            try FileManager.default.copyItem(at: got.file, to: dst)
            return Movie(url: dst)
        }
    }
}

struct Clip: Identifiable {
    let id = UUID()
    let url: URL
    let duration: Double
    var start: Double = 0
    var end: Double
    var thumb: UIImage?
    var length: Double { max(0, end - start) }
}

struct EditorView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var clips: [Clip] = []
    @State private var picks: [PhotosPickerItem] = []
    @State private var musicURL: URL?
    @State private var musicVolume = 0.7
    @State private var clipSound = true
    @State private var title = ""
    @State private var trimming: Clip?
    @State private var importingMusic = false
    @State private var exporting = false
    @State private var progress: Float = 0
    @State private var result: URL?
    @State private var message: String?
    @State private var quality1080 = true

    var total: Double { clips.reduce(0) { $0 + $1.length } }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    PhotosPicker(selection: $picks, matching: .videos) { Label("Add clips", systemImage: "plus.rectangle.on.rectangle") }
                    if clips.isEmpty {
                        Text("Add clips, then drag to change the order, swipe to remove, tap to trim.").font(.footnote).foregroundColor(Dg.soft)
                    }
                }
                if !clips.isEmpty {
                    Section("\(clips.count) clip(s) · \(clock(total))") {
                        ForEach(clips) { c in
                            Button { trimming = c } label: {
                                HStack {
                                    Group {
                                        if let t = c.thumb { Image(uiImage: t).resizable().scaledToFill() } else { Dg.night }
                                    }
                                    .frame(width: 80, height: 50).clipShape(RoundedRectangle(cornerRadius: 6))
                                    VStack(alignment: .leading) {
                                        Text(c.url.lastPathComponent).lineLimit(1).foregroundColor(Dg.ink)
                                        Text(c.start > 0 || c.end < c.duration ? "\(clock(c.start)) – \(clock(c.end)) of \(clock(c.duration))" : "Whole clip · \(clock(c.duration))")
                                            .font(.caption).foregroundColor(Dg.soft)
                                    }
                                    Spacer()
                                    Image(systemName: "scissors").foregroundColor(Dg.wine)
                                }
                            }
                        }
                        .onMove { clips.move(fromOffsets: $0, toOffset: $1) }
                        .onDelete { clips.remove(atOffsets: $0) }
                    }
                }
                Section("Music") {
                    if let m = musicURL {
                        HStack { Image(systemName: "music.note"); Text(m.lastPathComponent).lineLimit(1); Spacer()
                            Button("Remove") { musicURL = nil }.foregroundColor(.red) }
                        HStack { Text("Volume"); Slider(value: $musicVolume, in: 0...1) }
                    } else {
                        Button { importingMusic = true } label: { Label("Choose music", systemImage: "music.note") }
                    }
                    Toggle("Keep the sound of the clips", isOn: $clipSound)
                }
                Section("Title (first 3 seconds)") {
                    TextField("e.g. My trip to Köln", text: $title)
                }
                Section {
                    Picker("Quality", selection: $quality1080) { Text("1080p").tag(true); Text("720p").tag(false) }
                    Button { export() } label: {
                        Text(exporting ? "Making the video … \(Int(progress * 100)) %" : "Export video").bold().foregroundColor(Dg.deep)
                            .frame(maxWidth: .infinity).padding(.vertical, 6)
                    }
                    .listRowBackground(Dg.main)
                    .disabled(clips.isEmpty || exporting)
                }
            }
            .environment(\.editMode, .constant(.active))
            .navigationTitle("Edit a video")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            .onChange(of: picks) { _, items in load(items) }
            .fileImporter(isPresented: $importingMusic, allowedContentTypes: [.audio]) { r in
                if case .success(let u) = r {
                    let ok = u.startAccessingSecurityScopedResource(); defer { if ok { u.stopAccessingSecurityScopedResource() } }
                    let dst = FileManager.default.temporaryDirectory.appendingPathComponent(u.lastPathComponent)
                    try? FileManager.default.removeItem(at: dst)
                    if (try? FileManager.default.copyItem(at: u, to: dst)) != nil { musicURL = dst }
                }
            }
            .sheet(item: $trimming) { c in
                TrimView(clip: c) { new in if let i = clips.firstIndex(where: { $0.id == new.id }) { clips[i] = new } }
            }
            .sheet(item: Binding(get: { result.map { Done(url: $0) } }, set: { if $0 == nil { result = nil } })) { d in
                VStack(spacing: 16) {
                    Text("Done").font(.title2.bold())
                    Text("Saved in Photos.").foregroundColor(Dg.soft)
                    VideoPlayer(player: AVPlayer(url: d.url)).frame(height: 260).clipShape(RoundedRectangle(cornerRadius: 12))
                    ShareLink(item: d.url) { Label("Share", systemImage: "square.and.arrow.up") }
                }.padding()
            }
            .alert(message ?? "", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) { Button("OK", role: .cancel) {} }
        }
    }

    struct Done: Identifiable { let url: URL; var id: URL { url } }

    private func load(_ items: [PhotosPickerItem]) {
        guard !items.isEmpty else { return }
        Task {
            for it in items {
                guard let m = try? await it.loadTransferable(type: Movie.self) else { continue }
                let asset = AVURLAsset(url: m.url)
                let d = (try? await asset.load(.duration).seconds) ?? 0
                guard d > 0 else { continue }
                let gen = AVAssetImageGenerator(asset: asset)
                gen.appliesPreferredTrackTransform = true
                gen.maximumSize = CGSize(width: 240, height: 240)
                let img = try? await gen.image(at: CMTime(seconds: d / 2, preferredTimescale: 600)).image
                await MainActor.run { clips.append(Clip(url: m.url, duration: d, end: d, thumb: img.map { UIImage(cgImage: $0) })) }
            }
            await MainActor.run { picks = [] }
        }
    }

    private func export() {
        exporting = true; progress = 0
        let job = ExportJob(clips: clips, music: musicURL, musicVolume: Float(musicVolume), clipSound: clipSound, title: title, short: quality1080 ? 1080 : 720)
        Task {
            do {
                let url = try await job.run { p in Task { @MainActor in progress = p } }
                try await PHPhotoLibrary.shared().performChanges { PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: url) }
                await MainActor.run { exporting = false; result = url }
            } catch {
                await MainActor.run { exporting = false; message = "Export failed: \(error.localizedDescription)" }
            }
        }
    }
}

struct TrimView: View {
    @Environment(\.dismiss) private var dismiss
    @State var clip: Clip
    let save: (Clip) -> Void
    @State private var player: AVPlayer?

    var body: some View {
        NavigationStack {
            VStack(spacing: 14) {
                VideoPlayer(player: player).frame(height: 260).clipShape(RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading) {
                    Text("Start: \(clock(clip.start))").font(.caption).foregroundColor(Dg.soft)
                    Slider(value: $clip.start, in: 0...clip.duration) { _ in seek(clip.start) }
                    Text("End: \(clock(clip.end))  (length \(clock(clip.length)))").font(.caption).foregroundColor(Dg.soft)
                    Slider(value: $clip.end, in: 0...clip.duration) { _ in seek(clip.end) }
                }
                Spacer()
            }
            .padding()
            .onAppear { player = AVPlayer(url: clip.url) }
            .onChange(of: clip.start) { _, v in if v > clip.end - 0.3 { clip.start = max(0, clip.end - 0.3) } }
            .onChange(of: clip.end) { _, v in if v < clip.start + 0.3 { clip.end = min(clip.duration, clip.start + 0.3) } }
            .navigationTitle("Trim").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("OK") { save(clip); dismiss() }.bold() }
            }
        }
    }

    private func seek(_ t: Double) { player?.seek(to: CMTime(seconds: t, preferredTimescale: 600)) }
}

/// joins the clips with AVFoundation (on the phone): trim, size, music, title, MP4
struct ExportJob {
    let clips: [Clip]
    let music: URL?
    let musicVolume: Float
    let clipSound: Bool
    let title: String
    let short: CGFloat

    func run(progress: @escaping (Float) -> Void) async throws -> URL {
        let comp = AVMutableComposition()
        guard let vTrack = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid) else { throw err("no video track") }
        let aTrack = clipSound ? comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) : nil

        // upright film when the first clip is upright
        var upright = false
        var instructions: [AVMutableVideoCompositionLayerInstruction] = []
        let layer = AVMutableVideoCompositionLayerInstruction(assetTrack: vTrack)
        var cursor = CMTime.zero
        var first = true
        var renderSize = CGSize.zero
        for c in clips {
            let asset = AVURLAsset(url: c.url)
            guard let src = try await asset.loadTracks(withMediaType: .video).first else { continue }
            let natural = try await src.load(.naturalSize)
            let transform = try await src.load(.preferredTransform)
            let shown = natural.applying(transform)
            let w = abs(shown.width), h = abs(shown.height)
            if first {
                upright = h > w
                let long = (short * 16 / 9).rounded()
                renderSize = upright ? CGSize(width: short, height: long) : CGSize(width: long, height: short)
                first = false
            }
            let range = CMTimeRange(start: CMTime(seconds: c.start, preferredTimescale: 600), end: CMTime(seconds: c.end, preferredTimescale: 600))
            try vTrack.insertTimeRange(range, of: src, at: cursor)
            if let aTrack, let a = try await asset.loadTracks(withMediaType: .audio).first {
                try? aTrack.insertTimeRange(range, of: a, at: cursor)
            }
            // fit the clip into the film's size (keeping its shape)
            let k = min(renderSize.width / w, renderSize.height / h)
            var t = transform.concatenating(CGAffineTransform(scaleX: k, y: k))
            let box = CGRect(origin: .zero, size: natural).applying(t)
            t = t.concatenating(CGAffineTransform(translationX: -box.minX + (renderSize.width - box.width) / 2, y: -box.minY + (renderSize.height - box.height) / 2))
            layer.setTransform(t, at: cursor)
            cursor = cursor + range.duration
        }
        instructions.append(layer)
        guard cursor > .zero else { throw err("no clips could be read") }

        // music: repeated until the end
        var mix: AVMutableAudioMix?
        if let music, let mTrack = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid),
           let src = try await AVURLAsset(url: music).loadTracks(withMediaType: .audio).first {
            let len = try await AVURLAsset(url: music).load(.duration)
            var at = CMTime.zero
            while at < cursor && len > .zero {
                let part = CMTimeMinimum(len, cursor - at)
                try mTrack.insertTimeRange(CMTimeRange(start: .zero, duration: part), of: src, at: at)
                at = at + part
            }
            let p = AVMutableAudioMixInputParameters(track: mTrack)
            p.setVolume(musicVolume, at: .zero)
            let m = AVMutableAudioMix(); m.inputParameters = [p]; mix = m
        }

        let vc = AVMutableVideoComposition()
        vc.renderSize = renderSize
        vc.frameDuration = CMTime(value: 1, timescale: 30)
        let ins = AVMutableVideoCompositionInstruction()
        ins.timeRange = CMTimeRange(start: .zero, duration: cursor)
        ins.layerInstructions = instructions
        vc.instructions = [ins]
        if !title.trimmingCharacters(in: .whitespaces).isEmpty { addTitle(vc, size: renderSize) }

        let out = FileManager.default.temporaryDirectory.appendingPathComponent(stamp("Video") + ".mp4")
        try? FileManager.default.removeItem(at: out)
        let preset = short >= 1080 ? AVAssetExportPreset1920x1080 : AVAssetExportPreset1280x720
        guard let ex = AVAssetExportSession(asset: comp, presetName: preset) else { throw err("export not possible") }
        ex.videoComposition = vc
        ex.audioMix = mix
        ex.outputURL = out
        ex.outputFileType = .mp4
        ex.shouldOptimizeForNetworkUse = true
        let timer = Timer(timeInterval: 0.3, repeats: true) { _ in progress(ex.progress) }
        RunLoop.main.add(timer, forMode: .common)
        await ex.export()
        timer.invalidate()
        if ex.status != .completed { throw ex.error ?? err("export stopped") }
        return out
    }

    /// the title on the first 3 seconds (Core Animation on top of the video)
    private func addTitle(_ vc: AVMutableVideoComposition, size: CGSize) {
        let parent = CALayer(); parent.frame = CGRect(origin: .zero, size: size)
        let video = CALayer(); video.frame = parent.frame
        parent.addSublayer(video)
        let text = CATextLayer()
        text.string = " \(title) "
        text.fontSize = size.width * 0.06
        text.font = UIFont.boldSystemFont(ofSize: 10)
        text.foregroundColor = UIColor.white.cgColor
        text.backgroundColor = UIColor(red: 0x1D / 255, green: 0x15 / 255, blue: 0x48 / 255, alpha: 0.7).cgColor
        text.alignmentMode = .center
        text.cornerRadius = 8
        text.contentsScale = 2
        let h = text.fontSize * 1.5
        text.frame = CGRect(x: size.width * 0.05, y: size.height * 0.2, width: size.width * 0.9, height: h)
        let fade = CABasicAnimation(keyPath: "opacity")
        fade.fromValue = 1; fade.toValue = 0
        fade.beginTime = AVCoreAnimationBeginTimeAtZero + 3; fade.duration = 0.4
        fade.fillMode = .forwards; fade.isRemovedOnCompletion = false
        text.add(fade, forKey: "fade")
        parent.addSublayer(text)
        vc.animationTool = AVVideoCompositionCoreAnimationTool(postProcessingAsVideoLayer: video, in: parent)
    }

    private func err(_ s: String) -> NSError { NSError(domain: "DigontoVideo", code: 1, userInfo: [NSLocalizedDescriptionKey: s]) }
}
