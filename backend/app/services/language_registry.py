from backend.app.schemas import LanguageCapability

# Verified against installed sarvamai SDK (saaras:v4 STT & bulbul:v4-flash TTS).
# International languages below are supported by Sarvam 105B text execution only,
# and are explicitly marked text_only_fallback without advertising STT/TTS.
_LANGUAGE_CAPABILITIES: tuple[LanguageCapability, ...] = (
    LanguageCapability(
        name="English",
        native_name="English",
        code="en-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="shubh_enhi_ads",
    ),
    LanguageCapability(
        name="Hindi",
        native_name="हिन्दी",
        code="hi-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="shubh_hi_customer",
    ),
    LanguageCapability(
        name="Marathi",
        native_name="मराठी",
        code="mr-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="ishita_mr_conversational",
    ),
    LanguageCapability(
        name="Bengali",
        native_name="বাংলা",
        code="bn-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="roopa_bn_conversational",
    ),
    LanguageCapability(
        name="Gujarati",
        native_name="ગુજરાતી",
        code="gu-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="pooja_gu_conversational",
    ),
    LanguageCapability(
        name="Tamil",
        native_name="தமிழ்",
        code="ta-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="gokul_ta_narration",
    ),
    LanguageCapability(
        name="Telugu",
        native_name="తెలుగు",
        code="te-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="kavitha_te_conversation",
    ),
    LanguageCapability(
        name="Kannada",
        native_name="ಕನ್ನಡ",
        code="kn-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="chaitra_kn_conversation",
    ),
    LanguageCapability(
        name="Malayalam",
        native_name="മലയാളം",
        code="ml-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="shubh",
    ),
    LanguageCapability(
        name="Punjabi",
        native_name="ਪੰਜਾਬੀ",
        code="pa-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="anand_pa_conversation",
    ),
    LanguageCapability(
        name="Odia",
        native_name="ଓଡ଼ିଆ",
        code="od-IN",
        transcription_supported=True,
        tts_supported=True,
        auto_detect_supported=True,
        codemix_supported=True,
        text_execution_supported=True,
        availability_status="full_voice_and_text",
        default_speaker="shubh",
    ),
    LanguageCapability(
        name="French",
        native_name="Français",
        code="fr-FR",
        transcription_supported=False,
        tts_supported=False,
        auto_detect_supported=False,
        codemix_supported=False,
        text_execution_supported=True,
        availability_status="text_only_fallback",
        fallback_message="Voice STT/TTS is not supported for French by Saaras v4 / Bulbul v4 Flash; text workflow execution is supported.",
    ),
    LanguageCapability(
        name="German",
        native_name="Deutsch",
        code="de-DE",
        transcription_supported=False,
        tts_supported=False,
        auto_detect_supported=False,
        codemix_supported=False,
        text_execution_supported=True,
        availability_status="text_only_fallback",
        fallback_message="Voice STT/TTS is not supported for German by Saaras v4 / Bulbul v4 Flash; text workflow execution is supported.",
    ),
    LanguageCapability(
        name="Spanish",
        native_name="Español",
        code="es-ES",
        transcription_supported=False,
        tts_supported=False,
        auto_detect_supported=False,
        codemix_supported=False,
        text_execution_supported=True,
        availability_status="text_only_fallback",
        fallback_message="Voice STT/TTS is not supported for Spanish by Saaras v4 / Bulbul v4 Flash; text workflow execution is supported.",
    ),
    LanguageCapability(
        name="Arabic",
        native_name="العربية",
        code="ar-SA",
        transcription_supported=False,
        tts_supported=False,
        auto_detect_supported=False,
        codemix_supported=False,
        text_execution_supported=True,
        availability_status="text_only_fallback",
        fallback_message="Voice STT/TTS is not supported for Arabic by Saaras v4 / Bulbul v4 Flash; text workflow execution is supported.",
    ),
    LanguageCapability(
        name="Japanese",
        native_name="日本語",
        code="ja-JP",
        transcription_supported=False,
        tts_supported=False,
        auto_detect_supported=False,
        codemix_supported=False,
        text_execution_supported=True,
        availability_status="text_only_fallback",
        fallback_message="Voice STT/TTS is not supported for Japanese by Saaras v4 / Bulbul v4 Flash; text workflow execution is supported.",
    ),
    LanguageCapability(
        name="Chinese",
        native_name="中文",
        code="zh-CN",
        transcription_supported=False,
        tts_supported=False,
        auto_detect_supported=False,
        codemix_supported=False,
        text_execution_supported=True,
        availability_status="text_only_fallback",
        fallback_message="Voice STT/TTS is not supported for Chinese by Saaras v4 / Bulbul v4 Flash; text workflow execution is supported.",
    ),
)

_BY_CODE: dict[str, LanguageCapability] = {
    cap.code: cap for cap in _LANGUAGE_CAPABILITIES
}


def list_language_capabilities() -> list[LanguageCapability]:
    """Return all registered language capabilities."""
    return list(_LANGUAGE_CAPABILITIES)


def get_language_capability(code: str) -> LanguageCapability | None:
    """Look up a language capability by BCP-47 code."""
    return _BY_CODE.get(code.strip())


def is_stt_supported(code: str) -> bool:
    """Return True if Saaras v4 supports this language (or 'unknown' auto-detect)."""
    cleaned = code.strip()
    if cleaned in ("unknown", "auto"):
        return True
    cap = get_language_capability(cleaned)
    return bool(cap and cap.transcription_supported)


def is_tts_supported(code: str) -> bool:
    """Return True if Bulbul v4 Flash supports this language."""
    cap = get_language_capability(code)
    return bool(cap and cap.tts_supported)
