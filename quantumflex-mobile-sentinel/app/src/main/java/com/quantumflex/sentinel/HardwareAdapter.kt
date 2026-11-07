package com.quantumflex.sentinel

import android.content.Context
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorManager
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.util.Base64
import android.util.Log
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature

data class StrongBoxAttestationResult(
    val hasFeature: Boolean,
    val keyCreated: Boolean,
    val isInsideSecureHardware: Boolean,
    val securityLevel: String,
    val publicKeyPem: String,
    val selfTestSignatureVerified: Boolean
)

object HardwareAdapter {
    private const val TAG = "QuantumFlexHW"
    const val KEY_ALIAS = "qflex_edge_identity"

    fun hasStrongBox(context: Context): Boolean {
        return context.packageManager.hasSystemFeature(PackageManager.FEATURE_STRONGBOX_KEYSTORE)
    }

    fun getSensorSummary(context: Context): String {
        val sm = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager ?: return "No SensorManager"
        val sensorList = sm.getSensorList(Sensor.TYPE_ALL)
        return "Sensors detected: ${sensorList.size}"
    }

    fun getPublicKeyPem(): String {
        return try {
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val entry = keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.PrivateKeyEntry ?: return ""
            val pubBytes = entry.certificate.publicKey.encoded
            val base64Pub = Base64.encodeToString(pubBytes, Base64.NO_WRAP)
            "-----BEGIN PUBLIC KEY-----\n$base64Pub\n-----END PUBLIC KEY-----"
        } catch (e: Exception) {
            Log.e(TAG, "Error getting public key PEM: ${e.message}")
            ""
        }
    }

    fun signChallenge(data: ByteArray): ByteArray {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val entry = keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.PrivateKeyEntry
            ?: throw IllegalStateException("Key alias $KEY_ALIAS not found in AndroidKeyStore")
        val signer = Signature.getInstance("SHA256withECDSA").apply {
            initSign(entry.privateKey)
            update(data)
        }
        return signer.sign()
    }

    fun auditStrongBoxIdentityKey(context: Context): StrongBoxAttestationResult {
        val hasFeature = hasStrongBox(context)
        try {
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            if (!keyStore.containsAlias(KEY_ALIAS)) {
                val kpg = KeyPairGenerator.getInstance(
                    KeyProperties.KEY_ALGORITHM_EC,
                    "AndroidKeyStore"
                )
                val challenge = "QF-STRONGBOX-ATTESTATION-CHALLENGE".toByteArray(Charsets.UTF_8)
                val builder = KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
                )
                    .setDigests(KeyProperties.DIGEST_SHA256)
                    .setAttestationChallenge(challenge)

                if (hasFeature) {
                    builder.setIsStrongBoxBacked(true)
                }

                kpg.initialize(builder.build())
                kpg.generateKeyPair()
                Log.i(TAG, "Generated hardware EC key: $KEY_ALIAS (StrongBox=$hasFeature)")
            }

            val entry = keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.PrivateKeyEntry
            if (entry == null) {
                return StrongBoxAttestationResult(hasFeature, false, false, "MISSING_KEY", "", false)
            }

            val privKey = entry.privateKey
            val pubKey = entry.certificate.publicKey

            // Inspect KeyInfo metadata
            val keyFactory = KeyFactory.getInstance(privKey.algorithm, "AndroidKeyStore")
            val keyInfo = keyFactory.getKeySpec(privKey, KeyInfo::class.java)

            val insideSecureHw = keyInfo.isInsideSecureHardware
            val secLevel = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                when (keyInfo.securityLevel) {
                    KeyProperties.SECURITY_LEVEL_STRONGBOX -> "STRONGBOX"
                    KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> "TEE"
                    else -> "SOFTWARE"
                }
            } else {
                if (insideSecureHw) "SECURE_HARDWARE" else "SOFTWARE"
            }

            // Export public key in standard PEM
            val pubBytes = pubKey.encoded
            val base64Pub = Base64.encodeToString(pubBytes, Base64.NO_WRAP)
            val pem = "-----BEGIN PUBLIC KEY-----\n$base64Pub\n-----END PUBLIC KEY-----"
            Log.i(TAG, "PIXEL STRONGBOX PUBLIC KEY PEM:\n$pem")

            // Self-test sign and verify with hardware key
            val signData = "QF-NODE-HEARTBEAT-TEST".toByteArray(Charsets.UTF_8)
            val signer = Signature.getInstance("SHA256withECDSA").apply {
                initSign(privKey)
                update(signData)
            }
            val sig = signer.sign()

            val verifier = Signature.getInstance("SHA256withECDSA").apply {
                initVerify(pubKey)
                update(signData)
            }
            val verified = verifier.verify(sig)

            return StrongBoxAttestationResult(
                hasFeature = hasFeature,
                keyCreated = true,
                isInsideSecureHardware = insideSecureHw,
                securityLevel = secLevel,
                publicKeyPem = pem,
                selfTestSignatureVerified = verified
            )
        } catch (e: Exception) {
            Log.e(TAG, "StrongBox key audit failure: ${e.message}", e)
            return StrongBoxAttestationResult(
                hasFeature = hasFeature,
                keyCreated = false,
                isInsideSecureHardware = false,
                securityLevel = "ERROR: ${e.message}",
                publicKeyPem = "",
                selfTestSignatureVerified = false
            )
        }
    }
}
