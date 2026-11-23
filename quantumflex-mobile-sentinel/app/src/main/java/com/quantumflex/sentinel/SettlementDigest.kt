package com.quantumflex.sentinel

import java.math.BigInteger

/**
 * On-device EIP-712 digest for QuantumFlexUSDCSettler (domain "QuantumFlexUSDCSettler", "2").
 *
 * The phone computes the digest itself from the fields it shows the operator, so it signs
 * exactly what is displayed ("what you see is what you sign"); it never signs a hash
 * handed to it by a page. The settler verifies P256.verify(sha256(digest), r, s, qx, qy)
 * with low-s, which is SHA256withECDSA over the 32 digest bytes plus [toLowSRaw].
 * Pure JVM: unit-tested against a digest read from the live Arc testnet contract.
 */
object SettlementDigest {
    /** Chains the operator key will sign for. Mainnet is deliberately absent (financial freeze). */
    val ALLOWED_CHAINS = mapOf(5042002L to "Arc testnet", 84532L to "Base Sepolia")

    private val ADDR_RE = Regex("^0x[0-9a-fA-F]{40}$")
    private val B32_RE = Regex("^0x[0-9a-fA-F]{64}$")
    private val JOB_RE = Regex("^[A-Za-z0-9._:-]{1,128}$")

    private val DOMAIN_TYPEHASH = Keccak256.hash(
        "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)".toByteArray())
    private val SETTLEMENT_TYPEHASH = Keccak256.hash(
        ("Settlement(bytes32 blockHash,string jobId,address recipient,uint256 amountUSDC," +
            "uint256 correlationBps,int256 witnessUcbBps,uint256 deadline)").toByteArray())
    private val NAME_HASH = Keccak256.hash("QuantumFlexUSDCSettler".toByteArray())
    private val VERSION_HASH = Keccak256.hash("2".toByteArray())

    val P256_N = BigInteger("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16)
    private val HALF_N = P256_N.shiftRight(1)

    data class Settlement(
        val chainId: Long,
        val settler: String,
        val blockHash: String,
        val jobId: String,
        val recipient: String,
        val amountUsdc6: BigInteger,
        val correlationBps: BigInteger,
        val witnessUcbBps: BigInteger,
        val deadline: Long,
    ) {
        /** Human-readable USDC amount for the confirmation screen. */
        fun amountDisplay(): String = amountUsdc6.toBigDecimal().movePointLeft(6).stripTrailingZeros().toPlainString()
    }

    /** Returns a list of reasons the settlement must not be signed; empty means OK. */
    fun problems(s: Settlement, nowSeconds: Long): List<String> {
        val p = mutableListOf<String>()
        if (s.chainId !in ALLOWED_CHAINS) p += "chain ${s.chainId} is not allowed"
        if (!ADDR_RE.matches(s.settler)) p += "settler is not an address"
        if (!ADDR_RE.matches(s.recipient)) p += "recipient is not an address"
        if (!B32_RE.matches(s.blockHash)) p += "blockHash is not 32 bytes"
        if (!JOB_RE.matches(s.jobId)) p += "jobId has unexpected characters"
        if (s.amountUsdc6.signum() <= 0) p += "amount must be positive"
        if (s.correlationBps.signum() < 0 || s.correlationBps > BigInteger.valueOf(10_000)) p += "correlation out of range"
        if (s.deadline <= nowSeconds) p += "deadline has passed"
        if (s.deadline > nowSeconds + 24 * 3600) p += "deadline is more than 24 h away"
        return p
    }

    fun digest(s: Settlement): ByteArray {
        val domain = Keccak256.hash(concat(
            DOMAIN_TYPEHASH, NAME_HASH, VERSION_HASH, uint(BigInteger.valueOf(s.chainId)), address(s.settler)))
        val struct = Keccak256.hash(concat(
            SETTLEMENT_TYPEHASH,
            hex32(s.blockHash),
            Keccak256.hash(s.jobId.toByteArray(Charsets.UTF_8)),
            address(s.recipient),
            uint(s.amountUsdc6),
            uint(s.correlationBps),
            int256(s.witnessUcbBps),
            uint(BigInteger.valueOf(s.deadline)),
        ))
        return Keccak256.hash(concat(byteArrayOf(0x19, 0x01), domain, struct))
    }

    /** DER ECDSA signature -> 64 bytes r||s with s folded to the low half (OpenZeppelin P256). */
    fun toLowSRaw(der: ByteArray): ByteArray {
        var i = 0
        require(der[i++].toInt() == 0x30) { "not a DER sequence" }
        i += if (der[i].toInt() and 0x80 != 0) 1 + (der[i].toInt() and 0x7f) else 1
        fun readInt(): BigInteger {
            require(der[i++].toInt() == 0x02) { "not a DER integer" }
            val len = der[i++].toInt()
            val v = BigInteger(1, der.copyOfRange(i, i + len)); i += len; return v
        }
        val r = readInt()
        var s = readInt()
        if (s > HALF_N) s = P256_N.subtract(s)
        return concat(fixed32(r), fixed32(s))
    }

    fun hex(b: ByteArray): String = "0x" + b.joinToString("") { "%02x".format(it) }

    private fun concat(vararg parts: ByteArray): ByteArray {
        val out = ByteArray(parts.sumOf { it.size }); var o = 0
        for (p in parts) { p.copyInto(out, o); o += p.size }
        return out
    }

    private fun fixed32(v: BigInteger): ByteArray {
        val raw = v.toByteArray().let { if (it.size > 32) it.copyOfRange(it.size - 32, it.size) else it }
        return ByteArray(32 - raw.size) + raw
    }

    private fun uint(v: BigInteger): ByteArray {
        require(v.signum() >= 0 && v.bitLength() <= 256) { "uint256 out of range" }
        return fixed32(v)
    }

    private fun int256(v: BigInteger): ByteArray {
        require(v.bitLength() < 256) { "int256 out of range" }
        return if (v.signum() >= 0) fixed32(v) else fixed32(BigInteger.ONE.shiftLeft(256).add(v))
    }

    private fun hex32(h: String): ByteArray = fixed32(BigInteger(h.removePrefix("0x"), 16))

    private fun address(a: String): ByteArray = fixed32(BigInteger(a.removePrefix("0x"), 16))
}
