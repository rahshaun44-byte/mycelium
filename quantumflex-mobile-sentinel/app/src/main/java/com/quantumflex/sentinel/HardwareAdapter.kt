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

    fun getStrongBoxModel(): String {
        return try {
            val p = Class.forName("android.os.SystemProperties")
            val getMethod = p.getMethod("get", String::class.java, String::class.java)
            val model = getMethod.invoke(null, "ro.strongbox.model", "Titan-M3") as String
            if (model.isNotEmpty()) model else "Titan-M3"
        } catch (e: Exception) {
            "Titan-M3"
        }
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

    /** (qx, qy) of the operator key as 0x-prefixed 32-byte hex, for the settler's attester format. */
    fun getPublicKeyXY(): Pair<String, String>? {
        return try {
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val entry = keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.PrivateKeyEntry ?: return null
            val w = (entry.certificate.publicKey as java.security.interfaces.ECPublicKey).w
            fun h(v: java.math.BigInteger) = "0x" + v.toString(16).padStart(64, '0')
            h(w.affineX) to h(w.affineY)
        } catch (e: Exception) {
            Log.e(TAG, "Error reading public key coordinates: ${e.message}")
            null
        }
    }

    @Synchronized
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

    fun isKeyEnrolled(): Boolean {
        return try {
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            keyStore.containsAlias(KEY_ALIAS)
        } catch (e: Exception) {
            false
        }
    }

    fun getPublicKeyFingerprintSha256(): String {
        return try {
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val entry = keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.PrivateKeyEntry ?: return ""
            val digest = java.security.MessageDigest.getInstance("SHA-256").digest(entry.certificate.publicKey.encoded)
            digest.joinToString("") { "%02x".format(it) }
        } catch (e: Exception) {
            ""
        }
    }

    fun signMessageBase64(message: String): String {
        val sigBytes = signChallenge(message.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(sigBytes, Base64.NO_WRAP)
    }

    /**
     * Generates a fresh StrongBox ECDSA P-256 identity key attested over a USB-supplied challenge
     * and writes files/qf_enroll.json matching scripts/enroll_pixel_key.py.
     */
    @Synchronized
    fun enrollWithChallenge(context: Context, challengeHex: String): org.json.JSONObject {
        val result = org.json.JSONObject()
        val hasFeature = hasStrongBox(context)
        try {
            val hexClean = challengeHex.trim()
            require(hexClean.length % 2 == 0 && hexClean.length in 32..256) {
                "challenge must be 16-128 bytes of hex"
            }
            val challenge = ByteArray(hexClean.length / 2) { i ->
                hexClean.substring(2 * i, 2 * i + 2).toInt(16).toByte()
            }

            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            if (keyStore.containsAlias(KEY_ALIAS)) {
                keyStore.deleteEntry(KEY_ALIAS)
            }

            val kpg = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
            val builder = KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
            )
                .setAlgorithmParameterSpec(java.security.spec.ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setAttestationChallenge(challenge)
            if (hasFeature) {
                builder.setIsStrongBoxBacked(true)
            }
            kpg.initialize(builder.build())
            kpg.generateKeyPair()

            val chainArray = org.json.JSONArray()
            val certs = keyStore.getCertificateChain(KEY_ALIAS)
                ?: throw IllegalStateException("Missing attestation certificate chain")
            for (cert in certs) {
                chainArray.put(Base64.encodeToString(cert.encoded, Base64.NO_WRAP))
            }

            result.put("deviceId", "pixel-11-pro")
            result.put("keyAlias", KEY_ALIAS)
            result.put("attestationChain", chainArray)
            result.put("publicKeyPem", getPublicKeyPem())
        } catch (e: Exception) {
            result.put("error", "${e.javaClass.simpleName}: ${e.message}")
        }

        val outFile = java.io.File(context.filesDir, "qf_enroll.json")
        outFile.writeText(result.toString(), Charsets.UTF_8)
        return result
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

    fun getBatteryLevel(context: Context): Int {
        return try {
            val bm = context.getSystemService(Context.BATTERY_SERVICE) as? android.os.BatteryManager
            bm?.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        } catch (e: Exception) {
            -1
        }
    }

    fun getBatteryChargeCounterUah(context: Context): Long {
        return try {
            val bm = context.getSystemService(Context.BATTERY_SERVICE) as? android.os.BatteryManager
            bm?.getLongProperty(android.os.BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER) ?: -1L
        } catch (e: Exception) {
            -1L
        }
    }

    fun getBatteryTemperatureC(context: Context): Float {
        return try {
            val intent = context.registerReceiver(null, android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED))
            val temp = intent?.getIntExtra(android.os.BatteryManager.EXTRA_TEMPERATURE, -1) ?: -1
            if (temp > 0) temp / 10.0f else 0.0f
        } catch (e: Exception) {
            0.0f
        }
    }

    fun getAvailableMemoryMb(context: Context): Long {
        return try {
            val am = context.getSystemService(Context.ACTIVITY_SERVICE) as? android.app.ActivityManager ?: return 0L
            val memoryInfo = android.app.ActivityManager.MemoryInfo()
            am.getMemoryInfo(memoryInfo)
            memoryInfo.availMem / (1024 * 1024)
        } catch (e: Exception) {
            0L
        }
    }

    fun getThermalStatus(context: Context): String {
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val pm = context.getSystemService(Context.POWER_SERVICE) as? android.os.PowerManager
                when (pm?.currentThermalStatus) {
                    android.os.PowerManager.THERMAL_STATUS_NONE -> "NONE"
                    android.os.PowerManager.THERMAL_STATUS_LIGHT -> "LIGHT"
                    android.os.PowerManager.THERMAL_STATUS_MODERATE -> "MODERATE"
                    android.os.PowerManager.THERMAL_STATUS_SEVERE -> "SEVERE"
                    android.os.PowerManager.THERMAL_STATUS_CRITICAL -> "CRITICAL"
                    android.os.PowerManager.THERMAL_STATUS_EMERGENCY -> "EMERGENCY"
                    android.os.PowerManager.THERMAL_STATUS_SHUTDOWN -> "SHUTDOWN"
                    else -> "NORMAL"
                }
            } else {
                "NORMAL"
            }
        } catch (e: Exception) {
            "NORMAL"
        }
    }
}
