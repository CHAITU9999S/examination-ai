"use client";
import { formatISTDateTime } from "@/lib/utils";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import WebcamPreview from "@/components/WebcamPreview";
import { captureWebcamPhoto, checkPersonInPhoto, preloadPersonDetector } from "@/lib/analyzeFaceCapture";
import FaceProctoring from "@/components/FaceProctoring";
import ImageUpload from "@/components/ImageUpload";
import ActionProgressBar from "@/components/ActionProgressBar";
import { useProctoring } from "@/hooks/useProctoring";
import { useWebSocket } from "@/hooks/useWebSocket";
import proctoringService from "@/services/proctoringService";
import { useParams, useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function getProctoringLimitUsageStyle(count: number, limit: number) {
  // Each indicator is normalized against its own configured maximum.
  // 0 used = dark green; maximum reached = dark red.
  const progress = limit > 0 ? Math.min(1, Math.max(0, count / limit)) : 0;
  const green = [20, 83, 45];
  const red = [127, 29, 29];
  const channels = green.map((start, index) =>
    Math.round(start + (red[index] - start) * progress)
  );
  return {
    backgroundColor: `rgb(${channels[0]}, ${channels[1]}, ${channels[2]})`,
    borderColor: `rgb(${Math.max(0, channels[0] - 8)}, ${Math.max(0, channels[1] - 8)}, ${Math.max(0, channels[2] - 8)})`,
    color: "#ffffff",
  };
}

async function fetchWithTransientRetry(
  input: RequestInfo | URL,
  init?: RequestInit,
  attempts = 3,
): Promise<Response> {
  let lastError: unknown;
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    try {
      const response = await fetch(input, init);
      if (![502, 503, 504].includes(response.status) || attempt === attempts - 1) return response;
    } catch (error) {
      lastError = error;
      if (!(error instanceof TypeError) || attempt === attempts - 1) throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, attempt === 0 ? 250 : 650));
  }
  throw lastError instanceof Error ? lastError : new Error("The examination server is temporarily unavailable.");
}

function getRequestErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof TypeError && /fetch/i.test(error.message)) {
    return "Could not connect to the ExamGuard AI server. Check your internet connection and try again.";
  }
  return error instanceof Error ? error.message : fallback;
}

function getApiErrorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object") {
    const value = detail as { message?: unknown; detail?: unknown };
    if (typeof value.message === "string") return value.message;
    if (typeof value.detail === "string") return value.detail;
  }
  return fallback;
}

interface ExamOption {
  id: number;
  option_text: string;
}

interface ExamQuestion {
  id: number;
  question_text: string;
  question_type: string;
  marks: number;
  options?: ExamOption[];
  question_image_available?: boolean;
  question_time_limit_seconds?: number | null;
}

interface ExamPaper {
  session_id: number;
  remaining_seconds?: number | null;
  exam_id?: number;
  exam_title?: string;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  duration_minutes?: number | null;
  questions: ExamQuestion[];
  proctoring_enabled?: boolean;
  gaze_tracking_sensitivity?: number | null;
  max_tab_switch_warnings?: number | null;
  suspicious_activity_limits?: Record<string, number>;
  suspicious_activity_enabled?: Record<string, boolean>;
  proctoring_activity_counts?: Record<string, number>;
  is_paused?: boolean;
  current_question_index?: number;
  visited_question_ids?: number[];
  status?: string;
  prestart_stage?: string;
  face_captured?: boolean;
  exam_summary?: {
    exam_title: string; subject?: string | null; creator_name: string; creator_role?: string | null;
    assigned_by_name?: string | null; assigned_by_role?: string | null; student_name: string;
    student_email?: string | null; student_department?: string | null; total_questions: number;
    question_type_breakdown: Record<string, number>;
    marking_scheme: Array<{ question_type: string; difficulty: string; count: number; positive_marks_per_question: number; negative_marks_per_question: number }>;
    duration_minutes: number | null; maximum_marks: number;
    negative_marking_enabled: boolean; total_possible_negative_marks: number;
    proctoring_enabled: boolean; randomize_questions: boolean;
    scheduled_start?: string | null; scheduled_end?: string | null;
    max_tab_switch_warnings?: number | null; gaze_tracking_sensitivity?: number | null;
    suspicious_activity_limits?: Record<string, number>;
    instructions?: string[] | string;
  };
}

interface SavedAnswer {
  answer_text: string;
}

export default function StudentExamPage() {
  const params = useParams<{ sessionId: string }>();
  const router = useRouter();

  const sessionId = String(params.sessionId || "");

  const [paper, setPaper] = useState<ExamPaper | null>(null);
  useEffect(() => {
    if (paper?.suspicious_activity_enabled?.text_selection_attempt === false) return;
    const preventUnwantedSelection = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("textarea, input, [contenteditable='true']")) return;
      event.preventDefault();
    };
    document.addEventListener("selectstart", preventUnwantedSelection);
    return () => document.removeEventListener("selectstart", preventUnwantedSelection);
  }, [paper?.suspicious_activity_enabled]);

  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [currentIndex, setCurrentIndex] = useState(0);
  const [savedAnswerQuestionIds, setSavedAnswerQuestionIds] = useState<number[]>([]);
  const [visitedQuestionIds, setVisitedQuestionIds] = useState<number[]>([]);
  const [flaggedQuestionIds, setFlaggedQuestionIds] = useState<number[]>([]);
  const [firstViolation, setFirstViolation] = useState<{ event_type: string; description: string } | null>(null);
  const [showQuestionDrawer, setShowQuestionDrawer] = useState(false);
  const [fullscreenReentryRequired, setFullscreenReentryRequired] = useState(false);
  const [fullscreenSupported, setFullscreenSupported] = useState(true);
  const [remainingSeconds, setRemainingSeconds] = useState<number | null>(null);
  const [questionRemainingSeconds, setQuestionRemainingSeconds] = useState<number | null>(null);
  const [questionTimerLocked, setQuestionTimerLocked] = useState(false);
  const [isPaused, setIsPaused] = useState(false);
  const [pauseBusy, setPauseBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setErrorState] = useState("");

  // A second device login invalidates this exam token. Clear this browser's
  // credentials and return to login as soon as the server reports replacement.
  const setError = useCallback((message: string) => {
    const normalizedMessage = message.toLowerCase();
    const examSessionWasReplaced = normalizedMessage.includes(
      "exam refresh token is invalid or has already been rotated"
    );
    const accountWasSignedOutElsewhere = normalizedMessage.includes(
      "signed out because your account was used to sign in on another device"
    );
    if (examSessionWasReplaced || accountWasSignedOutElsewhere) {
      if (accountWasSignedOutElsewhere) {
        localStorage.removeItem("examguard_access_token");
        localStorage.removeItem("examguard_user");
      }
      for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
        const key = sessionStorage.key(index);
        if (
          key &&
          (
            key.startsWith("examguard_exam_token_") ||
            key.startsWith("examguard_exam_refresh_") ||
            key.startsWith("examguard_exam_id_")
          )
        ) {
          sessionStorage.removeItem(key);
        }
      }
      router.replace(
        examSessionWasReplaced
          ? "/student/exams?reason=exam_session_replaced"
          : "/login?reason=session_replaced"
      );
      return;
    }
    setErrorState(message);
  }, [router]);

  const showBlockedNotice = useCallback((detail: unknown) => {
    if (!detail || typeof detail !== "object") return false;
    const data = detail as {
      code?: string; blocked?: boolean; exam_title?: string; activity_type?: string;
      reason?: string; creator?: { name?: string; email?: string | null };
      creator_name?: string | null; creator_email?: string | null;
      request_status?: string;
      event_details?: { count?: number; limit?: number; event_description?: string };
    };
    if (data.code !== "EXAM_ACCESS_BLOCKED" && data.blocked !== true) return false;
    setBlockNotice({
      blocked: true, exam_title: data.exam_title || paper?.exam_title || "Examination",
      activity_type: data.activity_type || "suspicious_activity",
      reason: data.reason || "The examination was blocked due to suspicious activity. Contact the examination creator to request permission to resume.",
      creator: data.creator || { name: data.creator_name || undefined, email: data.creator_email || null },
      event_details: data.event_details,
      status: data.request_status || undefined,
    });
    setIsPaused(true);
    setErrorState("");
    setMessage("");
    setFirstViolation(null);
    setShowQuestionDrawer(false);
    setShowSubmitConfirmation(false);
    submittedRef.current = true;
    return true;
  }, [paper?.exam_title]);

  const [message, setMessage] = useState("");
  const [activityWarnings, setActivityWarnings] = useState<Array<{ id: string; type: string; count: number; limit: number | null; details: string; timestamp: string }>>([]);
  const [blockNotice, setBlockNotice] = useState<{ exam_title?: string; activity_type?: string; reason?: string; creator?: { name?: string; email?: string | null }; event_details?: { count?: number; limit?: number; event_description?: string }; status?: string; blocked?: boolean } | null>(null);
  const blockedReturnButtonRef = useRef<HTMLButtonElement | null>(null);
  const [showSubmitConfirmation, setShowSubmitConfirmation] =
    useState(false);
  const [cameraStream, setCameraStream] = useState<MediaStream | null>(null);
  const [examAccessToken, setExamAccessToken] = useState<string | null>(null);
  const [faceVerified, setFaceVerified] = useState(false);
  const [uploadedImageQuestionIds, setUploadedImageQuestionIds] = useState<number[]>([]);
  const [questionImageUrls, setQuestionImageUrls] = useState<Record<number, string>>({});
  const [pendingImageFiles, setPendingImageFiles] = useState<Record<number, File>>({});
  const [imageUploading, setImageUploading] = useState(false);
  const [websocketStatus, setWebsocketStatus] = useState("disconnected");
  const previousWebsocketStatusRef = useRef("disconnected");
  const [prestartStage, setPrestartStage] = useState("face_capture");
  const [faceCaptured, setFaceCaptured] = useState(false);
  const [faceCaptureBusy, setFaceCaptureBusy] = useState(false);
  const [facePhotoAnalysisStatus, setFacePhotoAnalysisStatus] = useState<"idle" | "analyzing" | "passed" | "failed">("idle");
  const [showFinalPhotoCapture, setShowFinalPhotoCapture] = useState(false);
  const [pendingFinalPhoto, setPendingFinalPhoto] = useState<Blob | null>(null);
  const [pendingFinalPhotoUrl, setPendingFinalPhotoUrl] = useState("");
  const [finalPhotoAnalysisStatus, setFinalPhotoAnalysisStatus] = useState<"idle" | "analyzing" | "passed" | "failed">("idle");
  const [finalFaceCaptureBusy, setFinalFaceCaptureBusy] = useState(false);
  const [finalFacePhotoSaved, setFinalFacePhotoSaved] = useState(false);
  const [pendingFacePhoto, setPendingFacePhoto] = useState<Blob | null>(null);
  const [pendingFacePhotoUrl, setPendingFacePhotoUrl] = useState("");
  const [summarySecondsUntilContinue, setSummarySecondsUntilContinue] = useState(60);
  const [summarySecondsUntilAutoContinue, setSummarySecondsUntilAutoContinue] = useState(120);
  const [startWindowSecondsRemaining, setStartWindowSecondsRemaining] = useState<number | null>(null);
  const [showCameraPreview, setShowCameraPreview] = useState(true);
  const captureVideoRef = useRef<HTMLVideoElement | null>(null);
  const examRootRef = useRef<HTMLElement | null>(null);
  const monitoringMetricsRef = useRef({
    monitoring_seconds: 0,
    face_present_seconds: 0,
    multiple_face_seconds: 0,
    face_missing_seconds: 0,
    gaze_measured_seconds: 0,
    gaze_on_screen_seconds: 0,
    gaze_away_seconds: 0,
  });
  const activityEnabled = paper?.suspicious_activity_enabled ?? {};
  const isActivityEnabled = (eventType: string) => activityEnabled[eventType] !== false;

  const handleMonitoringSample = useCallback((sample: {
    face_present: boolean;
    multiple_faces: boolean;
    gaze_measured: boolean;
    gaze_on_screen: boolean;
  }) => {
    const metrics = monitoringMetricsRef.current;
    metrics.monitoring_seconds += 1;
    if (activityEnabled.face_not_detected !== false) {
      if (sample.face_present) metrics.face_present_seconds += 1;
      if (!sample.face_present && !sample.multiple_faces) metrics.face_missing_seconds += 1;
    }
    if (activityEnabled.multiple_faces !== false && sample.multiple_faces) metrics.multiple_face_seconds += 1;
    if (activityEnabled.gaze_away !== false && sample.gaze_measured) {
      metrics.gaze_measured_seconds += 1;
      if (sample.gaze_on_screen) metrics.gaze_on_screen_seconds += 1;
      else metrics.gaze_away_seconds += 1;
    }
  }, [activityEnabled]);


  const answersRef = useRef<Record<number, string>>({});
  const submittedRef = useRef(false);
  const firstViolationShownRef = useRef(false);
  const saveTimeoutsRef = useRef<Record<number, ReturnType<typeof setTimeout>>>({});
  const savePromisesRef = useRef<Record<number, Promise<boolean>>>({});
  // Keep unsaved answers in memory while the exam page stays open so they can
  // be retried after the server connection returns.
  const pendingAnswerWritesRef = useRef<Record<number, string>>({});
  const refreshInFlightRef = useRef(false);
  const prestartCheckInFlightRef = useRef(false);
  const activePaperLoadedRef = useRef(false);
  const fullscreenExitLoggedRef = useRef(false);
  const flushCurrentQuestionRef = useRef<() => Promise<boolean>>(async () => true);
  const navigationInFlightRef = useRef(false);

  const examTokenKey = `examguard_exam_token_${sessionId}`;
  const examRefreshTokenKey = `examguard_exam_refresh_${sessionId}`;
  const examIdKey = `examguard_exam_id_${sessionId}`;

  const getExamToken = useCallback(() => {
    return sessionStorage.getItem(examTokenKey);
  }, [examTokenKey]);

  const getHeaders = useCallback(() => {
    const token = getExamToken();

    if (!token) {
      router.replace("/student/exams");
      return null;
    }

    return {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };
  }, [getExamToken, router]);

  const refreshExamAccessToken = useCallback(async () => {
    if (refreshInFlightRef.current) return;

    const refreshToken = sessionStorage.getItem(examRefreshTokenKey);
    if (!refreshToken) return;

    refreshInFlightRef.current = true;
    try {
      const response = await fetchWithTransientRetry(
        `${API_URL}/exam-sessions/refresh/${sessionId}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: refreshToken }),
          cache: "no-store",
        }
      );
      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(data.detail || "Unable to renew the examination session token.");
      }
      if (
        typeof data.access_token !== "string" ||
        typeof data.refresh_token !== "string"
      ) {
        throw new Error("The server returned an invalid token refresh response.");
      }

      sessionStorage.setItem(examTokenKey, data.access_token);
      sessionStorage.setItem(examRefreshTokenKey, data.refresh_token);
      setExamAccessToken(data.access_token);
    } catch (refreshError) {
      setError(getRequestErrorMessage(refreshError, "Unable to renew the examination session token."));
    } finally {
      refreshInFlightRef.current = false;
    }
  }, [examRefreshTokenKey, examTokenKey, sessionId, setError]);

  const handleProctoringEvent = useCallback((event: {
    event_type: "tab_switch" | "window_blur" | "window_focus" | "face_not_detected" | "multiple_faces" | "gaze_away" | "suspicious_movement" | "webcam_error" | "fullscreen_exit" | "context_menu_attempt" | "copy_attempt" | "cut_attempt" | "paste_attempt" | "text_selection_attempt";
    description: string;
    gaze_data?: Record<string, unknown> | null;
  }) => {
    if (!Number.isInteger(Number(sessionId)) || Number(sessionId) <= 0) return;
    if (activityEnabled[event.event_type] === false) return;

    const isVisibleViolation = ["face_not_detected", "multiple_faces", "gaze_away"].includes(event.event_type);
    if (isVisibleViolation && !firstViolationShownRef.current) {
      firstViolationShownRef.current = true;
      setFirstViolation({ event_type: event.event_type, description: event.description });
    }
    const submit = async () => {
      // Continuous proctoring sends derived signals only, never webcam frames.
      const result = await proctoringService.submitEvent(Number(sessionId), event) as {
        activity_count?: number; activity_limit?: number | null; blocked?: boolean; created_at?: string;
      };
      if (typeof result?.activity_count === "number") {
        const warningTimestamp = result.created_at || new Date().toISOString();
        setActivityWarnings((current) => [...current, {
          id: warningTimestamp + "-" + event.event_type + "-" + result.activity_count,
          type: event.event_type,
          count: result.activity_count as number,
          limit: typeof result.activity_limit === "number" && result.activity_limit > 0 ? result.activity_limit : null,
          details: event.description,
          timestamp: warningTimestamp,
        }]);
      }
      if (result?.blocked && paper?.exam_id) {
        const accountToken = localStorage.getItem("examguard_access_token");
        const statusResponse = await fetch(API_URL + "/unblock-requests/student/" + paper.exam_id, {
          headers: accountToken ? { Authorization: "Bearer " + accountToken } : {},
          cache: "no-store",
        });
        const blockData = await statusResponse.json().catch(() => ({}));
        showBlockedNotice(blockData?.blocked ? blockData : {
          ...blockData, blocked: true,
          activity_type: blockData?.activity_type || event.event_type,
          reason: blockData?.reason || event.description,
        });
      }
    };

    void submit().catch((requestError) => {
      setError(requestError instanceof Error ? requestError.message : "Unable to record a proctoring event.");
    });
  }, [activityEnabled, paper?.exam_id, sessionId, setError, showBlockedNotice]);

  useEffect(() => {
    const root = examRootRef.current;
    if (!root) return;
    const handleSelectionStart = (event: Event) => {
      const target = event.target;
      if (target instanceof HTMLElement && target.closest("input, textarea, [contenteditable='true']")) return;
      if (!isActivityEnabled("text_selection_attempt")) return;
      event.preventDefault();
      handleProctoringEvent({
        event_type: "text_selection_attempt",
        description: "Text selection attempt was blocked during the examination.",
      });
    };
    root.addEventListener("selectstart", handleSelectionStart);
    return () => root.removeEventListener("selectstart", handleSelectionStart);
  }, [handleProctoringEvent, paper?.status, prestartStage]);

  const proctoring = useProctoring({
    enabled: Boolean(paper?.status === "in_progress"),
    onEvent: handleProctoringEvent,
    maxTabWarnings: paper?.max_tab_switch_warnings ?? 3,
    enabledEvents: {
      tab_switch: isActivityEnabled("tab_switch"),
      window_blur: isActivityEnabled("window_blur"),
      face_not_detected: isActivityEnabled("face_not_detected"),
      multiple_faces: isActivityEnabled("multiple_faces"),
      gaze_away: isActivityEnabled("gaze_away"),
      suspicious_movement: isActivityEnabled("suspicious_movement"),
      webcam_error: isActivityEnabled("webcam_error"),
    },
    duplicateEventCooldownMs: 4000,
  });

  const handleCameraStream = useCallback((stream: MediaStream | null) => {
    setCameraStream(stream);
    if (!stream) setFaceVerified(false);
  }, []);
  useEffect(() => {
    // Warm the face model while the exam paper and camera are initializing,
    // rather than making the student wait after pressing Capture.
    preloadPersonDetector();
  }, []);

  useEffect(() => {
    if (captureVideoRef.current && cameraStream) {
      captureVideoRef.current.srcObject = cameraStream;
      void captureVideoRef.current.play().catch(() => undefined);
    } else if (captureVideoRef.current) {
      captureVideoRef.current.srcObject = null;
    }
  }, [cameraStream, prestartStage, paper?.status]);


  const uploadFaceCapture = useCallback(async (photo: Blob) => {
    if (faceCaptured) return;
    const token = getExamToken();
    if (!token) return;
    setFaceCaptureBusy(true);
    setError("");
    try {
      let response: Response | null = null;
      let lastNetworkError: unknown = null;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          response = await fetch(API_URL + "/exam-sessions/face-capture/" + sessionId, {
            method: "POST",
            headers: { Authorization: "Bearer " + token, "Content-Type": "image/jpeg" },
            body: photo,
            cache: "no-store",
          });
          break;
        } catch (networkError) {
          lastNetworkError = networkError;
          if (attempt < 2) {
            await new Promise((resolve) => setTimeout(resolve, 800 * (attempt + 1)));
          }
        }
      }

      if (!response) {
        // The server may have saved the image even if its response was lost.
        // Reconcile with the persisted session before asking the student to retry.
        const statusResponse = await fetch(API_URL + "/exam-sessions/prestart/" + sessionId, {
          headers: { Authorization: "Bearer " + token },
          cache: "no-store",
        });
        const statusData = await statusResponse.json().catch(() => ({}));
        if (!statusResponse.ok || !statusData.face_captured) {
          throw lastNetworkError instanceof Error
            ? lastNetworkError
            : new Error("The server connection was interrupted. Your photo is still available; please try confirming again.");
        }
        setFaceCaptured(true);
        setPendingFacePhoto(null);
        setPendingFacePhotoUrl("");
        setPrestartStage(statusData.stage || "summary");
        setSummarySecondsUntilContinue(Math.max(0, Number(statusData.summary_seconds_until_continue ?? 0)));
        setSummarySecondsUntilAutoContinue(Math.max(0, Number(statusData.summary_seconds_until_auto_continue ?? 0)));
        setMessage("Your photo was saved. The examination summary is ready.");
        return;
      }

      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to save the face capture.");
      setFaceCaptured(true);
      setPendingFacePhoto(null);
      setPendingFacePhotoUrl("");
      setPrestartStage("summary");
      setSummarySecondsUntilContinue(60);
      setSummarySecondsUntilAutoContinue(120);
      setPaper((current) => current ? { ...current, status: "not_started", prestart_stage: "summary", face_captured: true } : current);
      setMessage("Face capture saved. Your examination summary has started.");
    } catch (captureError) {
      setError(getRequestErrorMessage(captureError, "Unable to save the face capture. Please retry."));
    } finally {
      setFaceCaptureBusy(false);
    }
  }, [faceCaptured, getExamToken, sessionId, setError]);

  const handleFaceVerified = useCallback(() => {
    setFaceVerified(true);
  }, []);

  const handleCameraStatus = useCallback((status: "active" | "denied" | "unavailable" | "error") => {
    if (status !== "active") {
      proctoring.reportWebcamError(`Camera status: ${status}.`);
    }
  }, [proctoring.reportWebcamError]);

  const handleImageUpload = useCallback(async (questionId: number, file: File) => {
    const token = getExamToken();
    if (!token) return;
    const formData = new FormData();
    formData.append("question_id", String(questionId));
    formData.append("file", file);
    setImageUploading(true);
    setError("");
    setMessage("");
    try {
      const response = await fetch(`${API_URL}/answers/${sessionId}/upload`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: formData,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to upload answer image.");
      setUploadedImageQuestionIds((current) =>
        current.includes(questionId) ? current : [...current, questionId]
      );
      setSavedAnswerQuestionIds((current) => current.includes(questionId) ? current : [...current, questionId]);
      setPendingImageFiles((current) => {
        const next = { ...current };
        delete next[questionId];
        return next;
      });
      setMessage(data.ocr_completed
        ? "Image uploaded and text extracted for examiner review."
        : "Image uploaded. OCR is unavailable; examiner review is required.");
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : "Unable to upload answer image.");
    } finally {
      setImageUploading(false);
    }
  }, [getExamToken, sessionId]);

  const loadPaper = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const headers = getHeaders();
      if (!headers) return;

      const response = await fetchWithTransientRetry(
        `${API_URL}/exam-sessions/paper/session/${sessionId}`,
        {
          method: "GET",
          headers,
          cache: "no-store",
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to load examination paper."
        );
      }

      const questions = Array.isArray(data)
        ? data
        : data.questions;

      if (!Array.isArray(questions)) {
        throw new Error("Invalid examination paper received.");
      }

      const normalizedPaper: ExamPaper = {
        ...data,
        proctoring_enabled: true,
        exam_summary: data.exam_summary ? { ...data.exam_summary, proctoring_enabled: true } : data.exam_summary,
        session_id: Number(data.session_id || sessionId),
        questions,
      };

      if (normalizedPaper.exam_id) sessionStorage.setItem(examIdKey, String(normalizedPaper.exam_id));
      setPaper(normalizedPaper);
      // A fresh paper response is authoritative after an examiner unblock.
      // Discard in-memory warnings from the previous monitoring window so the
      // visible counters restart from the backend's post-unblock counts.
      setActivityWarnings([]);
      setVisitedQuestionIds(Array.isArray(normalizedPaper.visited_question_ids) ? normalizedPaper.visited_question_ids : []);
      setPrestartStage(normalizedPaper.prestart_stage || "face_capture");
      setFaceCaptured(Boolean(normalizedPaper.face_captured));
      setFaceVerified(Boolean(normalizedPaper.face_captured));
      if (normalizedPaper.status === "in_progress") activePaperLoadedRef.current = true;
      setRemainingSeconds(normalizedPaper.remaining_seconds === null || normalizedPaper.remaining_seconds === undefined ? null : Math.max(0, Number(normalizedPaper.remaining_seconds)));

      // Saved student-uploaded images are restored in one batch by the
      // answers endpoint during exam initialization. Avoid one extra request
      // per image-upload question here.
      setCurrentIndex(Math.max(0, Math.min(
        Number(normalizedPaper.current_question_index || 0),
        Math.max(0, questions.length - 1)
      )));
      setIsPaused(Boolean(normalizedPaper.is_paused));
    } catch (err) {
      activePaperLoadedRef.current = false;
      setError(getRequestErrorMessage(err, "Unable to load examination paper."));
    } finally {
      setLoading(false);
    }
  }, [examIdKey, getHeaders, sessionId]);

  useEffect(() => {
    if (!paper) return;

    const currentQuestion = paper.questions[currentIndex];
    if (!currentQuestion?.question_image_available) {
      setQuestionImageUrls({});
      return;
    }

    let cancelled = false;
    let createdUrl: string | null = null;
    const token = getExamToken();
    if (!token) return;
    fetch(
      `${API_URL}/answers/${sessionId}/questions/${currentQuestion.id}/image`,
      {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      }
    )
      .then(async (response) => {
        if (!response.ok) return null;
        return URL.createObjectURL(await response.blob());
      })
      .then((imageUrl) => {
        if (cancelled) {
          if (imageUrl) URL.revokeObjectURL(imageUrl);
          return;
        }
        createdUrl = imageUrl;
        setQuestionImageUrls(imageUrl ? { [currentQuestion.id]: imageUrl } : {});
      })
      .catch(() => {
        if (!cancelled) setQuestionImageUrls({});
      });

    return () => {
      cancelled = true;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [paper, currentIndex, getExamToken, sessionId]);

  const loadRemainingTime = useCallback(async () => {
    const headers = getHeaders();
    if (!headers) return;

    try {
      const response = await fetchWithTransientRetry(
        `${API_URL}/exam-sessions/time/${sessionId}`,
        {
          method: "GET",
          headers,
          cache: "no-store",
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to retrieve examination time."
        );
      }

      if (data.status === "not_started") {
        setRemainingSeconds(null);
        setIsPaused(false);
        setPrestartStage(data.prestart_stage || prestartStage);
        return;
      }
      if (data.remaining_seconds === null || data.remaining_seconds === undefined) {
        setRemainingSeconds(null);
        setIsPaused(Boolean(data.is_paused));
        return;
      }
      const seconds = Number(data.remaining_seconds ?? data.remaining_time_seconds ?? data.remaining_time);
      if (!Number.isFinite(seconds) || seconds < 0) {
        throw new Error("Invalid remaining-time response.");
      }

      setRemainingSeconds(Math.floor(seconds));
      setIsPaused(Boolean(data.is_paused));
    } catch (err) {
      setError(getRequestErrorMessage(err, "Unable to retrieve remaining time."));
    }
  }, [getHeaders, sessionId, prestartStage]);

  const loadPrestartStatus = useCallback(async () => {
    if (prestartCheckInFlightRef.current) return null;
    const headers = getHeaders();
    if (!headers) return null;
    prestartCheckInFlightRef.current = true;
    try {
      const response = await fetch(API_URL + "/exam-sessions/prestart/" + sessionId, { headers, cache: "no-store" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to check examination entry status.");
      setPrestartStage(data.stage || "in_progress");
      setFaceCaptured(Boolean(data.face_captured));
      if (data.face_captured) setFaceVerified(true);
      setSummarySecondsUntilContinue(Math.max(0, Number(data.summary_seconds_until_continue ?? 0)));
      setSummarySecondsUntilAutoContinue(Math.max(0, Number(data.summary_seconds_until_auto_continue ?? 0)));
      setStartWindowSecondsRemaining(data.start_window_seconds_remaining === null || data.start_window_seconds_remaining === undefined ? null : Math.max(0, Number(data.start_window_seconds_remaining)));
      if (data.status === "in_progress") {
        setRemainingSeconds(data.remaining_seconds === null || data.remaining_seconds === undefined ? null : Math.max(0, Number(data.remaining_seconds)));
        setPaper((current) => current ? { ...current, status: "in_progress" } : current);
        if (!activePaperLoadedRef.current) {
          activePaperLoadedRef.current = true;
          await loadPaper();
        }
      }
      return data.status || null;
    } catch (statusError) {
      setError(statusError instanceof Error ? statusError.message : "Unable to check examination entry status.");
      return null;
    } finally {
      prestartCheckInFlightRef.current = false;
    }
  }, [getHeaders, loadPaper, sessionId, setError]);

  const continueAfterSummary = useCallback(async () => {
    const headers = getHeaders();
    if (!headers) return;
    try {
      const response = await fetch(API_URL + "/exam-sessions/summary/continue/" + sessionId, { method: "POST", headers, cache: "no-store" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to continue from the examination summary.");
      setPrestartStage(data.stage || "start_window");
      setStartWindowSecondsRemaining(Math.max(0, Number(data.start_window_seconds_remaining ?? 0)));
      await loadPrestartStatus();
    } catch (continueError) {
      setError(continueError instanceof Error ? continueError.message : "Unable to continue.");
    }
  }, [getHeaders, loadPrestartStatus, sessionId, setError]);

  const requestExamFullscreen = useCallback(async (): Promise<boolean> => {
    if (typeof document === "undefined") return false;
    if (!document.fullscreenEnabled || !document.documentElement.requestFullscreen) {
      setFullscreenSupported(false);
      setFullscreenReentryRequired(false);
      return true;
    }
    try {
      await document.documentElement.requestFullscreen();
      fullscreenExitLoggedRef.current = false;
      setFullscreenReentryRequired(false);
      return true;
    } catch {
      setFullscreenReentryRequired(true);
      setError("Please allow full-screen mode to continue the examination.");
      return false;
    }
  }, [setError]);

  const confirmExamStart = useCallback(async () => {
    const fullscreenReady = await requestExamFullscreen();
    if (!fullscreenReady) return;
    const headers = getHeaders();
    if (!headers) return;
    try {
      const response = await fetch(API_URL + "/exam-sessions/confirm-start/" + sessionId, { method: "POST", headers, cache: "no-store" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to start the examination.");
      setPrestartStage("in_progress");
      setRemainingSeconds(data.remaining_seconds === null || data.remaining_seconds === undefined ? null : Math.max(0, Number(data.remaining_seconds)));
      await loadPaper();
      await loadRemainingTime();
      setMessage("The examination has started. Your timer is now running.");
    } catch (startError) {
      setError(startError instanceof Error ? startError.message : "Unable to start the examination.");
    }
  }, [getHeaders, loadPaper, loadRemainingTime, requestExamFullscreen, sessionId, setError]);

  const captureFacePhoto = useCallback(async () => {
    const video = captureVideoRef.current;
    const hasLiveCameraTrack = cameraStream?.getVideoTracks().some((track) => track.readyState === "live");
    if (!video || !cameraStream || !hasLiveCameraTrack) {
      setError("The camera is not ready. Allow camera access and keep the camera connected.");
      return;
    }

    setFacePhotoAnalysisStatus("analyzing");
    setError("");
    try {
      const photo = await captureWebcamPhoto(video, cameraStream);
      setPendingFacePhoto(photo);
      setPendingFacePhotoUrl(URL.createObjectURL(photo));
      const result = await checkPersonInPhoto(photo);
      if (result.ok) {
        setFacePhotoAnalysisStatus("passed");
        setError("");
      } else {
        setFacePhotoAnalysisStatus("failed");
        setError(result.reason);
      }
    } catch (captureError) {
      setFacePhotoAnalysisStatus("failed");
      setError(captureError instanceof Error ? captureError.message : "Unable to capture the webcam photo. Please try again.");
    }
  }, [cameraStream, setError]);

  const confirmFacePhoto = useCallback(() => {
    if (!pendingFacePhoto || facePhotoAnalysisStatus !== "passed") {
      setError("Capture a photo with a visible person before confirming.");
      return;
    }
    void uploadFaceCapture(pendingFacePhoto);
  }, [pendingFacePhoto, facePhotoAnalysisStatus, setError, uploadFaceCapture]);

  const retakeFacePhoto = useCallback(() => {
    setPendingFacePhoto(null);
    setPendingFacePhotoUrl("");
    setFacePhotoAnalysisStatus("idle");
    setError("");
  }, [setError]);

  useEffect(() => {
    return () => {
      if (pendingFacePhotoUrl) URL.revokeObjectURL(pendingFacePhotoUrl);
    };
  }, [pendingFacePhotoUrl]);

  useEffect(() => {
    return () => {
      if (pendingFinalPhotoUrl) URL.revokeObjectURL(pendingFinalPhotoUrl);
    };
  }, [pendingFinalPhotoUrl]);

  const loadQuestionTimer = useCallback(async (questionId: number) => {
    const headers = getHeaders();
    if (!headers) return;
    try {
      const response = await fetchWithTransientRetry(
        `${API_URL}/exam-sessions/${sessionId}/question-timer/${questionId}`,
        { method: "GET", headers, cache: "no-store" }
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to load question timer.");
      setQuestionRemainingSeconds(
        data.remaining_seconds === null || data.remaining_seconds === undefined
          ? null
          : Math.max(0, Number(data.remaining_seconds))
      );
      setQuestionTimerLocked(Boolean(data.is_locked));
    } catch (timerError) {
      setError(getRequestErrorMessage(timerError, "Unable to load question timer."));
    }
  }, [getHeaders, sessionId]);

  const pauseQuestionTimer = useCallback(async (questionId: number) => {
    const headers = getHeaders();
    if (!headers) throw new Error("Examination authentication is unavailable.");
    const response = await fetch(
      API_URL + "/exam-sessions/" + sessionId + "/question-timer/" + questionId + "/pause",
      { method: "POST", headers, cache: "no-store" }
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "Unable to pause the question timer.");
    if (data.remaining_seconds !== null && data.remaining_seconds !== undefined) {
      setQuestionRemainingSeconds(Math.max(0, Number(data.remaining_seconds)));
    }
    if (data.is_locked) setQuestionTimerLocked(true);
    return data;
  }, [getHeaders, sessionId]);

  const togglePause = useCallback(async () => {
    if (pauseBusy) return;
    // Fullscreen must be requested synchronously from the user's Resume click,
    // before the network request, or browsers may reject the fullscreen prompt.
    if (isPaused) {
      const fullscreenReady = await requestExamFullscreen();
      if (!fullscreenReady) return;
    }
    const headers = getHeaders();
    if (!headers) return;
    setPauseBusy(true);
    setError("");
    try {
      const currentQuestion = paper?.questions[currentIndex];
      if (!isPaused && currentQuestion) {
        const flushed = await flushCurrentQuestionRef.current();
        if (!flushed) return;
        if (currentQuestion.question_time_limit_seconds != null) {
          await pauseQuestionTimer(currentQuestion.id);
        }
      }
      const action = isPaused ? "resume" : "pause";
      const response = await fetch(
        `${API_URL}/exam-sessions/${action}/${sessionId}`,
        { method: "POST", headers }
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to change exam pause state.");
      setIsPaused(Boolean(data.is_paused));
      setRemainingSeconds(data.remaining_seconds === null || data.remaining_seconds === undefined ? null : Number(data.remaining_seconds));
      setMessage(data.message || (data.is_paused ? "Exam paused." : "Exam resumed."));
      if (!data.is_paused && currentQuestion?.question_time_limit_seconds != null) {
        void loadQuestionTimer(currentQuestion.id);
      }
    } catch (pauseError) {
      setError(pauseError instanceof Error ? pauseError.message : "Unable to change exam pause state.");
    } finally {
      setPauseBusy(false);
    }
  }, [getHeaders, isPaused, pauseBusy, sessionId, paper, currentIndex, pauseQuestionTimer, loadQuestionTimer, requestExamFullscreen, setError]);

  const saveAnswer = useCallback(async (
    questionId: number,
    answerText: string
  ) => {
    const headers = getHeaders();
    if (!headers) return false;

    pendingAnswerWritesRef.current[questionId] = answerText;

    try {
      const clearingAnswer = answerText.trim().length === 0;
      const response = await fetchWithTransientRetry(
        clearingAnswer
          ? `${API_URL}/answers/${sessionId}/${questionId}`
          : `${API_URL}/answers/${sessionId}`,
        {
          method: clearingAnswer ? "DELETE" : "POST",
          headers,
          ...(clearingAnswer ? {} : {
            body: JSON.stringify({
              question_id: questionId,
              answer_text: answerText,
            }),
          }),
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        if (showBlockedNotice(data.detail)) throw new Error("This examination is blocked.");
        throw new Error(getApiErrorMessage(data.detail, "Unable to save answer."));
      }

      if (pendingAnswerWritesRef.current[questionId] === answerText) {
        delete pendingAnswerWritesRef.current[questionId];
      }
      setSavedAnswerQuestionIds((current) => clearingAnswer
        ? current.filter((id) => id !== questionId)
        : current.includes(questionId) ? current : [...current, questionId]
      );
      setError("");
      return true;
    } catch (err) {
      setError(getRequestErrorMessage(err, "Unable to save answer."));
      throw err;
    } finally {
    }
  }, [getHeaders, sessionId, showBlockedNotice]);


  const saveCurrentQuestion = useCallback(async (): Promise<boolean> => {
    const question = paper?.questions[currentIndex];
    if (!question) return false;
    if (questionTimerLocked) return true;
    if (imageUploading) {
      setError("Please wait for the answer image upload to finish before moving on.");
      return false;
    }
    if (question.question_type === "image_upload") {
      if (pendingImageFiles[question.id] && !uploadedImageQuestionIds.includes(question.id)) {
        setError("Please upload the selected answer image before moving to another question.");
        return false;
      }
      return true;
    }
    const pendingTimeout = saveTimeoutsRef.current[question.id];
    if (pendingTimeout) {
      clearTimeout(pendingTimeout);
      delete saveTimeoutsRef.current[question.id];
    }
    const previousSave = savePromisesRef.current[question.id];
    const answerText = answersRef.current[question.id] || "";
    const wasSaved = savedAnswerQuestionIds.includes(question.id);
    if (!answerText.trim() && !wasSaved && !pendingTimeout && !previousSave) return true;
    try {
      if (previousSave) {
        const previousResult = await previousSave;
        if (previousResult === false) throw new Error("The previous answer save did not complete.");
        if (pendingAnswerWritesRef.current[question.id] !== answerText) return true;
      }
      if (!pendingTimeout && !previousSave && wasSaved &&
          pendingAnswerWritesRef.current[question.id] !== answerText) return true;
      const saved = await saveAnswer(question.id, answerText);
      return saved !== false;
    } catch {
      return false;
    }
  }, [paper, currentIndex, imageUploading, pendingImageFiles, uploadedImageQuestionIds, questionTimerLocked, savedAnswerQuestionIds, saveAnswer, setError]);

  useEffect(() => {
    flushCurrentQuestionRef.current = saveCurrentQuestion;
  }, [saveCurrentQuestion]);

  const handleQuestionNavigation = useCallback(async (nextIndex: number) => {
    if (!paper || nextIndex < 0 || nextIndex >= paper.questions.length) return;
    if (nextIndex === currentIndex) {
      setShowQuestionDrawer(false);
      return;
    }
    if (isPaused || submitting || navigationInFlightRef.current) return;
    navigationInFlightRef.current = true;
    try {
      if (!await saveCurrentQuestion()) return;
      const headers = getHeaders();
      if (!headers) return;
      const response = await fetchWithTransientRetry(API_URL + "/exam-sessions/progress/" + sessionId, {
        method: "PUT",
        headers,
        body: JSON.stringify({ current_question_index: nextIndex }),
        cache: "no-store",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        if (showBlockedNotice(data.detail)) return;
        throw new Error(getApiErrorMessage(data.detail, "Unable to save question navigation."));
      }
      setVisitedQuestionIds(Array.isArray(data.visited_question_ids) ? data.visited_question_ids : []);
      setCurrentIndex(nextIndex);
      setShowQuestionDrawer(false);
      setError("");
    } catch (navigationError) {
      setError(getRequestErrorMessage(navigationError, "Unable to move to that question."));
    } finally {
      navigationInFlightRef.current = false;
    }
  }, [paper, currentIndex, isPaused, submitting, saveCurrentQuestion, getHeaders, sessionId, setError, showBlockedNotice]);


  const submitExam = useCallback(async (automatic = false) => {
    if (submittedRef.current || submitting) return;

    submittedRef.current = true;
    setSubmitting(true);
    setError("");
    setMessage("");

    try {
      const headers = getHeaders();

      if (!headers) {
        submittedRef.current = false;
        return;
      }

      Object.values(saveTimeoutsRef.current).forEach(clearTimeout);
      saveTimeoutsRef.current = {};

      // Flush every written answer before submission. If the server has
      // already expired the session, automatic submission must still proceed;
      // the backend expiry workflow remains authoritative in that case.
      const pendingSaves = (isPaused ? [] : Object.entries(answersRef.current))
        .filter(([questionId]) =>
          paper?.questions.find((question) => question.id === Number(questionId))?.question_type !== "image_upload"
        )
        .map(async ([questionId, answerText]) => {
          const numericQuestionId = Number(questionId);
          const previousSave = savePromisesRef.current[numericQuestionId];
          if (previousSave) await previousSave;
          return saveAnswer(numericQuestionId, answerText);
        });

      const saveResults = await Promise.allSettled(pendingSaves);
      const saveFailed = saveResults.some(
        (result) =>
          result.status === "rejected" ||
          (result.status === "fulfilled" && result.value === false)
      );
      // Exam submission is independent of individual answer saves.
      // Best-effort saves above preserve pending work where possible, but a
      // missing or locked answer must never prevent manual submission.
      if (saveFailed && !automatic) {
        setMessage("Some answers could not be saved. The examination will still be submitted with the answers already stored.");
      }

      const response = await fetch(
        `${API_URL}/exam-sessions/submit/${sessionId}`,
        {
          method: "POST",
          headers,
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to submit examination."
        );
      }

      sessionStorage.removeItem(examTokenKey);
      sessionStorage.removeItem(examRefreshTokenKey);
      sessionStorage.removeItem(examIdKey);
      sessionStorage.removeItem("examguard_active_exam_session");
      if (document.fullscreenElement && document.exitFullscreen) void document.exitFullscreen();

      setMessage(
        automatic
          ? "Your examination time has ended. The examination was submitted."
          : "Your examination was submitted successfully."
      );

      router.replace("/student/dashboard");
    } catch (err) {
      submittedRef.current = false;

      setError(getRequestErrorMessage(err, "Unable to submit examination."));
    } finally {
      setSubmitting(false);
    }
  }, [
    examTokenKey,
    examRefreshTokenKey,
    examIdKey,
    getHeaders,
    router,
    sessionId,
    submitting,
    saveAnswer,
    paper,
    remainingSeconds,
    isPaused,
  ]);

  function updateAnswer(questionId: number, answerText: string) {
    if (isPaused || questionTimerLocked) return;
    const updated = {
      ...answersRef.current,
      [questionId]: answerText,
    };

    answersRef.current = updated;
    pendingAnswerWritesRef.current[questionId] = answerText;
    setAnswers(updated);
    setSavedAnswerQuestionIds((current) => current.filter((id) => id !== questionId));
    setMessage("");

    const existingTimeout = saveTimeoutsRef.current[questionId];
    if (existingTimeout) {
      clearTimeout(existingTimeout);
    }

    saveTimeoutsRef.current[questionId] = setTimeout(() => {
      delete saveTimeoutsRef.current[questionId];
      const previousSave = savePromisesRef.current[questionId];
      const savePromise = (async () => {
        if (previousSave) await previousSave;
        return saveAnswer(questionId, answerText);
      })();
      savePromisesRef.current[questionId] = savePromise;
      void savePromise.catch(() => {
        // The visible error state is set by saveAnswer.
      }).finally(() => {
        if (savePromisesRef.current[questionId] === savePromise) {
          delete savePromisesRef.current[questionId];
        }
      });
    }, 300);
  }

  useEffect(() => {
    if (!sessionId || !/^\d+$/.test(sessionId)) {
      router.replace("/student/exams");
      return;
    }

    let cancelled = false;
    const initializeExam = async () => {
      const initialToken = sessionStorage.getItem(examTokenKey);
      if (!initialToken) {
        router.replace("/student/exams");
        return;
      }

      setExamAccessToken(initialToken);
      await refreshExamAccessToken();
      if (cancelled) return;

      const token = sessionStorage.getItem(examTokenKey);
      if (!token) {
        router.replace("/login?reason=session_replaced");
        return;
      }
      setExamAccessToken(token);

      await loadPaper();
      if (cancelled) return;
      const entryStatus = await loadPrestartStatus();
      if (cancelled || entryStatus !== "in_progress") return;
      if (!activePaperLoadedRef.current) await loadPaper();
      if (cancelled) return;
      await loadRemainingTime();
      if (cancelled) return;

      try {
        const response = await fetch(`${API_URL}/answers/${sessionId}`, {
          headers: { Authorization: `Bearer ${sessionStorage.getItem(examTokenKey) || token}` },
          cache: "no-store",
        });
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          throw new Error(data.detail || "Unable to restore saved answers.");
        }
        const data = await response.json();
        const saved = Array.isArray(data.answers) ? data.answers : [];
        const restored: Record<number, string> = {};
        const restoredImages: number[] = [];
        for (const answer of saved) {
          if (!answer || !Number.isInteger(answer.question_id)) continue;
          if (typeof answer.answer_text === "string" && answer.answer_text.length > 0) {
            restored[answer.question_id] = answer.answer_text;
          }
          if (typeof answer.image_path === "string" && answer.image_path.length > 0) {
            restoredImages.push(answer.question_id);
          }
        }
        if (!cancelled) {
          setUploadedImageQuestionIds(restoredImages);
          setSavedAnswerQuestionIds([...new Set([...Object.keys(restored).map(Number), ...restoredImages])]);
          answersRef.current = restored;
          setAnswers(restored);
        }
      } catch (restoreError) {
        if (!cancelled) {
          setError(restoreError instanceof Error ? restoreError.message : "Some previously saved answers could not be restored.");
        }
      }
    };

    void initializeExam();

    // The WebSocket heartbeat already returns authoritative remaining time.
    // Poll only while the pre-start flow is active; never poll the pre-start
    // endpoint once the examination has begun.
    const prestartInterval = setInterval(() => {
      if (!activePaperLoadedRef.current) void loadPrestartStatus();
    }, 3000);
    const tokenRefreshInterval = setInterval(() => {
      void refreshExamAccessToken();
    }, 4 * 60 * 1000);
    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") void refreshExamAccessToken();
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      cancelled = true;
      clearInterval(prestartInterval);
      clearInterval(tokenRefreshInterval);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      Object.values(saveTimeoutsRef.current).forEach(clearTimeout);
      saveTimeoutsRef.current = {};
    };
  }, [examTokenKey, loadPaper, loadPrestartStatus, refreshExamAccessToken, router, sessionId]);

  useEffect(() => {
    if (remainingSeconds === null || remainingSeconds <= 0 || isPaused || websocketStatus !== "connected") {
      return;
    }

    const timer = setInterval(() => {
      setRemainingSeconds((previous) => {
        if (previous === null) return null;

        return Math.max(0, previous - 1);
      });
    }, 1000);

    return () => clearInterval(timer);
  }, [remainingSeconds === null || remainingSeconds <= 0, isPaused, websocketStatus]);

  useEffect(() => {
    if (remainingSeconds === 0 && !submittedRef.current) {
      submitExam(true);
    }
  }, [remainingSeconds, submitExam]);

  const currentQuestionId = paper?.questions[currentIndex]?.id ?? null;

  useEffect(() => {
    if (!paper) return;
    const currentQuestion = paper.questions[currentIndex];
    if (currentQuestion) {
      setVisitedQuestionIds((current) =>
        current.includes(currentQuestion.id) ? current : [...current, currentQuestion.id]
      );
    }
    // Navigation persists the index in handleQuestionNavigation. Do not send
    // a second progress update from this rendering effect.
  }, [currentIndex, paper]);

  useEffect(() => {
    const currentQuestion = paper?.questions[currentIndex];
    if (!currentQuestionId || !examAccessToken || isPaused || websocketStatus !== "connected") return;
    setQuestionRemainingSeconds(null);
    setQuestionTimerLocked(false);
    if (currentQuestion?.question_time_limit_seconds == null) return;
    void loadQuestionTimer(currentQuestionId);
  }, [currentQuestionId, currentIndex, paper, examAccessToken, isPaused, websocketStatus, loadQuestionTimer]);

  useEffect(() => {
    if (questionRemainingSeconds === null || questionRemainingSeconds <= 0 || isPaused || websocketStatus !== "connected") return;
    const timer = setInterval(() => {
      setQuestionRemainingSeconds((previous) =>
        previous === null ? null : Math.max(0, previous - 1)
      );
    }, 1000);
    return () => clearInterval(timer);
  }, [questionRemainingSeconds === null || questionRemainingSeconds <= 0, isPaused, websocketStatus]);

  useEffect(() => {
    if (questionRemainingSeconds !== 0 || questionTimerLocked || !currentQuestionId || isPaused) return;
    setQuestionTimerLocked(true);
    void loadQuestionTimer(currentQuestionId);
  }, [questionRemainingSeconds, questionTimerLocked, currentQuestionId, isPaused, loadQuestionTimer]);

  useEffect(() => {
    if (!questionTimerLocked || isPaused || !paper) return;
    if (currentIndex < paper.questions.length - 1) {
      void handleQuestionNavigation(currentIndex + 1);
    }
  }, [questionTimerLocked, isPaused, paper, currentIndex, handleQuestionNavigation]);

  useEffect(() => {
    if (paper?.status === "in_progress") {
      monitoringMetricsRef.current = {
        monitoring_seconds: 0,
        face_present_seconds: 0,
        multiple_face_seconds: 0,
        face_missing_seconds: 0,
        gaze_measured_seconds: 0,
        gaze_on_screen_seconds: 0,
        gaze_away_seconds: 0,
      };
    }
  }, [paper?.status, sessionId]);

  const heartbeatToken = examAccessToken;
  const heartbeatUrl = paper?.status === "in_progress" && heartbeatToken
    ? `${API_URL.replace(/^http:/, "ws:").replace(/^https:/, "wss:")}/exam-sessions/${sessionId}/proctoring/heartbeat?token=${encodeURIComponent(heartbeatToken)}`
    : null;

  const heartbeat = useWebSocket({
    url: heartbeatUrl,
    enabled: Boolean(heartbeatUrl && paper?.status === "in_progress"),
    heartbeatIntervalMs: 10000,
    heartbeatPayload: () => ({
      event_counts: proctoring.events.reduce<Record<string, number>>((counts, event) => {
        counts[event.event_type] = (counts[event.event_type] || 0) + 1;
        return counts;
      }, {}),
      total_event_count: proctoring.events.length,
      tab_switch_count: proctoring.tabSwitchCount,
      auto_flagged: proctoring.isAutoFlagged,
      monitoring_metrics: { ...monitoringMetricsRef.current },
    }),
    reconnectIntervalMs: 3000,
    maxReconnectAttempts: 0,
    onMessage: (message) => {
      if (
        typeof message === "object" &&
        message !== null &&
        "type" in message &&
        message.type === "session_expired"
      ) {
        setRemainingSeconds(0);
        setError("The examination session has expired. Submitting your saved answers.");
      } else if (
        typeof message === "object" &&
        message !== null &&
        "type" in message &&
        message.type === "heartbeat_ack" &&
        "remaining_seconds" in message &&
        (typeof message.remaining_seconds === "number" || message.remaining_seconds === null)
      ) {
        setRemainingSeconds(
          typeof message.remaining_seconds === "number"
            ? Math.max(0, Math.floor(message.remaining_seconds))
            : null
        );
      } else if (
        typeof message === "object" &&
        message !== null &&
        "type" in message &&
        message.type === "token_expired"
      ) {
        void refreshExamAccessToken();
      }
    },
  });

  useEffect(() => {
    setWebsocketStatus(heartbeat.status);
  }, [heartbeat.status]);

  useEffect(() => {
    if (!blockNotice?.blocked) return;
    heartbeat.disconnect();
    const preventBlockedExamInteraction = (event: KeyboardEvent) => {
      if (event.key === "Tab") {
        event.preventDefault();
        blockedReturnButtonRef.current?.focus();
        return;
      }
      if (event.key !== "Enter" && event.key !== " ") {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    };
    blockedReturnButtonRef.current?.focus();
    window.addEventListener("keydown", preventBlockedExamInteraction, true);
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", preventBlockedExamInteraction, true);
      document.body.style.overflow = "";
    };
  }, [blockNotice?.blocked, heartbeat.disconnect]);

  useEffect(() => {
    const previousStatus = previousWebsocketStatusRef.current;
    previousWebsocketStatusRef.current = heartbeat.status;

    if (
      heartbeat.status !== "connected" ||
      previousStatus !== "reconnecting" ||
      !paper ||
      paper.status !== "in_progress" ||
      isPaused ||
      submittedRef.current
    ) {
      return;
    }

    const activeQuestion = paper.questions[currentIndex];
    if (activeQuestion) {
      // Retry every answer that was still pending when the connection failed.
      // The backend updates one answer row per session/question, so retries
      // reconcile safely instead of creating duplicate answers.
      const pendingWrites = Object.entries(pendingAnswerWritesRef.current);
      void (async () => {
        for (const [questionId, answerText] of pendingWrites) {
          try {
            await saveAnswer(Number(questionId), answerText);
          } catch {
            // Keep failed writes queued for the next successful reconnect.
          }
        }
        await flushCurrentQuestionRef.current();
      })();
      void loadQuestionTimer(activeQuestion.id);
    }
  }, [heartbeat.status, paper, currentIndex, isPaused, loadQuestionTimer, saveAnswer]);

  useEffect(() => {
    if (
      !paper ||
      paper.status !== "in_progress" ||
      isPaused ||
      websocketStatus === "connected" ||
      submittedRef.current
    ) {
      return;
    }

    const preventLeavingDuringDisconnect = (event: BeforeUnloadEvent) => {
      if (submittedRef.current || isPaused || websocketStatus === "connected") return;
      event.preventDefault();
      event.returnValue = "";
    };

    const keepExamRouteOpen = () => {
      if (submittedRef.current || isPaused || websocketStatus === "connected") return;
      window.history.pushState({ examguardExamActive: true }, "", window.location.href);
    };

    window.history.pushState({ examguardExamActive: true }, "", window.location.href);
    window.addEventListener("beforeunload", preventLeavingDuringDisconnect);
    window.addEventListener("popstate", keepExamRouteOpen);

    return () => {
      window.removeEventListener("beforeunload", preventLeavingDuringDisconnect);
      window.removeEventListener("popstate", keepExamRouteOpen);
    };
  }, [paper?.status, isPaused, websocketStatus]);

  useEffect(() => {
    if (!paper || paper.status !== "in_progress") return;
    const supported = Boolean(document.fullscreenEnabled && document.documentElement.requestFullscreen);
    setFullscreenSupported(supported);
    if (!supported) return;
    const handleFullscreenChange = () => {
      if (document.fullscreenElement) {
        fullscreenExitLoggedRef.current = false;
        setFullscreenReentryRequired(false);
        return;
      }
      if (submittedRef.current) return;
      setFullscreenReentryRequired(true);
      if (!fullscreenExitLoggedRef.current) {
        fullscreenExitLoggedRef.current = true;
        handleProctoringEvent({
          event_type: "fullscreen_exit",
          description: "Full-screen mode was not active during an in-progress examination session (exit or reconnect).",
        });
      }
    };
    document.addEventListener("fullscreenchange", handleFullscreenChange);
    if (!document.fullscreenElement) handleFullscreenChange();
    return () => document.removeEventListener("fullscreenchange", handleFullscreenChange);
  }, [paper?.status, handleProctoringEvent]);

  function formatTime(seconds: number | null) {
    if (seconds === null) return "--:--";

    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const remaining = seconds % 60;

    if (hours > 0) {
      return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}`;
    }

    return `${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}`;
  }

  function renderAnswerInput(question: ExamQuestion) {
    const currentAnswer = answers[question.id] || "";

    if (question.question_type === "MCQ") {
      // The API stores MCQ selections as a one-item JSON array. Normalize
      // that persisted value so the selected radio option remains checked
      // after refresh, while keeping the in-memory value as a plain ID.
      let selectedMcqOption = currentAnswer;
      try {
        const parsed = JSON.parse(currentAnswer);
        if (Array.isArray(parsed) && parsed.length === 1) {
          selectedMcqOption = String(parsed[0]);
        }
      } catch {
        // Fresh answers are stored as a plain option ID in component state.
      }
      return (
        <div className="mt-5 space-y-3">
          {(question.options || []).map((option) => (
            <label
              key={option.id}
              className={`flex cursor-pointer items-center gap-3 rounded-lg border p-4 transition ${selectedMcqOption === String(option.id) ? "border-emerald-500 bg-emerald-900/75 text-white ring-1 ring-emerald-400/60 shadow-[0_0_0_1px_rgba(16,185,129,0.15)]" : "border-white/10 bg-slate-800 text-slate-200 hover:border-emerald-500/50"}`}
            >
              <input
                type="radio"
                name={`question-${question.id}`}
                checked={selectedMcqOption === String(option.id)}
                onChange={() =>
                  updateAnswer(question.id, String(option.id))
                }
                className="h-4 w-4"
              />

              <span className="text-sm text-slate-200">
                {option.option_text}
              </span>
            </label>
          ))}
        </div>
      );
    }

    if (question.question_type === "multi_select") {
      let selectedIds: number[] = [];
      try {
        const parsed = currentAnswer ? JSON.parse(currentAnswer) : [];
        selectedIds = Array.isArray(parsed) ? parsed.filter((id): id is number => Number.isInteger(id)) : [];
      } catch {
        selectedIds = [];
      }

      return (
        <div className="mt-5 space-y-3">
          {(question.options || []).map((option) => (
            <label
              key={option.id}
              className={`flex cursor-pointer items-center gap-3 rounded-lg border p-4 transition ${selectedIds.includes(option.id) ? "border-emerald-500 bg-emerald-900/75 text-white ring-1 ring-emerald-400/60 shadow-[0_0_0_1px_rgba(16,185,129,0.15)]" : "border-white/10 bg-slate-800 text-slate-200 hover:border-emerald-500/50"}`}
            >
              <input
                type="checkbox"
                checked={selectedIds.includes(option.id)}
                onChange={(event) => {
                  const updated = event.target.checked
                    ? [...selectedIds, option.id]
                    : selectedIds.filter((id) => id !== option.id);

                  updateAnswer(
                    question.id,
                    JSON.stringify(updated)
                  );
                }}
                className="h-4 w-4"
              />

              <span className="text-sm text-slate-200">
                {option.option_text}
              </span>
            </label>
          ))}
        </div>
      );
    }

    if (
      question.question_type === "short_answer" ||
      question.question_type === "long_answer"
    ) {
      const wordCount = currentAnswer.trim()
        ? currentAnswer.trim().split(/\s+/).length
        : 0;
      const wordLimit = question.question_type === "short_answer" ? 1000 : 10000;

      return (
        <div className="mt-5">
          <textarea
            value={currentAnswer}
            onChange={(event) =>
              updateAnswer(question.id, event.target.value)
            }
            rows={question.question_type === "short_answer" ? 4 : 9}
            maxLength={50000}
            placeholder="Type your answer here..."
            className="w-full select-text rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 text-sm outline-none focus:border-blue-500"
          />
          <p className={`mt-2 text-right text-xs ${wordCount > wordLimit ? "text-red-400" : "text-slate-400"}`} aria-live="polite">
            {wordCount} / {wordLimit} words
          </p>
        </div>
      );
    }

    if (String(question.question_type).toLowerCase() === "image_upload") {
      return (
        <div className="mt-5 space-y-3">
          {uploadedImageQuestionIds.includes(question.id) ? (
            <p role="status" className="rounded-lg border border-green-500/30 bg-green-500/10 p-4 text-sm text-green-300">
              Answer image uploaded and saved for examiner review.
            </p>
          ) : (
            <ImageUpload
              onFileSelect={(file) => {
                setPendingImageFiles((current) => {
                  const next = { ...current };
                  if (file) next[question.id] = file;
                  else delete next[question.id];
                  return next;
                });
              }}
              disabled={imageUploading || submitting}
            />
          )}
          {pendingImageFiles[question.id] && (
            <button
              type="button"
              onClick={() => void handleImageUpload(question.id, pendingImageFiles[question.id])}
              disabled={imageUploading || submitting}
              className="w-full rounded-lg bg-blue-600 px-4 py-3 text-sm font-semibold disabled:opacity-50"
            >
              Upload Answer Image
            </button>
          )}
          <ActionProgressBar active={imageUploading} label="Uploading image and processing OCR..." />
        </div>
      );
    }

    return (
      <p className="mt-4 text-sm text-red-300">
        Unsupported question type.
      </p>
    );
  }

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 text-white">
        <ActionProgressBar active={loading} label="Loading examination..." />
      </main>
    );
  }

  if (!paper) {
    return (
      <main className="min-h-screen bg-slate-950 px-6 py-16 text-white">
        <div className="mx-auto max-w-xl rounded-xl border border-red-500/30 bg-slate-900 p-6">
          <h1 className="text-xl font-bold">
            Unable to open examination
          </h1>

          <p className="mt-3 text-sm text-red-300">
            {error || "Examination paper could not be loaded."}
          </p>

          <button
            type="button"
            onClick={loadPaper}
            className="mt-5 rounded-lg bg-blue-600 px-5 py-3 font-semibold"
          >
            Try Again
          </button>
        </div>
      </main>
    );
  }

  const currentQuestion = paper.questions[currentIndex];


  const answeredCount = paper.questions.filter((question) => {
    return Boolean(answers[question.id]?.trim()) ||
      uploadedImageQuestionIds.includes(question.id);
  }).length;


  if (paper.status === "not_started") {
    const summary = paper.exam_summary;
    const instructions = Array.isArray(summary?.instructions) ? summary.instructions : summary?.instructions ? [summary.instructions] : [];
    return (
      <main className="eg-exam-hall min-h-screen px-4 py-8">
        <div className="mx-auto grid max-w-6xl gap-6 lg:grid-cols-[1fr_300px]">
          <section className="eg-exam-panel p-6 sm:p-8">
            <p className="text-sm font-semibold uppercase tracking-wide text-blue-300">Candidate verification & examination entry</p>
            <h1 className="mt-2 text-2xl font-bold">{paper.exam_title || "Online Examination"}</h1>
            {prestartStage === "face_capture" && (
              <div className="mt-8 space-y-4">
                <h2 className="text-xl font-semibold">Face capture</h2>
                <p className="text-sm leading-6 text-slate-300">Allow camera access, then click Capture Photo. The captured image will be checked before you confirm it.</p>
                {facePhotoAnalysisStatus === "analyzing" || faceCaptureBusy ? (
                  <ActionProgressBar active label={faceCaptureBusy ? "Saving your confirmed photo..." : "Checking for a person..."} />
                ) : (
                  <p className="text-sm text-amber-300">{facePhotoAnalysisStatus === "passed" ? "Person detected. You can confirm and continue." : pendingFacePhoto ? "No person detected. Please retake the photo." : cameraStream ? "Camera ready. Capture your photo when you are ready." : "Allow camera access to continue."}</p>
                )}
                {pendingFacePhotoUrl && <img src={pendingFacePhotoUrl} alt="Captured student face for examination entry" className="max-h-72 w-full rounded-xl border border-white/10 object-contain" />}
                {!pendingFacePhoto && <button type="button" onClick={captureFacePhoto} disabled={!cameraStream || faceCaptureBusy || facePhotoAnalysisStatus === "analyzing"} className="rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50">Capture Photo</button>}
                {pendingFacePhoto && <div className="flex flex-wrap gap-3"><button type="button" onClick={retakeFacePhoto} disabled={faceCaptureBusy || facePhotoAnalysisStatus === "analyzing"} className="rounded-lg border border-white/20 px-5 py-3 text-sm font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-50">Retake Photo</button><button type="button" onClick={confirmFacePhoto} disabled={faceCaptureBusy || facePhotoAnalysisStatus !== "passed"} className="rounded-lg bg-green-600 px-5 py-3 text-sm font-semibold text-white hover:bg-green-500 disabled:cursor-not-allowed disabled:opacity-50">{faceCaptureBusy ? "Saving Photo..." : "Confirm and Continue"}</button></div>}
              </div>
            )}
            {prestartStage === "summary" && summary && (
              <div className="mt-8 space-y-5">
                <h2 className="text-xl font-semibold">Examination summary</h2>
                <p className="text-sm leading-6 text-slate-300">Review the details below. This summary must remain on screen for at least 60 seconds. You may continue after the first minute or wait until the full two minutes finish.</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  {[
                    ["Subject", summary.subject || "Not specified"],
                    ["Created by", summary.creator_name + (summary.creator_role ? " (" + summary.creator_role + ")" : "")],
                    ["Assigned by", (summary.assigned_by_name || "Not available") + (summary.assigned_by_role ? " (" + summary.assigned_by_role + ")" : "")],
                    ["Student", summary.student_name], ["Student email", summary.student_email || "—"],
                    ["Department", summary.student_department || "—"], ["Total questions", String(summary.total_questions)],
                    ["Duration", summary.duration_minutes === null ? "Question-specific timers" : summary.duration_minutes + " minutes"], ["Maximum marks", String(summary.maximum_marks)],
                    ["Negative marking", summary.negative_marking_enabled ? "Enabled" : "Disabled"],
                    ["Possible negative marks", String(summary.total_possible_negative_marks)],
                    ["AI proctoring", "Always enabled"],
                    ["Question order", summary.randomize_questions ? "Randomized" : "Configured order"],
                    ["Scheduled start", summary.scheduled_start ? formatISTDateTime(summary.scheduled_start) : "Not specified"],
                    ["Scheduled end", summary.scheduled_end ? formatISTDateTime(summary.scheduled_end) : "Not specified"],
                    ["Maximum tab-switch warnings", summary.max_tab_switch_warnings ?? "Not specified"],
                    ["Gaze sensitivity", summary.gaze_tracking_sensitivity ?? "Not specified"],
                  ].map(([label, value]) => <div key={label} className="rounded-lg border border-white/10 bg-slate-800 p-3"><p className="text-xs text-slate-400">{label}</p><p className="mt-1 font-semibold">{value}</p></div>)}
                </div>
                <div className="rounded-lg border border-white/10 bg-slate-800 p-4">
                  <h3 className="font-semibold">Positive and negative marking</h3>
                  <div className="mt-3 space-y-2 text-sm text-slate-300">
                    {(summary.marking_scheme || []).map((item, index) => (
                      <div key={index} className="flex flex-wrap justify-between gap-2 border-b border-white/5 pb-2 last:border-0">
                        <span>{item.question_type} · {item.difficulty} · {item.count} question(s)</span>
                        <span>+{item.positive_marks_per_question} / -{item.negative_marks_per_question}</span>
                      </div>
                    ))}
                  </div>
                </div>
                <div className="rounded-lg border border-white/10 bg-slate-800 p-4">
                  <h3 className="font-semibold">Question type breakdown</h3>
                  <div className="mt-2 flex flex-wrap gap-2 text-sm text-slate-300">
                    {Object.entries(summary.question_type_breakdown || {}).map(([type, count]) => <span key={type} className="rounded-full bg-slate-700 px-3 py-1">{type.replaceAll("_", " ")}: {count}</span>)}
                  </div>
                </div>
                {instructions.length > 0 && <div className="rounded-lg border border-amber-400/20 bg-amber-500/5 p-4"><h3 className="font-semibold text-amber-200">Examination instructions</h3><ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-300">{instructions.map((item, index) => <li key={index}>{item}</li>)}</ul></div>}
                <p className="text-sm text-amber-300">{summarySecondsUntilContinue > 0 ? "You can continue in " + summarySecondsUntilContinue + " seconds. Automatic continuation in " + summarySecondsUntilAutoContinue + " seconds." : "You may continue now, or wait " + summarySecondsUntilAutoContinue + " more seconds for automatic continuation."}</p>
                <button type="button" onClick={continueAfterSummary} disabled={summarySecondsUntilContinue > 0} className="rounded-lg bg-blue-600 px-5 py-3 font-semibold hover:bg-blue-500 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400">Continue to start window</button>
              </div>
            )}
            {prestartStage === "start_window" && (
              <div className="mt-8 space-y-4">
                <h2 className="text-xl font-semibold">Ready to begin?</h2>
                <p className="text-sm text-slate-300">You have 17 seconds to start the examination. If you do not select the button, the examination will start automatically when the countdown ends.</p>
                <p className="text-4xl font-bold tabular-nums text-amber-300">{startWindowSecondsRemaining ?? 17}s</p>
                <button type="button" onClick={confirmExamStart} disabled={!startWindowSecondsRemaining} className="rounded-lg bg-green-600 px-6 py-3 font-semibold hover:bg-green-500 disabled:opacity-50">Start Examination</button>
              </div>
            )}
            {error && <p role="alert" className="mt-5 rounded-lg bg-red-500/10 p-3 text-sm text-red-300">{error}</p>}
            {message && <p role="status" className="mt-5 text-sm text-green-300">{message}</p>}
          </section>
          <aside className="eg-exam-panel h-fit space-y-3 p-4">
            <div className="flex items-center justify-between gap-2"><h2 className="font-semibold">Camera</h2><button type="button" onClick={() => setShowCameraPreview((visible) => !visible)} className="text-xs text-blue-300">{showCameraPreview ? "Hide preview" : "Show preview"}</button></div>
            <WebcamPreview enabled showPreview={showCameraPreview} compact onStreamReady={handleCameraStream} onCameraStatusChange={handleCameraStatus} />
            <video ref={captureVideoRef} muted autoPlay playsInline className="h-px w-px opacity-0 pointer-events-none" aria-hidden="true" />
      {blockNotice?.blocked && (
        <div role="alertdialog" aria-modal="true" aria-labelledby="exam-blocked-title" aria-describedby="exam-blocked-description" className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950 p-4" onClick={(event) => event.stopPropagation()}>
          <section className="w-full max-w-xl rounded-2xl border border-red-400/40 bg-slate-900 p-6 shadow-2xl">
            <p className="text-sm font-bold uppercase tracking-wide text-red-300">Examination access blocked</p>
            <h2 id="exam-blocked-title" className="mt-2 text-2xl font-bold">Your examination has been blocked</h2>
            <p id="exam-blocked-description" className="mt-3 text-sm leading-6 text-slate-200">You cannot continue this examination now. Please contact the examiner to request permission to resume it.</p>
            <p className="mt-3 rounded-xl bg-slate-800 p-4 text-sm text-slate-300"><strong>Reason:</strong> {blockNotice.reason || "Suspicious activity was recorded during the examination."}</p>
            <p className="mt-2 text-sm text-slate-300">Activity: <strong>{(blockNotice.activity_type || "suspicious activity").replaceAll("_", " ")}</strong></p>
            {blockNotice.event_details && <div className="mt-3 rounded-xl border border-amber-400/20 bg-amber-400/5 p-3 text-sm text-amber-100">
              <p>Recorded count: {blockNotice.event_details.count ?? "—"} / {blockNotice.event_details.limit ?? "—"}</p>
              {blockNotice.event_details.event_description && <p className="mt-1 text-slate-300">Latest event details: {blockNotice.event_details.event_description}</p>}
            </div>}
            <div className="mt-4 rounded-xl border border-white/10 p-4 text-sm">
              <p className="font-semibold">Contact the examination creator to request access</p>
              <p className="mt-1 text-slate-300">{blockNotice.creator?.name || "Examination creator"}</p>
              {blockNotice.creator?.email && <a className="mt-1 inline-block text-cyan-300 underline" href={"mailto:" + blockNotice.creator.email}>{blockNotice.creator.email}</a>}
            </div>
            <p className="mt-4 text-xs text-slate-400">Your examination is blocked. Your saved answers are retained for examiner review.</p>
            <button ref={blockedReturnButtonRef} type="button" onClick={() => router.replace("/student/dashboard")} className="mt-5 w-full rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold text-white hover:bg-blue-500">Return to homepage</button>
          </section>
        </div>
      )}
      {activityWarnings.length > 0 && !blockNotice?.blocked && (
        <aside aria-live="polite" className="mx-auto mt-3 max-w-7xl space-y-2 px-4">
          {activityWarnings.map((item) => (
            <div key={item.id} className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-4 py-2 text-sm text-amber-100">
              <strong>{item.type.replaceAll("_", " ")}</strong>: {item.count}{item.limit !== null ? " / " + item.limit : ""} recorded · {new Date(item.timestamp).toLocaleTimeString()}. {item.details}
            </div>
          ))}
        </aside>
      )}
            <FaceProctoring stream={cameraStream} enabled={!faceCaptured && !blockNotice?.blocked} sensitivity={paper.gaze_tracking_sensitivity ?? 0.5} activityEnabled={paper.suspicious_activity_enabled} onFaceMissing={proctoring.reportFaceNotDetected} onFaceVerified={handleFaceVerified} onMultipleFaces={proctoring.reportMultipleFaces} onGazeAway={proctoring.reportGazeAway} onSuspiciousMovement={proctoring.reportSuspiciousMovement} onDetectorError={proctoring.reportWebcamError} onMonitoringSample={handleMonitoringSample} />
            <p className="text-xs text-slate-400">Hiding the preview does not stop face detection during capture or the camera stream during the examination. Automated proctoring continues when enabled. Only derived face-presence and gaze signals are sent during monitoring; webcam frames are not uploaded.</p>
          </aside>
        </div>
      </main>
    );
  }

  return (
    <main
      ref={examRootRef}
      className={`eg-exam-hall min-h-screen ${isActivityEnabled("text_selection_attempt") ? "select-none" : "select-text"}`}
      onContextMenu={(event) => {
        if (!isActivityEnabled("context_menu_attempt")) return;
        event.preventDefault();
        handleProctoringEvent({ event_type: "context_menu_attempt", description: "Right-click/context menu attempt was blocked during the examination." });
      }}
      onCopy={(event) => {
        if (!isActivityEnabled("copy_attempt")) return;
        event.preventDefault();
        handleProctoringEvent({ event_type: "copy_attempt", description: "Copy attempt was blocked during the examination." });
      }}
      onCut={(event) => {
        if (!isActivityEnabled("cut_attempt")) return;
        event.preventDefault();
        handleProctoringEvent({ event_type: "cut_attempt", description: "Cut attempt was blocked during the examination." });
      }}
      onPaste={(event) => {
        if (!isActivityEnabled("paste_attempt")) return;
        event.preventDefault();
        handleProctoringEvent({ event_type: "paste_attempt", description: "Paste attempt was blocked during the examination." });
      }}

    >
      <video ref={captureVideoRef} muted autoPlay playsInline className="h-px w-px opacity-0 pointer-events-none" aria-hidden="true" />
      <header className="eg-exam-topbar sticky top-0 z-20">
        <div className="mx-auto flex w-full max-w-none flex-wrap items-center justify-between gap-4 px-3 py-4 sm:px-5">
          <div>
            <h1 className="text-lg font-bold">
              {paper.exam_title || "Online Examination"}
            </h1>

            <p className="text-xs text-slate-400">
              SECURE EXAM SESSION · #{sessionId}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Created by: {paper.creator_name || "Not available"} · Assigned by: {paper.assigned_by_name || "Not available"}
            </p>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-3">
            <span className="rounded-full bg-green-500/10 px-3 py-2 text-xs font-semibold text-green-300">● Proctoring Enabled</span>
            <button type="button" onClick={() => setShowCameraPreview((visible) => !visible)} className="rounded-lg border border-white/20 px-3 py-2 text-xs font-semibold">{showCameraPreview ? "Hide camera preview" : "Show camera preview"}</button>
            <button type="button" onClick={() => setShowQuestionDrawer((visible) => !visible)} className="rounded-lg border border-white/20 px-3 py-2 text-sm font-semibold lg:hidden" aria-expanded={showQuestionDrawer} aria-label="Toggle question navigation">☰ Questions</button>
            <div className="text-right">
              <p className="text-xs text-slate-400">Time Remaining</p>
              <p className={`text-xl font-bold tabular-nums ${
                remainingSeconds !== null && remainingSeconds <= 60
                  ? "text-red-400"
                  : remainingSeconds !== null && remainingSeconds <= 300
                    ? "text-amber-400"
                    : "text-green-400"
              }`}>{remainingSeconds === null ? "No overall time limit" : formatTime(remainingSeconds)}</p>
            </div>
            <button
              type="button"
              onClick={togglePause}
              disabled={pauseBusy || submitting}
              className="rounded-lg border border-white/20 px-4 py-2 text-sm font-semibold hover:bg-white/10 disabled:opacity-50"
            >
              {pauseBusy ? "Please wait..." : isPaused ? "Resume Exam" : "Pause Exam"}
            </button>
            <button
              type="button"
              onClick={() => setShowSubmitConfirmation(true)}
              disabled={submitting || imageUploading || !faceVerified}
              className="rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold hover:bg-green-500 disabled:opacity-50"
            >
              Submit Examination
            </button>
          </div>
        </div>
      </header>

      {paper.proctoring_enabled && (
        <section aria-label="Proctoring activity limits" className="eg-proctoring-counter-bar mx-auto flex w-full max-w-none flex-wrap items-center gap-2 px-3 py-3 sm:px-5">
          {[
            { key: "gaze_away", label: "Gaze", events: ["gaze_away"] },
            { key: "tab_switch", label: "Tab", events: ["tab_switch"] },
            { key: "window_blur", label: "Window Focus", events: ["window_blur"] },
            { key: "fullscreen_exit", label: "Fullscreen", events: ["fullscreen_exit"] },
            { key: "face_not_detected", label: "No Face", events: ["face_not_detected"] },
            { key: "multiple_faces", label: "Multi-Face", events: ["multiple_faces"] },
            { key: "suspicious_movement", label: "Head Movement", events: ["suspicious_movement"] },
            { key: "webcam_error", label: "Webcam", events: ["webcam_error"] },
            { key: "context_menu_attempt", label: "Right Click", events: ["context_menu_attempt"] },
            { key: "copy_attempt", label: "Copy", events: ["copy_attempt"] },
            { key: "cut_attempt", label: "Cut", events: ["cut_attempt"] },
            { key: "paste_attempt", label: "Paste", events: ["paste_attempt"] },
            { key: "text_selection_attempt", label: "Text Selection", events: ["text_selection_attempt"] },
          ].filter((item) => {
            const limits = paper.suspicious_activity_limits || {};
            return paper.suspicious_activity_enabled?.[item.key] !== false && Number(limits[item.key] ?? (item.key === "tab_switch" ? paper.max_tab_switch_warnings : 0)) > 0;
          }).map((item) => {
            const limits = paper.suspicious_activity_limits || {};
            const limit = Number(limits[item.key] ?? (item.key === "tab_switch" ? paper.max_tab_switch_warnings : 0));
            const persisted = item.events.reduce((total, eventType) => total + Number(paper.proctoring_activity_counts?.[eventType] || 0), 0);
            const latest = activityWarnings.filter((warning) => item.events.includes(warning.type)).reduce((count, warning) => Math.max(count, warning.count), 0);
            const count = Math.max(persisted, latest);
            return (
              <span
                key={item.key}
                className="eg-proctoring-counter"
                style={getProctoringLimitUsageStyle(count, limit)}
                aria-label={item.label + ": " + count + " of " + limit}
              >
                <span
                  className="eg-proctoring-counter-dot"
                  style={{ backgroundColor: "#ffffff", opacity: 0.9 }}
                  aria-hidden="true"
                />
                <span>{item.label}</span>
                <strong className="tabular-nums">{count} / {limit}</strong>
              </span>
            );
          })}
        </section>
      )}

      {paper.status === "in_progress" && !blockNotice?.blocked && websocketStatus !== "connected" && (
        <div role="status" aria-live="polite" className="mx-3 mt-3 rounded-xl border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200 sm:mx-5">
          {websocketStatus === "connecting"
            ? "Connecting to the examination server..."
            : "Connection interrupted. Exam timing is protected while the server reconnects. Your unsaved answers will be retried automatically. Please keep this examination page open."}
        </div>
      )}

      <div className="mx-auto grid w-full max-w-none gap-4 px-3 py-4 sm:px-5 sm:py-6 lg:grid-cols-[minmax(0,1fr)_minmax(220px,17vw)]">
        <section className="eg-exam-question relative p-5 sm:p-7">
          {!faceVerified && (
            <div
              role="status"
              aria-live="polite"
              className="absolute inset-0 z-10 flex flex-col items-center justify-center rounded-2xl bg-slate-950/95 p-6 text-center"
            >
              <div className="max-w-md">
                <p className="text-lg font-bold text-white">
                  Complete the face-presence check to begin
                </p>
                <p className="mt-3 text-sm leading-6 text-slate-300">
                  Keep your face clearly visible in the webcam. The examination
                  questions remain locked until one face is detected continuously
                  for a short verification period.
                </p>
                <p className="mt-4 text-sm text-amber-300">
                  {cameraStream
                    ? "Face-presence check is in progress..."
                    : "Allow camera access and keep the webcam connected."}
                </p>
              </div>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="mb-5 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"
            >
              {error}
            </div>
          )}

          {message && (
            <p
              role="status"
              className="mb-5 text-xs text-green-400"
            >
              {message}
            </p>
          )}

          {currentQuestion ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm text-slate-400">
                  Question {currentIndex + 1} of {paper.questions.length}
                </p>

                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm text-slate-400">{currentQuestion.marks} marks</p>
                  <button
                    type="button"
                    onClick={() => setFlaggedQuestionIds((current) => current.includes(currentQuestion.id) ? current.filter((id) => id !== currentQuestion.id) : [...current, currentQuestion.id])}
                    disabled={isPaused || submitting}
                    aria-pressed={flaggedQuestionIds.includes(currentQuestion.id)}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-semibold ${flaggedQuestionIds.includes(currentQuestion.id) ? "border-violet-400 bg-violet-500/20 text-violet-200" : "border-white/20 text-slate-300 hover:bg-white/10"} disabled:opacity-50`}
                  >
                    {flaggedQuestionIds.includes(currentQuestion.id) ? "★ Flagged for review" : "☆ Flag for review"}
                  </button>
                </div>
              </div>

              <div className="mt-6">
                <div className="mb-3 flex flex-wrap items-center gap-3 text-xs">
                  {currentQuestion.question_time_limit_seconds ? (
                    <span className={`rounded-full px-3 py-1 ${questionRemainingSeconds !== null && questionRemainingSeconds <= 10 ? "bg-red-500/20 text-red-300" : "bg-cyan-500/15 text-cyan-300"}`}>
                      Question time: {formatTime(questionRemainingSeconds)}
                    </span>
                  ) : (
                    <span className="rounded-full bg-slate-800 px-3 py-1 text-slate-400">No separate question timer</span>
                  )}
                  {isPaused && <span className="rounded-full bg-amber-500/20 px-3 py-1 text-amber-300">Paused — exam timers stopped</span>}
                  {questionTimerLocked && <span className="rounded-full bg-red-500/20 px-3 py-1 text-red-300">Question time expired — answer locked</span>}
                </div>
                <h2 className="whitespace-pre-wrap text-lg font-semibold leading-8">
                  {currentQuestion.question_text}
                </h2>

                {questionImageUrls[currentQuestion.id] && (
                  <div className="mt-5 rounded-xl border border-slate-700 bg-slate-800 p-3">
                    <p className="mb-2 text-xs font-medium text-slate-400">
                      Question Image
                    </p>
                    <img
                      src={questionImageUrls[currentQuestion.id]}
                      alt="Image attached to the examination question"
                      className="max-h-96 w-full rounded-lg bg-white object-contain"
                    />
                  </div>
                )}

                <fieldset disabled={isPaused || questionTimerLocked} className="min-w-0">
                  {renderAnswerInput(currentQuestion)}
                </fieldset>
              </div>

              <div className="mt-8 flex flex-wrap justify-between gap-3">
                {currentIndex > 0 && (
                  <button
                    type="button"
                    onClick={() => void handleQuestionNavigation(currentIndex - 1)}
                    disabled={isPaused || submitting || imageUploading}
                    className="rounded-lg border border-white/20 px-5 py-3 text-sm disabled:opacity-40"
                  >
                    Previous
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => {
                    if (paper.questions.length === 1) {
                      void saveCurrentQuestion();
                    } else {
                      void handleQuestionNavigation((currentIndex + 1) % paper.questions.length);
                    }
                  }}
                  disabled={isPaused || submitting || imageUploading}
                  className="rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold hover:bg-blue-500 disabled:opacity-40"
                >
                  Save &amp; Next
                </button>
              </div>
            </>
          ) : (
            <p className="py-10 text-center text-slate-400">
              No questions are available in this examination.
            </p>
          )}
        </section>

        {showQuestionDrawer && <button type="button" aria-label="Close question navigation" onClick={() => setShowQuestionDrawer(false)} className="fixed inset-0 z-30 bg-black/70 lg:hidden" />}
        <aside onClick={(event) => event.stopPropagation()} className={showQuestionDrawer ? "fixed inset-y-0 right-0 z-40 h-full w-[88vw] max-w-sm overflow-y-auto rounded-none border border-white/10 bg-slate-900 p-5 shadow-2xl lg:static lg:h-fit lg:w-auto lg:max-w-none lg:rounded-2xl" : "hidden h-fit rounded-2xl border border-white/10 bg-slate-900 p-5 lg:block"}>
          <h2 className="font-bold">Question Navigation</h2>

          <p className="mt-2 text-sm text-slate-400">
            Answered: {answeredCount} / {paper.questions.length}
          </p>

          <div className="mt-5 grid grid-cols-5 gap-2">
            {paper.questions.map((question, index) => {
              const answered = savedAnswerQuestionIds.includes(question.id) || uploadedImageQuestionIds.includes(question.id);
              const visited = visitedQuestionIds.includes(question.id);

              return (
                <button
                  key={question.id}
                  type="button"
                  onClick={() => void handleQuestionNavigation(index)}
                  disabled={isPaused || submitting || imageUploading}
                  aria-label={"Go to question " + (index + 1) + (currentIndex === index ? ", current" : "") + (flaggedQuestionIds.includes(question.id) ? ", flagged for review" : "") + (answered ? ", answered and saved" : visited ? ", visited but unanswered" : ", not answered")}
                  className={"relative rounded-lg py-3 text-sm font-semibold " + (
                    currentIndex === index
                      ? "bg-blue-600 text-white ring-2 ring-blue-300"
                      : flaggedQuestionIds.includes(question.id)
                        ? "bg-violet-500 text-white"
                        : answered
                          ? "bg-green-500 text-white"
                          : visited
                            ? "bg-orange-500 text-white"
                            : "bg-slate-700 text-slate-200"
                  )}
                >
                  {index + 1}
                  {flaggedQuestionIds.includes(question.id) && (
                    <span aria-hidden="true" className="absolute -right-1 -top-1 flex h-4 w-4 items-center justify-center rounded-full border border-slate-900 bg-amber-300 text-[10px] font-black text-slate-950">★</span>
                  )}
                </button>
              );
            })}
          </div>

          <div className="mt-6 space-y-2 text-xs text-slate-400">
            <p>
              <span className="mr-2 inline-block h-3 w-3 rounded bg-blue-600" />
              Current question
            </p>

            <p>
              <span className="mr-2 inline-block h-3 w-3 rounded bg-violet-500" />
              Flagged for review
            </p>
            <p>
              <span className="mr-2 inline-block h-3 w-3 rounded bg-green-500" />
              Answered and saved
            </p>

            <p>
              <span className="mr-2 inline-block h-3 w-3 rounded bg-orange-500" />
              Visited but unanswered
            </p>
            <p>
              <span className="mr-2 inline-block h-3 w-3 rounded bg-slate-700" />
              Not visited
            </p>
          </div>

          <div className="mt-6 space-y-3 border-t border-white/10 pt-5">
            <h3 className="font-semibold">Automated Proctoring · Always Active</h3>
            <div className="flex items-center justify-between gap-2"><h3 className="font-semibold">Camera preview</h3><button type="button" onClick={() => setShowCameraPreview((visible) => !visible)} className="text-xs text-blue-300">{showCameraPreview ? "Hide" : "Show"}</button></div>
            <WebcamPreview enabled showPreview={showCameraPreview} compact onStreamReady={handleCameraStream} onCameraStatusChange={handleCameraStatus} />
            {(
              <>
                <FaceProctoring
                  stream={cameraStream}
                  enabled={paper.status === "in_progress" && !blockNotice?.blocked}
                  sensitivity={paper.gaze_tracking_sensitivity ?? 0.5}
                  activityEnabled={paper.suspicious_activity_enabled}
                  onFaceMissing={proctoring.reportFaceNotDetected}
                  onFaceVerified={handleFaceVerified}
                  onMultipleFaces={proctoring.reportMultipleFaces}
                  onGazeAway={proctoring.reportGazeAway}
                  onSuspiciousMovement={proctoring.reportSuspiciousMovement}
                  onDetectorError={proctoring.reportWebcamError}
                  onMonitoringSample={handleMonitoringSample}
                />
                <p className="text-xs text-slate-400">
                  Face presence: {faceVerified ? "Confirmed" : "Pending"} · Monitoring: {proctoring.isMonitoring ? "Active" : "Starting"} · Heartbeat: {websocketStatus}
                </p>
                <p className="text-xs text-amber-300">Proctoring checks are automated indicators for examiner review, not proof of misconduct.</p>
              </>
            )}
          </div>

          <div className="mt-6 border-t border-white/10 pt-5">
            <button
              type="button"
              onClick={() => setShowSubmitConfirmation(true)}
              disabled={submitting || imageUploading || !faceVerified}
              className="w-full rounded-lg bg-green-600 px-4 py-3 text-sm font-semibold hover:bg-green-500 disabled:opacity-50"
            >
              Submit Examination
            </button>
          </div>
        </aside>
      </div>

      {firstViolation && !blockNotice?.blocked && paper.status === "in_progress" && (
        <div className="fixed inset-0 z-[110] flex items-center justify-center bg-slate-950/85 p-5" role="dialog" aria-modal="true" aria-labelledby="first-proctoring-warning-title">
          <div className="w-full max-w-md rounded-2xl border border-amber-400/40 bg-slate-900 p-6 shadow-2xl">
            <p className="text-xs font-semibold uppercase tracking-wide text-amber-300">Proctoring warning</p>
            <h2 id="first-proctoring-warning-title" className="mt-2 text-xl font-bold text-white">Please keep your attention on the exam</h2>
            <p className="mt-3 text-sm leading-6 text-slate-300">{firstViolation.description}</p>
            <p className="mt-3 text-xs text-slate-400">This first warning is shown to help you correct the issue. Further events are recorded for examiner review.</p>
            <button type="button" autoFocus onClick={() => setFirstViolation(null)} className="mt-5 w-full rounded-lg bg-amber-500 px-4 py-3 text-sm font-semibold text-slate-950 hover:bg-amber-400">I understand</button>
          </div>
        </div>
      )}
      {paper.status === "in_progress" && !isPaused && websocketStatus !== "connected" && (
        <div className="fixed inset-0 z-[90] flex items-center justify-center bg-slate-950/90 p-6 text-center">
          <div className="max-w-md rounded-2xl border border-amber-400/30 bg-slate-900 p-7 shadow-2xl">
            <div className="mx-auto h-9 w-9 animate-spin rounded-full border-4 border-slate-600 border-t-amber-400" />
            <h2 className="mt-5 text-xl font-bold text-amber-300">Connection interrupted</h2>
            <p className="mt-3 text-sm leading-6 text-slate-300">Your examination time is paused. We are trying to reconnect. Keep this page open; your saved answers are safe.</p>
            <p className="mt-4 text-xs text-slate-400">Connection: {websocketStatus}</p>
          </div>
        </div>
      )}
      {fullscreenReentryRequired && fullscreenSupported && paper.status === "in_progress" && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/95 p-6 text-center">
          <div className="max-w-md rounded-2xl border border-amber-400/30 bg-slate-900 p-7 shadow-2xl">
            <h2 className="text-xl font-bold text-amber-300">Full-screen mode required</h2>
            <p className="mt-3 text-sm leading-6 text-slate-300">You exited full-screen mode. This event has been recorded for staff review. Return to full-screen mode to continue. Your examination and current question timers continue running.</p>
            <button type="button" onClick={() => void requestExamFullscreen()} className="mt-6 rounded-lg bg-blue-600 px-5 py-3 font-semibold hover:bg-blue-500">Return to Full Screen</button>
          </div>
        </div>
      )}
      {!fullscreenSupported && paper.status === "in_progress" && (
        <div className="fixed bottom-3 left-3 z-40 rounded-lg bg-amber-500/20 px-3 py-2 text-xs text-amber-200">This browser does not support page full-screen mode.</div>
      )}
      {showSubmitConfirmation && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-5">
          <div className="w-full max-w-md rounded-2xl border border-white/10 bg-slate-900 p-6">
            <h2 className="text-xl font-bold">
              Submit Examination?
            </h2>

            <p className="mt-3 text-sm text-slate-400">
              You have answered {answeredCount} out of{" "}
              {paper.questions.length} questions. Unanswered questions
              will remain unanswered. You cannot continue after submission.
            </p>

            <div className="mt-6 flex flex-wrap justify-end gap-3">
              <button
                type="button"
                onClick={() => setShowSubmitConfirmation(false)}
                disabled={submitting}
                className="rounded-lg border border-white/20 px-4 py-2 text-sm"
              >
                Continue Exam
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowSubmitConfirmation(false);
                  setPendingFinalPhoto(null);
                  setPendingFinalPhotoUrl("");
                  setFinalPhotoAnalysisStatus("idle");
                  setFinalFacePhotoSaved(false);
                  setShowFinalPhotoCapture(true);
                }}
                disabled={submitting}
                className="rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold disabled:opacity-50"
              >
                Continue to Final Photo
              </button>
            </div>
          </div>
        </div>
      )}
      {blockNotice?.blocked && (
        <div
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="exam-blocked-title"
          aria-describedby="exam-blocked-description"
          className="fixed inset-0 z-[10000] flex items-center justify-center bg-slate-950 p-4"
          onClick={(event) => event.stopPropagation()}
          onContextMenu={(event) => event.preventDefault()}
        >
          <section className="w-full max-w-xl rounded-2xl border border-red-400/40 bg-slate-900 p-6 shadow-2xl">
            <p className="text-sm font-bold uppercase tracking-wide text-red-300">Examination access blocked</p>
            <h2 id="exam-blocked-title" className="mt-2 text-2xl font-bold">Your examination has been blocked</h2>
            <p id="exam-blocked-description" className="mt-3 text-sm leading-6 text-slate-200">{blockNotice.status === "permanently_blocked" ? "This examination has been blocked again after all three permitted examiner unblocks were used. You are permanently blocked and cannot resume this examination." : "The configured suspicious-activity limit has been reached. You cannot continue this examination until the examination creator reviews your unblock request."}</p>
            <p className="mt-3 rounded-xl bg-slate-800 p-4 text-sm text-slate-300"><strong>Reason:</strong> {blockNotice.reason || "The configured suspicious-activity limit was reached."}</p>
            <p className="mt-2 text-sm text-slate-300">Activity: <strong>{(blockNotice.activity_type || "suspicious activity").replaceAll("_", " ")}</strong></p>
            {blockNotice.event_details && <div className="mt-3 rounded-xl border border-amber-400/20 bg-amber-400/5 p-3 text-sm text-amber-100">
              <p>Recorded count: {blockNotice.event_details.count ?? "—"} / {blockNotice.event_details.limit ?? "—"}</p>
              {blockNotice.event_details.event_description && <p className="mt-1 text-slate-300">{blockNotice.event_details.event_description}</p>}
            </div>}
            {blockNotice.status !== "permanently_blocked" && <div className="mt-4 rounded-xl border border-white/10 p-4 text-sm">
              <p className="font-semibold">Contact the examination creator</p>
              <p className="mt-1 text-slate-300">{blockNotice.creator?.name || "Examination creator"}</p>
              {blockNotice.creator?.email && <a className="mt-1 inline-block text-cyan-300 underline" href={"mailto:" + blockNotice.creator.email}>{blockNotice.creator.email}</a>}
            </div>}
            <p className="mt-4 text-xs text-slate-400">{blockNotice.status === "permanently_blocked" ? "Your saved answers are retained. No further access to this examination is allowed." : "Your saved answers are retained for examiner review. All examination controls are disabled while access is blocked."}</p>
            <button ref={blockedReturnButtonRef} type="button" autoFocus onClick={() => router.replace("/student/dashboard")} className="mt-5 w-full rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold text-white hover:bg-blue-500">Return to Student Dashboard</button>
          </section>
        </div>
      )}
      {showFinalPhotoCapture && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/80 p-5">
          <div className="w-full max-w-lg rounded-2xl border border-white/10 bg-slate-900 p-6">
            <h2 className="text-xl font-bold">Final Examination Photo</h2>
            <p className="mt-2 text-sm leading-6 text-slate-300">Capture a final photo before submitting your examination. The photo only checks that the camera works and a person is visible. No detailed analysis is performed.</p>
            {pendingFinalPhotoUrl && <img src={pendingFinalPhotoUrl} alt="Final examination photo preview" className="mt-4 max-h-72 w-full rounded-xl border border-white/10 object-contain" />}
            {finalPhotoAnalysisStatus === "analyzing" || finalFaceCaptureBusy ? (
              <ActionProgressBar active label={finalFaceCaptureBusy ? "Saving your final photo..." : "Checking whether a person is visible..."} />
            ) : (
              <p className="mt-3 text-sm text-amber-300">
                {finalPhotoAnalysisStatus === "passed" ? "Person detected. Confirm to submit your examination." : finalPhotoAnalysisStatus === "failed" ? "No person detected. Please retake the photo." : finalFacePhotoSaved ? "Final photo saved. You can retry exam submission." : "Capture your final photo to continue."}
              </p>
            )}
            {error && <p role="alert" className="mt-3 rounded-lg bg-red-500/10 p-3 text-sm text-red-300">{error}</p>}
            <ActionProgressBar active={submitting && !finalFaceCaptureBusy} label="Submitting examination..." />
            <div className="mt-5 flex flex-wrap justify-end gap-3">
              {!pendingFinalPhoto && !finalFacePhotoSaved && <button type="button" onClick={async () => {
                const video = captureVideoRef.current;
                if (!video || !cameraStream) {
                  setError("The camera is not connected. Keep the camera active and try again.");
                  return;
                }
                setError("");
                setFinalPhotoAnalysisStatus("analyzing");
                try {
                  const photo = await captureWebcamPhoto(video, cameraStream);
                  setPendingFinalPhoto(photo);
                  setPendingFinalPhotoUrl(URL.createObjectURL(photo));
                  const result = await checkPersonInPhoto(photo);
                  if (result.ok) {
                    setFinalPhotoAnalysisStatus("passed");
                    setError("");
                  } else {
                    setFinalPhotoAnalysisStatus("failed");
                    setError(result.reason);
                  }
                } catch (captureError) {
                  setFinalPhotoAnalysisStatus("failed");
                  setError(captureError instanceof Error ? captureError.message : "Unable to capture the final photo. Please try again.");
                }
              }} disabled={!cameraStream || finalFaceCaptureBusy || finalPhotoAnalysisStatus === "analyzing"} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold disabled:opacity-50">Capture Photo</button>}
              {pendingFinalPhoto && !finalFacePhotoSaved && <button type="button" onClick={() => {
                setPendingFinalPhoto(null);
                setPendingFinalPhotoUrl("");
                setFinalPhotoAnalysisStatus("idle");
                setError("");
              }} disabled={finalFaceCaptureBusy || finalPhotoAnalysisStatus === "analyzing"} className="rounded-lg border border-white/20 px-4 py-2 text-sm">Retake Photo</button>}
              {finalFacePhotoSaved ? (
                <button type="button" onClick={() => void submitExam(false)} disabled={submitting} className="rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold disabled:opacity-50">{submitting ? "Submitting..." : "Retry Submit"}</button>
              ) : (
                <button type="button" onClick={async () => {
                  if (!pendingFinalPhoto || finalPhotoAnalysisStatus !== "passed") return;
                  const token = getExamToken();
                  if (!token) return;
                  setFinalFaceCaptureBusy(true);
                  setError("");
                  try {
                    const response = await fetch(API_URL + "/exam-sessions/final-face-capture/" + sessionId, {
                      method: "POST",
                      headers: { Authorization: "Bearer " + token, "Content-Type": "image/jpeg" },
                      body: pendingFinalPhoto,
                      cache: "no-store",
                    });
                    const data = await response.json().catch(() => ({}));
                    if (!response.ok) throw new Error(data.detail || "Unable to save the final photo.");
                    setFinalFacePhotoSaved(true);
                    await submitExam(false);
                  } catch (captureError) {
                    setError(getRequestErrorMessage(captureError, "Unable to save the final photo."));
                  } finally {
                    setFinalFaceCaptureBusy(false);
                  }
                }} disabled={!pendingFinalPhoto || finalPhotoAnalysisStatus !== "passed" || finalFaceCaptureBusy || submitting} className="rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold disabled:opacity-50">{finalFaceCaptureBusy ? "Saving..." : "Confirm and Submit"}</button>
              )}
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
