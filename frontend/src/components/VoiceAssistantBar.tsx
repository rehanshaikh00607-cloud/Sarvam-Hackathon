import { useEffect, useRef, useState } from "react";

export interface LanguageCapability {
  name: string;
  native_name: string;
  code: string;
  transcription_supported: boolean;
  tts_supported: boolean;
  auto_detect_supported: boolean;
  codemix_supported: boolean;
  text_execution_supported: boolean;
  availability_status: "full_voice_and_text" | "text_only_fallback" | "unavailable";
  default_speaker: string | null;
  fallback_message: string | null;
}

interface VoiceAssistantBarProps {
  inputLanguage: string;
  preferredResponseLanguage: string;
  onInputLanguageChange: (code: string) => void;
  onPreferredResponseLanguageChange: (code: string) => void;
  onTranscriptReady: (transcript: string, detectedCode: string | null) => void;
  languages: LanguageCapability[];
  disabled?: boolean;
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      const result = typeof reader.result === "string" ? reader.result : "";
      const commaIdx = result.indexOf(",");
      resolve(commaIdx >= 0 ? result.slice(commaIdx + 1) : result);
    };
    reader.onerror = () => reject(new Error("Failed to read recorded audio."));
    reader.readAsDataURL(blob);
  });
}

export default function VoiceAssistantBar({
  inputLanguage,
  preferredResponseLanguage,
  onInputLanguageChange,
  onPreferredResponseLanguageChange,
  onTranscriptReady,
  languages,
  disabled = false,
}: VoiceAssistantBarProps) {
  const [isRecording, setIsRecording] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [detectedInfo, setDetectedInfo] = useState<string | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const recordingTimerRef = useRef<number | null>(null);
  const isTranscribingRef = useRef(false);
  const chunksRef = useRef<BlobPart[]>([]);

  function stopMicStream() {
    if (recordingTimerRef.current !== null) {
      window.clearTimeout(recordingTimerRef.current);
      recordingTimerRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
  }

  useEffect(() => {
    return () => {
      if (
        mediaRecorderRef.current &&
        mediaRecorderRef.current.state !== "inactive"
      ) {
        mediaRecorderRef.current.stop();
      }
      stopMicStream();
    };
  }, []);

  const selectedCap = languages.find((l) => l.code === inputLanguage);
  const sttSupportedForSelected =
    inputLanguage === "unknown" || Boolean(selectedCap?.transcription_supported);
  const hasMediaRecorder =
    typeof navigator !== "undefined" &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof MediaRecorder !== "undefined";

  async function handleToggleRecording() {
    if (isTranscribingRef.current || isTranscribing || disabled) return;
    setVoiceError(null);

    if (isRecording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
      return;
    }

    if (!sttSupportedForSelected) {
      setVoiceError(
        selectedCap?.fallback_message ||
          "Voice transcription is unavailable for this language. Please type your instruction."
      );
      return;
    }

    if (!hasMediaRecorder) {
      setVoiceError("Microphone recording is unavailable in this browser.");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const preferredTypes = [
        "audio/webm;codecs=opus",
        "audio/webm",
        "audio/mp4",
      ];
      const supportedType =
        typeof MediaRecorder.isTypeSupported === "function"
          ? preferredTypes.find((t) => MediaRecorder.isTypeSupported(t))
          : undefined;
      const recorder = supportedType
        ? new MediaRecorder(stream, { mimeType: supportedType })
        : new MediaRecorder(stream);
      chunksRef.current = [];

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };

      recorder.onstop = async () => {
        stopMicStream();
        const audioBlob = new Blob(chunksRef.current, {
          type: recorder.mimeType || supportedType || "audio/webm",
        });
        chunksRef.current = [];
        if (audioBlob.size === 0) {
          setVoiceError("No audio was captured. Please try speaking again.");
          return;
        }
        if (audioBlob.size > 10 * 1024 * 1024) {
          setVoiceError("Recording exceeds the 10 MB limit. Please record a shorter clip.");
          return;
        }

        isTranscribingRef.current = true;
        setIsTranscribing(true);
        try {
          const base64 = await blobToBase64(audioBlob);
          const res = await fetch("/api/voice/transcribe", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              audio_base64: base64,
              filename: audioBlob.type.includes("mp4") ? "voice-input.mp4" : "voice-input.webm",
              language_code: inputLanguage,
              mode: "codemix",
            }),
          });
          if (!res.ok) {
            const errBody = await res.json().catch(() => null);
            throw new Error(
              errBody?.detail || `Transcription failed (HTTP ${res.status}).`
            );
          }
          const data: {
            transcript: string;
            detected_language_code: string | null;
          } = await res.json();
          if (data.transcript) {
            onTranscriptReady(data.transcript, data.detected_language_code);
            setDetectedInfo(
              data.detected_language_code
                ? `Detected: ${data.detected_language_code}`
                : "Transcribed"
            );
          } else {
            setVoiceError("No speech detected in recording. Please try again.");
          }
        } catch (err) {
          setVoiceError(
            err instanceof Error && err.message
              ? err.message
              : "Unable to transcribe audio."
          );
        } finally {
          isTranscribingRef.current = false;
          setIsTranscribing(false);
        }
      };

      mediaRecorderRef.current = recorder;
      recorder.start();
      setIsRecording(true);
      // Enforce 30-second max clip duration (Saaras v4 REST limit)
      recordingTimerRef.current = window.setTimeout(() => {
        if (mediaRecorderRef.current && mediaRecorderRef.current.state === "recording") {
          mediaRecorderRef.current.stop();
          setIsRecording(false);
        }
      }, 30000);
    } catch {
      stopMicStream();
      setVoiceError("Microphone permission denied or unavailable.");
      setIsRecording(false);
    }
  }

  return (
    <div className="approval-panel" aria-label="Multilingual voice controls">
      <div className="approval-row">
        <label className="field">
          <span className="field-label">Input Language</span>
          <select
            className="field-input"
            value={inputLanguage}
            onChange={(e) => {
              onInputLanguageChange(e.target.value);
              setVoiceError(null);
            }}
            disabled={disabled || isRecording || isTranscribing}
          >
            <option value="unknown">Auto-detect (Code-mix)</option>
            {languages.map((lang) => (
              <option key={lang.code} value={lang.code}>
                {lang.name} ({lang.native_name})
                {lang.availability_status === "text_only_fallback"
                  ? " — Text only"
                  : ""}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span className="field-label">Response Language</span>
          <select
            className="field-input"
            value={preferredResponseLanguage}
            onChange={(e) => onPreferredResponseLanguageChange(e.target.value)}
            disabled={disabled}
          >
            <option value="auto">Match input language</option>
            {languages.map((lang) => (
              <option key={lang.code} value={lang.code}>
                {lang.name} ({lang.native_name})
                {!lang.tts_supported ? " — Text only" : ""}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="execution-preview-actions">
        <button
          type="button"
          className={isRecording ? "delete-button" : "edit-button"}
          onClick={handleToggleRecording}
          disabled={
            disabled || isTranscribing || !sttSupportedForSelected || !hasMediaRecorder
          }
        >
          {isTranscribing
            ? "Transcribing..."
            : isRecording
            ? "Stop Recording"
            : "Speak Instruction"}
        </button>

        {!sttSupportedForSelected && selectedCap?.fallback_message && (
          <span className="doc-timestamp">{selectedCap.fallback_message}</span>
        )}
        {detectedInfo && <span className="badge badge-tool">{detectedInfo}</span>}
      </div>

      {voiceError && (
        <div className="step-error" role="alert">
          {voiceError}
        </div>
      )}
    </div>
  );
}
