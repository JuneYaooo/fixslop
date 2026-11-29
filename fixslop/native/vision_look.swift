// Runs Apple Vision on a list of images and prints one JSON object per image.
// Text (OCR), human hands, human faces, human bodies and animals. Boxes are
// [x, y, w, h] fractions with the origin at the top left. macOS only; no downloads.
import Foundation
import Vision
import ImageIO

func box(_ r: CGRect) -> [Double] {
    return [Double(r.minX), Double(1 - r.maxY), Double(r.width), Double(r.height)].map { ($0 * 10000).rounded() / 10000 }
}

let args = CommandLine.arguments
guard args.count >= 2, let list = try? String(contentsOfFile: args[1], encoding: .utf8) else {
    FileHandle.standardError.write("usage: vision_look <file-with-image-paths>\n".data(using: .utf8)!)
    exit(2)
}
let langs = args.count >= 3 ? args[2].split(separator: ",").map(String.init) : ["zh-Hans", "en-US"]

for path in list.split(separator: "\n").map(String.init) where !path.isEmpty {
    var out: [String: Any] = ["image": path]
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        out["error"] = "cannot read image"
        print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
        continue
    }
    let text = VNRecognizeTextRequest()
    text.recognitionLevel = .accurate
    text.recognitionLanguages = langs
    text.usesLanguageCorrection = false
    let hands = VNDetectHumanHandPoseRequest()
    hands.maximumHandCount = 8
    let faces = VNDetectFaceRectanglesRequest()
    let humans = VNDetectHumanRectanglesRequest()
    humans.upperBodyOnly = false
    let animals = VNRecognizeAnimalsRequest()
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    do { try handler.perform([text, hands, faces, humans, animals]) } catch {
        out["error"] = "\(error)"
    }
    out["text"] = (text.results ?? []).compactMap { o -> [String: Any]? in
        guard let c = o.topCandidates(1).first else { return nil }
        return ["text": c.string, "conf": Double(c.confidence), "box": box(o.boundingBox)]
    }
    out["hands"] = (hands.results ?? []).compactMap { o -> [String: Any]? in
        guard let pts = try? o.recognizedPoints(.all) else { return nil }
        let good = pts.values.filter { $0.confidence > 0.3 }
        guard good.count >= 6 else { return nil }
        let xs = good.map { $0.location.x }, ys = good.map { $0.location.y }
        let r = CGRect(x: xs.min()!, y: ys.min()!, width: xs.max()! - xs.min()!, height: ys.max()! - ys.min()!)
        // joints as top-left fractions, used to seed mask tracking on the fingers rather than the sleeve
        let joints = good.map { [Double($0.location.x), Double(1 - $0.location.y)] }
        return ["box": box(r.insetBy(dx: -0.02, dy: -0.02)), "conf": Double(o.confidence), "points": good.count,
                "joints": joints]
    }
    out["faces"] = (faces.results ?? []).map { ["box": box($0.boundingBox), "conf": Double($0.confidence)] }
    out["humans"] = (humans.results ?? []).map { ["box": box($0.boundingBox), "conf": Double($0.confidence)] }
    out["animals"] = (animals.results ?? []).map { o -> [String: Any] in
        ["label": o.labels.first?.identifier ?? "", "box": box(o.boundingBox), "conf": Double(o.confidence)]
    }
    print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
}
