from typing import Literal
from sarvamai.core.api_error import ApiError

from backend.app.schemas import VoiceSynthesizeResponse, VoiceTranscribeResponse
from backend.app.services import language_registry, sarvam_service

STT_MODEL = "saaras:v4"
TTS_MODEL = "bulbul:v4-flash"
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB


class VoiceUnsupportedLanguageError(ValueError):
    """Raised when a requested language is not supported by the voice model."""


def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "audio.webm",
    language_code: str = "unknown",
    mode: Literal["transcribe", "translate", "verbatim", "translit", "codemix"] = "codemix",
) -> VoiceTranscribeResponse:
    """Transcribe audio with Saaras v4, supporting auto-detection and code-mixing."""
    if not audio_bytes:
        raise ValueError("Audio payload must not be empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio file exceeds the 10 MB upload limit.")

    normalized_code = "unknown" if language_code in ("", "auto", "unknown") else language_code.strip()
    if not language_registry.is_stt_supported(normalized_code):
        cap = language_registry.get_language_capability(normalized_code)
        label = cap.name if cap else normalized_code
        raise VoiceUnsupportedLanguageError(
            f"Voice transcription (Saaras v4) is not supported for {label}. Please use text input."
        )

    client = sarvam_service.get_sarvam_client()
    try:
        resp = client.speech_to_text.transcribe(
            file=(filename, audio_bytes),
            model=STT_MODEL,
            mode=mode,
            language_code=normalized_code,
        )
    except ApiError as exc:
        raise sarvam_service.SarvamUpstreamError(
            f"Sarvam STT error (status {getattr(exc, 'status_code', None)})."
        ) from exc
    except Exception as exc:
        raise sarvam_service.SarvamUpstreamError(
            "Failed to transcribe audio with Sarvam STT."
        ) from exc

    transcript = getattr(resp, "transcript", None) or ""
    detected_lang = getattr(resp, "language_code", None)
    return VoiceTranscribeResponse(
        transcript=transcript.strip(),
        detected_language_code=detected_lang,
        mode=mode,
        model=STT_MODEL,
    )


def synthesize_speech(
    text: str,
    language_code: str,
    speaker: str | None = None,
) -> VoiceSynthesizeResponse:
    """Generate speech audio with Bulbul v4 Flash for verified languages only."""
    cleaned_text = text.strip()
    if not cleaned_text:
        raise ValueError("text must not be empty.")

    cap = language_registry.get_language_capability(language_code)
    if cap is None or not cap.tts_supported:
        label = cap.name if cap else language_code
        raise VoiceUnsupportedLanguageError(
            f"Speech generation (Bulbul v4 Flash) is not supported for {label}. Displaying text response instead."
        )

    chosen_speaker = (speaker or cap.default_speaker or "shubh_enhi_ads").strip()
    client = sarvam_service.get_sarvam_client()
    try:
        resp = client.text_to_speech.convert(
            text=cleaned_text,
            language_code=cap.code,
            model=TTS_MODEL,
            speaker=chosen_speaker,
            output_audio_codec="wav",
        )
    except ApiError as exc:
        raise sarvam_service.SarvamUpstreamError(
            f"Sarvam TTS error (status {getattr(exc, 'status_code', None)})."
        ) from exc
    except Exception as exc:
        raise sarvam_service.SarvamUpstreamError(
            "Failed to synthesize speech with Sarvam TTS."
        ) from exc

    audios = getattr(resp, "audios", None) or []
    if not audios:
        raise sarvam_service.SarvamUpstreamError("Sarvam TTS returned no audio.")

    return VoiceSynthesizeResponse(
        audio_base64=audios[0],
        content_type="audio/wav",
        language_code=cap.code,
        speaker=chosen_speaker,
        model=TTS_MODEL,
    )
