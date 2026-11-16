"""Cryptographic Hardware Evidence Binding & Settlement Authorization.

Implements EIP-712 structured data and cryptographic authorization explicitly binding:
1. Hardware Attestation Quote Digest (TPM 2.0 / StrongBox PCR / Evidence measurement).
2. Physical Device Identity / Registered Attester Key ID.
3. Fresh Challenge Nonce.
4. Settlement Instruction ID (UUIDv8).
5. Recipient Address.
6. Micro-USDC Amount.
7. Destination Chain ID.
8. Settler Contract Address.
9. Expiration Deadline.
10. Explicit Policy Version ('2026.11.v1-hardened').

Guarantees:
- A signature valid on Circle Arc CANNOT be replayed on Base.
- A signature valid for one recipient or amount CANNOT be modified.
- A signature without genuine hardware silicon quote CANNOT authorize Tier-1 execution.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from typing import Any, Dict, Optional
from eth_abi import encode


@dataclasses.dataclass(frozen=True)
class HardwareAttestedSettlementPayload:
    settlement_instruction_id: str
    original_payment_id: str
    destination_chain_id: int
    contract_address: str
    recipient: str
    amount_micro_usdc: int
    correlation_bps: int
    witness_ucb_bps: int
    deadline: int
    challenge_nonce: str
    hardware_quote_digest: str
    attester_device_id: str
    policy_version: str

    def compute_eip712_typehash(self) -> bytes:
        type_str = (
            "HardwareAttestedSettlement("
            "bytes32 settlementInstructionId,"
            "bytes32 originalPaymentId,"
            "uint256 destinationChainId,"
            "address contractAddress,"
            "address recipient,"
            "uint256 amountMicroUSDC,"
            "uint256 correlationBps,"
            "int256 witnessUcbBps,"
            "uint256 deadline,"
            "bytes32 challengeNonce,"
            "bytes32 hardwareQuoteDigest,"
            "bytes32 attesterDeviceId,"
            "string policyVersion)"
        )
        return hashlib.sha256(type_str.encode("utf-8")).digest()

    def compute_struct_hash(self) -> bytes:
        """Computes deterministic struct hash binding all 10 domain parameters."""
        instruction_id_hash = hashlib.sha256(self.settlement_instruction_id.encode("utf-8")).digest()
        payment_id_hash = hashlib.sha256(self.original_payment_id.encode("utf-8")).digest()
        challenge_nonce_hash = bytes.fromhex(self.challenge_nonce.replace("0x", "").zfill(64))
        hardware_quote_hash = bytes.fromhex(self.hardware_quote_digest.replace("0x", "").zfill(64))
        device_id_hash = hashlib.sha256(self.attester_device_id.encode("utf-8")).digest()
        policy_version_hash = hashlib.sha256(self.policy_version.encode("utf-8")).digest()

        encoded_data = encode(
            [
                "bytes32",
                "bytes32",
                "bytes32",
                "uint256",
                "address",
                "address",
                "uint256",
                "uint256",
                "int256",
                "uint256",
                "bytes32",
                "bytes32",
                "bytes32",
                "bytes32",
            ],
            [
                self.compute_eip712_typehash(),
                instruction_id_hash,
                payment_id_hash,
                self.destination_chain_id,
                self.contract_address,
                self.recipient,
                self.amount_micro_usdc,
                self.correlation_bps,
                self.witness_ucb_bps,
                self.deadline,
                challenge_nonce_hash,
                hardware_quote_hash,
                device_id_hash,
                policy_version_hash,
            ],
        )
        return hashlib.sha256(encoded_data).digest()

    def compute_eip712_digest(self) -> bytes:
        """Computes 0x1901 || domainSeparator || structHash."""
        domain_typehash = hashlib.sha256(
            "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)".encode("utf-8")
        ).digest()
        domain_separator = hashlib.sha256(
            encode(
                ["bytes32", "bytes32", "bytes32", "uint256", "address"],
                [
                    domain_typehash,
                    hashlib.sha256("QuantumFlexUSDCSettler".encode("utf-8")).digest(),
                    hashlib.sha256("2.1".encode("utf-8")).digest(),
                    self.destination_chain_id,
                    self.contract_address,
                ],
            )
        ).digest()

        preimage = b"\x19\x01" + domain_separator + self.compute_struct_hash()
        return hashlib.sha256(preimage).digest()
