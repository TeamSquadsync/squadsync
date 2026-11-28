package app.squadsync.android

import android.content.Context
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity

/** One place for Android's BiometricPrompt: app unlock and the "Approve & send" gate. */
object Biometrics {
    /** Unlocking the app needs a real fingerprint or face. */
    const val FOR_UNLOCK = BIOMETRIC_WEAK

    /** Approving a send also accepts the phone's PIN / pattern, so phones without biometrics still have a gate. */
    const val FOR_APPROVAL = BIOMETRIC_WEAK or DEVICE_CREDENTIAL

    enum class Result { OK, CANCELLED, UNAVAILABLE }

    fun canUnlock(context: Context): Boolean =
        BiometricManager.from(context).canAuthenticate(FOR_UNLOCK) == BiometricManager.BIOMETRIC_SUCCESS

    /** Why biometric unlock cannot be offered, in words. Null when it can. */
    fun unlockProblem(context: Context): String? =
        when (BiometricManager.from(context).canAuthenticate(FOR_UNLOCK)) {
            BiometricManager.BIOMETRIC_SUCCESS -> null
            BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED ->
                "No fingerprint or face is set up on this phone yet. Set one up to use biometric unlock."
            BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE ->
                "This phone has no fingerprint or face sensor. You will sign in with your password."
            else -> "Biometric unlock is not available on this phone right now."
        }

    fun noneEnrolled(context: Context): Boolean =
        BiometricManager.from(context).canAuthenticate(FOR_UNLOCK) == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED

    fun prompt(activity: FragmentActivity, title: String, subtitle: String, authenticators: Int,
               cancelLabel: String, onResult: (Result) -> Unit) {
        if (BiometricManager.from(activity).canAuthenticate(authenticators) != BiometricManager.BIOMETRIC_SUCCESS) {
            onResult(Result.UNAVAILABLE)
            return
        }
        val callback = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = onResult(Result.OK)

            override fun onAuthenticationError(code: Int, message: CharSequence) = onResult(
                when (code) {
                    BiometricPrompt.ERROR_HW_UNAVAILABLE, BiometricPrompt.ERROR_HW_NOT_PRESENT,
                    BiometricPrompt.ERROR_NO_BIOMETRICS, BiometricPrompt.ERROR_NO_DEVICE_CREDENTIAL -> Result.UNAVAILABLE
                    else -> Result.CANCELLED     // user cancelled, too many attempts, timeout
                }
            )
            // onAuthenticationFailed (finger not recognised): the system prompt stays open and lets them retry.
        }
        val info = BiometricPrompt.PromptInfo.Builder()
            .setTitle(title)
            .setSubtitle(subtitle)
            .setAllowedAuthenticators(authenticators)
            .apply { if ((authenticators and DEVICE_CREDENTIAL) == 0) setNegativeButtonText(cancelLabel) }
            .build()
        BiometricPrompt(activity, ContextCompat.getMainExecutor(activity), callback).authenticate(info)
    }
}
