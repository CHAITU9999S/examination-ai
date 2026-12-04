"use client";

import {
  useEffect,
  useId,
  useState,
  useRef,
  type ChangeEvent,
  type DragEvent,
} from "react";

interface ImageUploadProps {
  onFileSelect: (file: File | null) => void;
  maxSizeMB?: number;
  disabled?: boolean;
  acceptedTypes?: string[];
}

const DEFAULT_ACCEPTED_TYPES = [
  "image/jpeg",
  "image/png",
  "image/webp",
  "image/tiff",
  "image/bmp",
];

export default function ImageUpload({
  onFileSelect,
  maxSizeMB = 10,
  disabled = false,
  acceptedTypes = DEFAULT_ACCEPTED_TYPES,
}: ImageUploadProps) {
  const inputId = useId().replace(/:/g, "");
  const cameraInputId = `${inputId}-camera`;
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [error, setError] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [cameraStream, setCameraStream] = useState<MediaStream | null>(null);
  const [cameraBusy, setCameraBusy] = useState(false);
  const cameraVideoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    if (cameraVideoRef.current && cameraStream) {
      cameraVideoRef.current.srcObject = cameraStream;
      void cameraVideoRef.current.play().catch(() => undefined);
    }
  }, [cameraStream]);

  useEffect(() => () => {
    cameraStream?.getTracks().forEach((track) => track.stop());
  }, [cameraStream]);

  async function openLiveCamera() {
    setError("");
    if (typeof window === "undefined" || !window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      setError("Live camera capture needs a secure HTTPS connection and a supported browser. You can still use Take photo.");
      return;
    }
    try {
      setCameraBusy(true);
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
      });
      setCameraStream(stream);
    } catch (cameraError) {
      setError(cameraError instanceof Error ? cameraError.message : "Unable to open the device camera.");
    } finally {
      setCameraBusy(false);
    }
  }

  function closeLiveCamera() {
    cameraStream?.getTracks().forEach((track) => track.stop());
    setCameraStream(null);
  }

  function captureLiveCameraPhoto() {
    const video = cameraVideoRef.current;
    if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
      setError("The camera image is not ready yet. Please try again.");
      return;
    }
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const context = canvas.getContext("2d");
    if (!context) {
      setError("Unable to capture an image on this device.");
      return;
    }
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((blob) => {
      if (!blob) {
        setError("Unable to create the answer image. Please try again.");
        return;
      }
      acceptFile(new File([blob], `handwritten-answer-${Date.now()}.jpg`, { type: "image/jpeg" }));
      closeLiveCamera();
    }, "image/jpeg", 0.9);
  }

  useEffect(() => {
    if (!selectedFile) {
      setPreviewUrl("");
      return;
    }

    const objectUrl = URL.createObjectURL(selectedFile);
    setPreviewUrl(objectUrl);

    return () => URL.revokeObjectURL(objectUrl);
  }, [selectedFile]);

  function acceptFile(file: File | undefined | null) {
    if (!file) return;

    setError("");

    if (!acceptedTypes.includes(file.type)) {
      setSelectedFile(null);
      onFileSelect(null);
      setError("Unsupported image format. Please select a supported image.");
      return;
    }

    if (file.size === 0) {
      setSelectedFile(null);
      onFileSelect(null);
      setError("The selected file is empty.");
      return;
    }

    if (file.size > maxSizeMB * 1024 * 1024) {
      setSelectedFile(null);
      onFileSelect(null);
      setError(`Image size must not exceed ${maxSizeMB} MB.`);
      return;
    }

    setSelectedFile(file);
    onFileSelect(file);
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    acceptFile(event.target.files?.[0]);
    event.target.value = "";
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    if (!disabled) setIsDragging(true);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setIsDragging(false);
    if (disabled) return;
    acceptFile(event.dataTransfer.files?.[0]);
  }

  function removeFile() {
    setSelectedFile(null);
    setError("");
    onFileSelect(null);

    const fileInput = document.getElementById(
      inputId
    ) as HTMLInputElement | null;
    const cameraInput = document.getElementById(
      cameraInputId
    ) as HTMLInputElement | null;

    if (fileInput) fileInput.value = "";
    if (cameraInput) cameraInput.value = "";
  }

  return (
    <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5">
      <div>
        <h3 className="text-lg font-semibold text-slate-900">
          Upload Answer Image
        </h3>
        <p className="mt-1 text-sm text-slate-500">
          Upload a clear photograph or scan of your handwritten answer.
        </p>
      </div>

      <div
        onDragOver={handleDragOver}
        onDragLeave={() => setIsDragging(false)}
        onDrop={handleDrop}
        className={`flex min-h-36 flex-col items-center justify-center rounded-xl border-2 border-dashed p-5 text-center transition ${isDragging ? "border-blue-600 bg-blue-50" : "border-slate-300 bg-slate-50"} ${disabled ? "cursor-not-allowed opacity-50" : ""}`}
      >
        <span className="text-3xl" aria-hidden="true">
          <svg
            xmlns="http://www.w3.org/2000/svg"
            width="36"
            height="36"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M12 16V4" />
            <path d="m7 9 5-5 5 5" />
            <path d="M20 16.5v2A1.5 1.5 0 0 1 18.5 20h-13A1.5 1.5 0 0 1 4 18.5v-2" />
          </svg>
        </span>

        <span className="mt-2 text-sm font-semibold text-slate-700">
          Drag and drop an image here
        </span>
        <span className="mt-1 text-xs text-slate-500">
          JPEG, PNG, WEBP, TIFF or BMP · Maximum {maxSizeMB} MB
        </span>

        <div className="mt-4 flex flex-wrap justify-center gap-3">
          <label
            htmlFor={inputId}
            className={`cursor-pointer rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-500 ${disabled ? "pointer-events-none opacity-50" : ""}`}
          >
            Choose from device
          </label>
          <button
            type="button"
            onClick={() => void openLiveCamera()}
            disabled={disabled || cameraBusy || Boolean(cameraStream)}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
          >
            {cameraBusy ? "Opening camera..." : "Open live camera"}
          </button>
          <label
            htmlFor={cameraInputId}
            className={`cursor-pointer rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-100 ${disabled ? "pointer-events-none opacity-50" : ""}`}
          >
            Take photo
          </label>
        </div>

        <input
          id={inputId}
          type="file"
          accept={acceptedTypes.join(",")}
          onChange={handleFileChange}
          disabled={disabled}
          className="sr-only"
        />
        <input
          id={cameraInputId}
          type="file"
          accept="image/*"
          capture="environment"
          onChange={handleFileChange}
          disabled={disabled}
          className="sr-only"
        />
      </div>

      {cameraStream && (
        <div className="space-y-3 rounded-xl border border-blue-200 bg-blue-50 p-3">
          <video ref={cameraVideoRef} autoPlay muted playsInline className="max-h-72 w-full rounded-lg bg-slate-950 object-contain" aria-label="Live camera preview for handwritten answer" />
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={captureLiveCameraPhoto} disabled={disabled} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">Capture photo</button>
            <button type="button" onClick={closeLiveCamera} className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700">Close camera</button>
          </div>
        </div>
      )}

      {error && (
        <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}

      {selectedFile && (
        <div className="space-y-3 rounded-lg border border-green-200 bg-green-50 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="break-all text-sm font-semibold text-slate-800">
                {selectedFile.name}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {(selectedFile.size / (1024 * 1024)).toFixed(2)} MB
              </p>
            </div>
            <button
              type="button"
              onClick={removeFile}
              disabled={disabled}
              className="rounded-lg px-3 py-2 text-sm font-medium text-red-600 hover:bg-red-100 disabled:opacity-50"
            >
              Remove
            </button>
          </div>

          {previewUrl &&
            selectedFile.type !== "image/tiff" &&
            selectedFile.type !== "image/bmp" && (
              <div>
                <p className="mb-2 text-xs font-medium text-slate-600">
                  Image Preview
                </p>
                <img
                  src={previewUrl}
                  alt="Selected examination answer preview"
                  className="max-h-72 w-full rounded-lg border border-slate-200 bg-white object-contain"
                />
              </div>
            )}

          <p className="text-xs font-medium text-green-700">
            Image selected. Use the upload button in the examination form to send it for OCR and examiner review.
          </p>
        </div>
      )}
    </section>
  );
}
