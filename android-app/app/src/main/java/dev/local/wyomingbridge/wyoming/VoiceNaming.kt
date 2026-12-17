package dev.local.wyomingbridge.wyoming

import android.speech.tts.Voice
import java.util.Locale

/**
 * Readable labels for Google TTS voice IDs.
 *
 * Android only exposes opaque IDs such as `de-de-x-deg-local`; Home
 * Assistant users cannot tell those apart. The helpers below derive a
 * stable, human-readable label from the locale plus the 3-letter short
 * ID, without maintaining a manual table.
 */
object VoiceNaming {

    /**
     * True for the legacy alias voices (`xx-XX-language`) which internally
     * point at one of the neural `-local` voices. They are hidden from
     * Home Assistant to keep the voice picker clean.
     */
    fun isLegacyAlias(voice: Voice): Boolean = voice.name.endsWith("-language")

    /** "de-de-x-deg-local" -> "deg" */
    fun shortId(voice: Voice): String =
        voice.name
            .removeSuffix("-local")
            .substringAfterLast("-x-", missingDelimiterValue = voice.name)

    /** "Deutsch (Deutschland) (deg)" */
    fun description(voice: Voice): String {
        val label = voice.locale.getDisplayName(Locale.getDefault())
        return "$label (${shortId(voice)})"
    }
}