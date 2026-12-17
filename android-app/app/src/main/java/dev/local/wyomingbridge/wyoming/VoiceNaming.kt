package dev.local.wyomingbridge.wyoming

import android.speech.tts.Voice
import java.util.Locale

/**
 * Readable labels for Google TTS voice IDs.
 *
 * Android only exposes opaque IDs such as `de-de-x-deg-local`; Home
 * Assistant users cannot tell those apart. The helpers below derive a
 * stable, human-readable label from the locale, optional curated/parsed
 * gender hints, and the short ID.
 */
object VoiceNaming {

    private val KNOWN_GENDER_BY_PREFIX = mapOf(
        "de-de-x-deb" to "Female",
        "de-de-x-nfh" to "Female",
        "de-de-x-deg" to "Male",
        "en-us-x-sfg" to "Female",
        "en-us-x-tpf" to "Female",
        "en-us-x-iom" to "Male",
        "en-gb-x-gba" to "Female",
        "en-gb-x-gbb" to "Male",
        "en-gb-x-gbc" to "Female",
        "en-gb-x-gbd" to "Male",
        "en-gb-x-rjs" to "Male",
    )

    private val HASH_GENDER_REGEX = Regex("#(female|male)(?:_(\\d+))?", RegexOption.IGNORE_CASE)

    /**
     * True for the legacy alias voices (`xx-XX-language`) which internally
     * point at one of the neural `-local` voices. They are hidden from
     * Home Assistant to keep the voice picker clean.
     */
    fun isLegacyAlias(voice: Voice): Boolean = isLegacyAlias(voice.name)

    fun isLegacyAlias(name: String): Boolean = name.endsWith("-language")

    /** "de-de-x-deg-local" -> "deg" */
    fun shortId(voice: Voice): String = shortId(voice.name)

    fun shortId(name: String): String =
        name
            .removeSuffix("-local")
            .removeSuffix("-network")
            .substringAfterLast("-x-", missingDelimiterValue = name)

    /**
     * Extracts a human-readable gender/variant hint from `#female_1`/`#male_2`
     * tags or known Google TTS voice ID prefixes, or null if unknown.
     */
    fun genderLabel(name: String): String? {
        val hashMatch = HASH_GENDER_REGEX.find(name)
        if (hashMatch != null) {
            val base = hashMatch.groupValues[1].lowercase().replaceFirstChar { it.uppercase() }
            val num = hashMatch.groupValues[2]
            return if (num.isNotEmpty()) "$base $num" else base
        }
        val normalized = name.lowercase().removeSuffix("-local").removeSuffix("-network")
        return KNOWN_GENDER_BY_PREFIX[normalized]
    }

    /** "Deutsch (Deutschland) · Male (deg)" or "Deutsch (Deutschland) (xyz)" */
    fun description(voice: Voice): String =
        formatDescription(voice.locale.getDisplayName(Locale.getDefault()), voice.name)

    fun formatDescription(localeDisplayName: String, voiceName: String): String {
        val short = shortId(voiceName)
        val gender = genderLabel(voiceName)
        return if (gender != null) {
            "$localeDisplayName · $gender ($short)"
        } else {
            "$localeDisplayName ($short)"
        }
    }
}
