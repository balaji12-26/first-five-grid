// Small MP4 helper used by record_demo.py on macOS when ffmpeg is not installed. Uses only AVFoundation.
//   mp4_tool encode <folder of numbered PNG frames> <fps> <out.mp4>
//   mp4_tool join <out.mp4> <in1.mp4> <in2.mp4> ...
//   mp4_tool info <in.mp4>                      prints: seconds width height fps
//   mp4_tool frame <in.mp4> <seconds> <out.png>
import AVFoundation
import CoreGraphics
import Foundation
import ImageIO

func fail(_ m: String) -> Never { FileHandle.standardError.write((m + "\n").data(using: .utf8)!); exit(1) }
func loadImage(_ url: URL) -> CGImage {
    guard let s = CGImageSourceCreateWithURL(url as CFURL, nil), let i = CGImageSourceCreateImageAtIndex(s, 0, nil) else { fail("cannot read \(url.path)") }
    return i
}

func encode(_ dir: String, _ fps: Int32, _ out: String) async throws {
    let files = try FileManager.default.contentsOfDirectory(atPath: dir).filter { $0.hasSuffix(".png") }.sorted()
    guard let first = files.first else { fail("no frames in \(dir)") }
    let base = URL(fileURLWithPath: dir), probe = loadImage(base.appendingPathComponent(first)), w = probe.width, h = probe.height
    let url = URL(fileURLWithPath: out)
    try? FileManager.default.removeItem(at: url)
    let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
    writer.shouldOptimizeForNetworkUse = true
    let color: [String: Any] = [AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2, AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                                AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2]
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
        AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: w, AVVideoHeightKey: h, AVVideoColorPropertiesKey: color,
        AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 3_200_000, AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
                                          AVVideoMaxKeyFrameIntervalKey: Int(fps) * 2, AVVideoExpectedSourceFrameRateKey: Int(fps)] as [String: Any]])
    input.expectsMediaDataInRealTime = false
    let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA, kCVPixelBufferWidthKey as String: w, kCVPixelBufferHeightKey as String: h])
    writer.add(input)
    guard writer.startWriting() else { fail("cannot start writing: \(String(describing: writer.error))") }
    writer.startSession(atSourceTime: .zero)
    let space = CGColorSpace(name: CGColorSpace.sRGB)!
    for (n, f) in files.enumerated() {
        try autoreleasepool {
            while !input.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.004); if writer.status == .failed { throw writer.error! } }
            var pb: CVPixelBuffer?
            CVPixelBufferPoolCreatePixelBuffer(nil, adaptor.pixelBufferPool!, &pb)
            let b = pb!
            CVPixelBufferLockBaseAddress(b, [])
            let ctx = CGContext(data: CVPixelBufferGetBaseAddress(b), width: w, height: h, bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(b),
                                space: space, bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
            ctx.draw(loadImage(base.appendingPathComponent(f)), in: CGRect(x: 0, y: 0, width: w, height: h))
            CVPixelBufferUnlockBaseAddress(b, [])
            if !adaptor.append(b, withPresentationTime: CMTime(value: Int64(n), timescale: fps)) { fail("frame \(n) failed: \(String(describing: writer.error))") }
        }
    }
    writer.endSession(atSourceTime: CMTime(value: Int64(files.count), timescale: fps))
    input.markAsFinished()
    await writer.finishWriting()
    if writer.status != .completed { fail("encoding failed: \(String(describing: writer.error))") }
}

func join(_ out: String, _ ins: [String]) async throws {
    let comp = AVMutableComposition()
    let track = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
    var at = CMTime.zero
    for p in ins {
        let a = AVURLAsset(url: URL(fileURLWithPath: p))
        guard let t = try await a.loadTracks(withMediaType: .video).first else { fail("no video in \(p)") }
        let range = try await t.load(.timeRange)
        try track.insertTimeRange(range, of: t, at: at)
        at = at + range.duration
    }
    let url = URL(fileURLWithPath: out)
    try? FileManager.default.removeItem(at: url)
    guard let ex = AVAssetExportSession(asset: comp, presetName: AVAssetExportPresetPassthrough) else { fail("cannot create the export session") }
    ex.shouldOptimizeForNetworkUse = true
    try await ex.export(to: url, as: .mp4)
}

let a = CommandLine.arguments
guard a.count > 2 else { fail("usage: mp4_tool encode|join|info|frame ...") }
switch a[1] {
case "encode": try await encode(a[2], Int32(a[3])!, a[4])
case "join": try await join(a[2], Array(a[3...]))
case "info":
    let asset = AVURLAsset(url: URL(fileURLWithPath: a[2]))
    guard let t = try await asset.loadTracks(withMediaType: .video).first else { fail("no video") }
    let d = try await asset.load(.duration), s = try await t.load(.naturalSize), r = try await t.load(.nominalFrameRate)
    print(String(format: "%.3f %d %d %.2f", d.seconds, Int(s.width), Int(s.height), r))
case "frame":
    let g = AVAssetImageGenerator(asset: AVURLAsset(url: URL(fileURLWithPath: a[2])))
    g.requestedTimeToleranceBefore = .zero; g.requestedTimeToleranceAfter = .zero
    let img = try await g.image(at: CMTime(seconds: Double(a[3])!, preferredTimescale: 600)).image
    let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[4]) as CFURL, "public.png" as CFString, 1, nil)!
    CGImageDestinationAddImage(dst, img, nil)
    if !CGImageDestinationFinalize(dst) { fail("cannot write \(a[4])") }
default: fail("unknown command \(a[1])")
}
