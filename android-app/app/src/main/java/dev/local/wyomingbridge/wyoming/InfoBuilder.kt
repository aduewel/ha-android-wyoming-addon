package dev.local.wyomingbridge.wyoming

import org.json.JSONArray
import org.json.JSONObject

/** Builds the `info` payload advertised in response to a `describe` event. */
object InfoBuilder {
    private const val PROGRAM_NAME = "Android Wyoming Voice Bridge"
    private const val ATTRIBUTION_URL = "https://github.com/duewel1982/ha-android-wyoming-addon"

    fun build(asrLanguages: List<String>, ttsVoices: List<JSONObject>): JSONObject {
        val attribution =
            JSONObject()
                .put("name", "André Düwel")
                .put("url", ATTRIBUTION_URL)

        val asr =
            JSONArray().put(
                JSONObject()
                    .put("name", "$PROGRAM_NAME STT")
                    .put("attribution", attribution)
                    .put("installed", true)
                    .put(
                        "models",
                        JSONArray().put(
                            JSONObject()
                                .put("name", "On-device speech recognition")
                                .put("languages", JSONArray(asrLanguages))
                                .put("attribution", attribution)
                                .put("installed", true),
                        ),
                    )
                    .put("requires_external_vad", false)
                    .put("prefers_auto_gain_enabled", false)
                    .put("prefers_noise_reduction_enabled", false)
                    .put("supports_transcript_streaming", false),
            )

        val tts =
            JSONArray().put(
                JSONObject()
                    .put("name", "$PROGRAM_NAME TTS")
                    .put("attribution", attribution)
                    .put("installed", true)
                    .put("voices", JSONArray(ttsVoices))
                    .put("supports_synthesize_streaming", false),
            )

        return JSONObject()
            .put("asr", asr)
            .put("tts", tts)
            .put("wake", JSONArray())
            .put("intent", JSONArray())
            .put("satellite", JSONArray())
    }
}