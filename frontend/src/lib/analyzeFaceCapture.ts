type FaceAnalysisResult = { ok: true } | { ok: false; reason: string };

let detectorPromise: Promise<{
  estimateFaces: (input: HTMLCanvasElement, config?: { flipHorizontal?: boolean }) => Promise<Array<{
    keypoints: Array<{ x: number; y: number }>;
    box?: { xMin: number; yMin: number; xMax: number; yMax: number };
  }>>;
}> | null = null;

async function getFaceDetector() {
  if (!detectorPromise) {
    detectorPromise = (async () => {
      const tf = await import("@tensorflow/tfjs-core");
      await import("@tensorflow/tfjs-converter");
      await import("@tensorflow/tfjs-backend-webgl");
      await import("@tensorflow/tfjs-backend-cpu");
      await import("@mediapipe/face_mesh");
      let ready = false;
      try {
        ready = await tf.setBackend("webgl");
      } catch {
        ready = false;
      }
      if (!ready) ready = await tf.setBackend("cpu");
      if (!ready) throw new Error("The photo analyser could not start on this device.");
      await tf.ready();
      const model = await import("@tensorflow-models/face-landmarks-detection");
      return model.createDetector(model.SupportedModels.MediaPipeFaceMesh, {
        runtime: "tfjs",
        maxFaces: 2,
        // Iris refinement is not used by the required face-frame checks; disabling it reduces mobile inference work.
        refineLandmarks: false,
      });
    })().catch((error) => {
      detectorPromise = null;
      throw error;
    });
  }
  if (!detectorPromise) throw new Error("The photo analyser could not start on this device.");
  return detectorPromise;
}

function getImageQualityReason(data: Uint8ClampedArray, width: number, height: number): string | null {
  let brightnessTotal = 0;
  let samples = 0;
  const gray = new Uint8Array(width * height);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const offset = (y * width + x) * 4;
      const value = Math.round(
        data[offset] * 0.299 + data[offset + 1] * 0.587 + data[offset + 2] * 0.114
      );
      gray[y * width + x] = value;
      if ((x % 4 === 0) && (y % 4 === 0)) {
        brightnessTotal += value;
        samples += 1;
      }
    }
  }

  const averageBrightness = samples ? brightnessTotal / samples : 0;
  if (averageBrightness < 38) return "The photo is too dark. Improve the lighting and retake it.";
  if (averageBrightness > 225) return "The photo is too bright. Reduce the light and retake it.";

  let laplacianTotal = 0;
  let laplacianSquaredTotal = 0;
  let blurSamples = 0;
  for (let y = 1; y < height - 1; y += 3) {
    for (let x = 1; x < width - 1; x += 3) {
      const index = y * width + x;
      const laplacian =
        gray[index - 1] + gray[index + 1] +
        gray[index - width] + gray[index + width] -
        4 * gray[index];
      laplacianTotal += laplacian;
      laplacianSquaredTotal += laplacian * laplacian;
      blurSamples += 1;
    }
  }
  const mean = blurSamples ? laplacianTotal / blurSamples : 0;
  const variance = blurSamples
    ? laplacianSquaredTotal / blurSamples - mean * mean
    : 0;
  if (variance < 18) return "The photo is blurry. Hold the camera steady and retake it.";
  return null;
}

async function analyzeFaceCaptureWithinDeadline(photo: Blob): Promise<FaceAnalysisResult> {
  let bitmap: ImageBitmap | null = null;
  try {
    bitmap = await createImageBitmap(photo);
    const canvas = document.createElement("canvas");
    // Face verification does not need full camera resolution. Downscaling cuts
    // image-quality scanning and model inference time on lower-end phones.
    const scale = Math.min(1, 480 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) return { ok: false, reason: "Unable to analyse the captured photo. Please retake it." };
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);

    const qualityReason = getImageQualityReason(
      context.getImageData(0, 0, canvas.width, canvas.height).data,
      canvas.width,
      canvas.height
    );
    if (qualityReason) return { ok: false, reason: qualityReason };

    const detector = await getFaceDetector();
    const faces = await detector.estimateFaces(canvas, { flipHorizontal: false });
    if (faces.length === 0) return { ok: false, reason: "No face detected. Please retake your photo." };
    if (faces.length > 1) return { ok: false, reason: "Multiple faces detected. Only the student should be visible." };

    const face = faces[0];
    const points = face.keypoints || [];
    const validPoints = points.filter((point) =>
      Number.isFinite(point.x) &&
      Number.isFinite(point.y) &&
      point.x >= 0 && point.x <= canvas.width &&
      point.y >= 0 && point.y <= canvas.height
    );
    // Internal landmark-confidence threshold. This value is not displayed in the website UI.
    const confidence = points.length ? validPoints.length / points.length : 0;
    if (confidence < 0.72) {
      return { ok: false, reason: "The face is not clearly visible. Please retake your photo." };
    }

    const box = face.box;
    if (!box || box.xMin <= 1 || box.yMin <= 1 || box.xMax >= canvas.width - 1 || box.yMax >= canvas.height - 1) {
      return { ok: false, reason: "Keep your full face inside the camera frame and retake the photo." };
    }

    const essentialLandmarks = [1, 33, 263, 13, 14, 61, 291];
    if (essentialLandmarks.some((index) => {
      const point = points[index];
      return !point || !Number.isFinite(point.x) || !Number.isFinite(point.y) ||
        point.x < 0 || point.x > canvas.width || point.y < 0 || point.y > canvas.height;
    })) {
      return { ok: false, reason: "Part of the face appears covered or unclear. Please retake your photo." };
    }

    return { ok: true };
  } catch {
    return { ok: false, reason: "The photo could not be analysed. Check the camera and retake it." };
  } finally {
    bitmap?.close();
  }
}

export function preloadFaceCaptureAnalyzer(): void {
  // Start model and TensorFlow backend initialization while the camera preview is open.
  void getFaceDetector().catch(() => undefined);
}

export async function analyzeFaceCapture(photo: Blob): Promise<FaceAnalysisResult> {
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  const timeoutResult = new Promise<FaceAnalysisResult>((resolve) => {
    timeoutId = setTimeout(() => {
      resolve({
        ok: false,
        reason: "Photo analysis took too long. Please try capturing the photo again.",
      });
    }, 15000);
  });

  try {
    // The student gets the analysis result within fifteen seconds at most.
    return await Promise.race([
      analyzeFaceCaptureWithinDeadline(photo),
      timeoutResult,
    ]);
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}
