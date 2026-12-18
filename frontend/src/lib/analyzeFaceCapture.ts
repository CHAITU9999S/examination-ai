type PersonPresenceResult = { ok: true } | { ok: false; reason: string };
type FaceDetector = { estimateFaces: (input: HTMLCanvasElement, config?: { flipHorizontal?: boolean }) => Promise<Array<unknown>> };
let detectorPromise: Promise<FaceDetector> | null = null;
async function getPersonDetector(): Promise<FaceDetector> {
  if (!detectorPromise) {
    detectorPromise = (async () => {
      const tf = await import("@tensorflow/tfjs-core");
      await import("@tensorflow/tfjs-converter");
      await import("@tensorflow/tfjs-backend-webgl");
      await import("@tensorflow/tfjs-backend-cpu");
      await import("@mediapipe/face_mesh");
      let ready = false;
      try { ready = await tf.setBackend("webgl"); } catch { ready = false; }
      if (!ready) ready = await tf.setBackend("cpu");
      if (!ready) throw new Error("The person detector could not start on this device.");
      await tf.ready();
      const model = await import("@tensorflow-models/face-landmarks-detection");
      return model.createDetector(model.SupportedModels.MediaPipeFaceMesh, { runtime: "tfjs", maxFaces: 1, refineLandmarks: false });
    })().catch((error) => { detectorPromise = null; throw error; });
  }
  return detectorPromise;
}
export async function captureWebcamPhoto(video: HTMLVideoElement, stream: MediaStream): Promise<Blob> {
  if (!stream.getVideoTracks().some((track) => track.readyState === "live")) throw new Error("The camera is not active. Allow camera access and try again.");
  if (video.srcObject !== stream) video.srcObject = stream;
  await video.play();
  if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !video.videoWidth || !video.videoHeight) {
    await new Promise<void>((resolve, reject) => {
      let timeoutId: ReturnType<typeof setTimeout>;
      const cleanup = () => { clearTimeout(timeoutId); video.removeEventListener("loadeddata", checkFrame); video.removeEventListener("canplay", checkFrame); video.removeEventListener("playing", checkFrame); };
      const checkFrame = () => { if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && video.videoWidth > 0 && video.videoHeight > 0) { cleanup(); resolve(); } };
      timeoutId = setTimeout(() => { cleanup(); reject(new Error("The camera is connected, but no photo frame arrived. Keep the camera preview open and try again.")); }, 8000);
      video.addEventListener("loadeddata", checkFrame); video.addEventListener("canplay", checkFrame); video.addEventListener("playing", checkFrame); checkFrame();
    });
  }
  const canvas = document.createElement("canvas"); canvas.width = video.videoWidth; canvas.height = video.videoHeight;
  const context = canvas.getContext("2d"); if (!context) throw new Error("Unable to capture a webcam photo on this device.");
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise<Blob>((resolve, reject) => canvas.toBlob((photo) => photo ? resolve(photo) : reject(new Error("Unable to create the webcam photo. Please try again.")), "image/jpeg", 0.82));
}
export function preloadPersonDetector(): void { void getPersonDetector().catch(() => undefined); }
/** Entry and exit photos only verify that an image exists and a person is visible. */
export async function checkPersonInPhoto(photo: Blob): Promise<PersonPresenceResult> {
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  try {
    const timeout = new Promise<never>((_, reject) => { timeoutId = setTimeout(() => reject(new Error("Person check timed out. Please retake the photo.")), 12000); });
    const check = (async (): Promise<PersonPresenceResult> => {
      const bitmap = await createImageBitmap(photo);
      try {
        if (!bitmap.width || !bitmap.height) throw new Error("The photo is empty. Please retake it.");
        const canvas = document.createElement("canvas"); const scale = Math.min(1, 480 / Math.max(bitmap.width, bitmap.height));
        canvas.width = Math.max(1, Math.round(bitmap.width * scale)); canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const context = canvas.getContext("2d"); if (!context) throw new Error("Unable to read the captured photo. Please retake it.");
        context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const faces = await (await getPersonDetector()).estimateFaces(canvas, { flipHorizontal: false });
        return faces.length > 0 ? { ok: true } : { ok: false, reason: "No person was detected in the photo. Please make sure you are visible and retake it." };
      } finally {
        bitmap.close();
      }
    })();
    return await Promise.race([check, timeout]);
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : "The photo could not be checked. Please retake it." };
  } finally { if (timeoutId) clearTimeout(timeoutId); }
}
