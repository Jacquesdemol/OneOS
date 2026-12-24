package com.fahadali.oneos.core.model

/**
 * Experimental tester builds. Only an APK built with `-Poneos.a17OnA16=true` (versionName `-oneui8testN`) sets
 * [a17OnA16]: One UI 9.5 ([Images.ID_ONEUI95], Android 17, SDK 37) on phones still on One UI 8.0/8.5 (Android 16,
 * SDK 36). Every other build, and every unit test that does not ask for it, keeps the rule that a guest is the
 * phone's Android version.
 *
 * Why this one pair can be tried: the One UI 9.5 set's guard jars read the phone's installd codes at runtime by
 * name and signature and refuse a call the phone's table does not have (OneOSInstalldCodes, guest_installd_abi.py),
 * and IGateKeeperService codes 1-6 are the same in AOSP Android 16 and One UI 9.5 (7 and 8 are new, refused by an
 * Android 16 host). The set's camera codes are One UI 9.0's, so the session keeps the camera off on such a phone
 * (guest_prepare.sh), and the guest reports its own Android version (guest_props.sh).
 */
object Experimental {
    /**
     * Set once by the app (OneOsApplication, from BuildConfig.A17_ON_A16) before anything reads [Profiles.BUILT_IN],
     * which is built from it. False in every normal build.
     */
    @Volatile
    var a17OnA16: Boolean = false

    /**
     * ColorOS 17 on the One UI 8 phones ([COLOROS_A16_PROFILES], [Profiles.withColorOsOnA16]): set with [a17OnA16]
     * from BuildConfig.COLOROS_ON_A16 before [Profiles.BUILT_IN].
     */
    @Volatile
    var colorOsOnA16: Boolean = false

    /**
     * Evolution X on the S22s held on One UI 8 (0.5.57): with [a17OnA16], the S22 series also offers the
     * AOSP-family systems with their One UI 8 sets ([AOSP_A16_SETS], [Profiles.withAospOnA16]). Set with [a17OnA16],
     * before [Profiles.BUILT_IN].
     */
    @Volatile
    var aospOnA16: Boolean = false

    /** The AOSP-family images an S22 on One UI 8 may run in a [aospOnA16] build, each only with its One UI 8 set. */
    val AOSP_A16_SETS: Map<String, String> = mapOf(
        Images.ID_EVOX_GARNET to PackageSets.ID_EVOX_A16,
        // 0.5.62 tester APK (owner 12-06: "Follow oneui 8 as tester"): Pixel 18 with its One UI 8 set.
        Images.ID_PIXEL18_PANTHER to PackageSets.ID_PIXEL18_A16,
        // 0.5.69 (owner 12-11: "pixelOS, evoX and infinityX for OneUI 8 devices"): every build, every One UI 8 phone.
        Images.ID_PIXELOS_ONYX to PackageSets.ID_PIXELOS_A16,
        Images.ID_INFINITYX to PackageSets.ID_INFINITYX_A16,
        Images.ID_LINEAGE to PackageSets.ID_LINEAGE_A16,
        Images.ID_RISING_REVIVED to PackageSets.ID_RISING_A16,
    )

    /**
     * The phone's SDK, set by the app before the profiles are first read (0: not known, as in unit tests). One UI 9.5
     * beta 2 (0.5.57): [Profiles.withOneUi95OnA16] swaps in the One UI 8 set only on an SDK 36 phone.
     */
    @Volatile
    var hostSdk: Int = 0

    /** The phone's SDK the tester build accepts under an SDK 37 image (One UI 8.0 and 8.5). */
    const val A16_HOST_SDK = 36

    /** The image's SDK it accepts there. */
    const val A17_IMAGE_SDK = 37

    /** The SDK 37 images the tester build accepts on an SDK 36 phone: One UI 9.5, Infinity-X, ColorOS 17, Nothing OS 5, Evolution X, HyperOS 4 Global, and RisingOS Revived. */
    val A17_ON_A16_IMAGES: Set<String> = setOf(Images.ID_ONEUI95, Images.ID_INFINITYX, Images.ID_FIND_X9U_IN_1105, Images.ID_NOTHING_ASTEROIDS, Images.ID_EVOX_GARNET, Images.ID_HYPEROS_HONGKONG, Images.ID_RISING_REVIVED)

    /**
     * One UI 9.5 on a One UI 8 phone, in a build with [on]; Infinity-X, ColorOS 17 ([PackageSets.ID_COLOROS17_A16] /
     * [PackageSets.ID_X9U_IN_1105_A16]), Nothing OS 5 ([PackageSets.ID_NOTHING_A_A16]), HyperOS 4 Global ([PackageSets.ID_HYPER_HK_A16]),
     * OxygenOS 17 Pad, or Evolution X / PixelOS / LineageOS / Pixel 18 ([AOSP_A16_SETS]).
     */
    fun a17OnA16Pair(hostSdk: Int, image: ImageRef?, on: Boolean = a17OnA16, setId: String? = null): Boolean =
        on &&
            hostSdk == A16_HOST_SDK &&
            image != null &&
            image.sdk == A17_IMAGE_SDK &&
            (
                image.id == Images.ID_ONEUI95 ||
                    (image.id == Images.ID_INFINITYX && (setId == null || setId == PackageSets.ID_INFINITYX_A16)) ||
                    (image.id == Images.ID_FIND_X9U_IN_1105 && (setId == PackageSets.ID_COLOROS17_A16 || setId == PackageSets.ID_X9U_IN_1105_A16)) ||
                    (image.id == Images.ID_NOTHING_ASTEROIDS && setId == PackageSets.ID_NOTHING_A_A16) ||
                    (image.id == Images.ID_HYPEROS_HONGKONG && setId == PackageSets.ID_HYPER_HK_A16) ||
                    (image.id == Images.ID_OXYGEN17_PAD && setId == PackageSets.ID_OXYGEN17_PAD) ||
                    (setId != null && AOSP_A16_SETS[image.id] == setId)
                )

    fun a17OnA16Pair(hostSdk: Int, image: ImageRef?, on: Boolean = a17OnA16, profile: PhoneProfile): Boolean =
        a17OnA16Pair(hostSdk, image, on, profile.choice(image?.id ?: "")?.packageSetId)

    /** [profile] offers an A17-on-A16 system to this SDK [hostSdk] phone in a build with [on] (no system chosen yet). */
    fun a17OnA16Offered(hostSdk: Int, profile: PhoneProfile?, on: Boolean = a17OnA16, images: List<ImageRef> = Images.ALL): Boolean =
        profile != null && profile.choices.any { a17OnA16Pair(hostSdk, Images.byId(it.imageId, images), on, it.packageSetId) }
}
