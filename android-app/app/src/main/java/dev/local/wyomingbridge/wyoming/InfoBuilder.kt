package dev.local.wyomingbridge.wyoming

import org.json.JSONArray
import org.json.JSONObject

/** Builds the `info` payload advertised in response to a `describe` event.
 *
 * Only the programs that actually have content are included: the STT endpoint
 * advertises `asr` only, the TTS endpoint `tts` only. Home Assistant creates
 * one entity per advertised program, so an empty counterpart would produce a
 * broken entity (e.g. a TTS provider without any voice has no default
 * language and fails to add).
 */
object InfoBuilder {
    private const val PROGRAM_NAME = "Android Wyoming Voice Bridge"
    private const val ATTRIBUTION_URL = "https://github.com/aduewel/ha-android-wyoming-addon"

    fun build(asrLanguages: List<String>, ttsVoices: List<JSONObject>): JSONObject {
        val attribution =
            JSONObject()
                .put("name", "André Düwel")
                .put("url", ATTRIBUTION_URL)

        val info = JSONObject()

        if (asrLanguages.isNotEmpty()) {
            info.put(
                "asr",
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
                ),
            )
        }

        if (ttsVoices.isNotEmpty()) {
            // The wyoming library requires `attribution` on every voice
            // (Artifact.attribution has no default), so inject ours.
            val voices =
                JSONArray().apply {
                    for (voice in ttsVoices) {
                        if (!voice.has("attribution")) voice.put("attribution", attribution)
                        put(voice)
                    }
                }
            info.put(
                "tts",
                JSONArray().put(
                    JSONObject()
                        .put("name", "$PROGRAM_NAME TTS")
                        .put("attribution", attribution)
                        .put("installed", true)
                        .put("voices", voices)
                        .put("supports_synthesize_streaming", false),
                ),
            )
        }

        // Note: "satellite" is a single object in the Wyoming protocol, not a
        // list — the wyoming Python library parses it with Satellite.from_dict
        // and crashes on an empty array. Omit the key entirely when unused.
        return info
    }
}
