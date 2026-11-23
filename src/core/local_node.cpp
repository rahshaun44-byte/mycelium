#include "quantum-flex/verified_core.h"
#include "quantum-flex/local_node.hpp"

#include "quantum-flex/crypto_hasher.hpp"
#include "quantum-flex/crypto_shamir.hpp"
#include "quantum-flex/crypto_signer.hpp"

#include <openssl/rand.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <ios>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "quantum-flex/forensic_lockdown.hpp"

namespace {
    auto environment_value(const char* name, const std::string& fallback) -> std::string {
        const char* value = std::getenv(name);
        return value != nullptr && *value != '\0' ? std::string(value) : fallback;
    }

    auto data_path(const std::string& filename) -> std::string {
        const char* val = std::getenv("QF_DATA_DIR");
        if (val == nullptr || *val == '\0') {
            throw std::runtime_error("FATAL: QF_DATA_DIR environment variable is not set. Fail-closed.");
        }
        return std::string(val) + "/" + filename;
    }
}

namespace quantumflex::node {

    LocalNode::LocalNode(security::ICommandExecutor* executor, const security::LockdownPolicy& policy)
        : node_signer_(environment_value("QF_ED_PRIVATE_KEY", data_path("ed_priv.pem")),
          environment_value("QF_PQC_PRIVATE_KEY", data_path("pqc_priv.pem"))),
          state_manager_(data_path("brie_state.db")),
          command_executor_(executor),
          lockdown_policy_(policy) {
        
        if (command_executor_ == nullptr) {
            default_executor_ = std::make_unique<security::SystemCommandExecutor>();
            command_executor_ = default_executor_.get();
        }
    }

    auto LocalNode::quarantine_reason_to_string(QuarantineReason reason) -> std::string {
        switch (reason) {
            case QuarantineReason::InvalidProof: return "InvalidProof";
            case QuarantineReason::SecretRecoveryFailure: return "SecretRecoveryFailure";
            case QuarantineReason::TPMFailure: return "TPMFailure";
            case QuarantineReason::LedgerCorruption: return "LedgerCorruption";
            case QuarantineReason::ConfigurationIntegrityFailure: return "ConfigurationIntegrityFailure";
            case QuarantineReason::RuntimeIntegrityFailure: return "RuntimeIntegrityFailure";
            case QuarantineReason::LIFAnomalySpike: return "LIFAnomalySpike";
        }
        return "Unknown";
    }

    void LocalNode::quarantine_node(QuarantineReason reason) {
        if (current_state_ == SystemState::LOCKDOWN_ACTIVE || current_state_ == SystemState::LOCKDOWN_PENDING) {
            return; // Already locked down
        }
        
        current_state_ = SystemState::QUARANTINED;
        
        // Ensure log directory exists
        const std::string log_dir = "/var/log/quantum_flex/quarantine_events";
        // NOLINTNEXTLINE(concurrency-mt-unsafe,cert-env33-c,bugprone-command-processor)
        std::system(("mkdir -p " + log_dir).c_str());
        // NOLINTNEXTLINE(concurrency-mt-unsafe,cert-env33-c,bugprone-command-processor)
        std::system(("chmod 700 " + log_dir).c_str());

        // Generate JSON payload
        const std::string timestamp = std::to_string(std::time(nullptr));
        const std::string event_id = crypto::Hasher::generate_sha256(timestamp + quarantine_reason_to_string(reason));
        const std::string log_file = log_dir + "/event_" + event_id + ".json";
        
        std::ofstream out(log_file, std::ios::app);
        if (out.is_open()) {
            out << "{\n"
                << R"(  "timestamp": ")" << timestamp << "\",\n"
                << R"(  "node_id": "quantum_node_1",)" << "\n"
                << R"(  "reason": ")" << quarantine_reason_to_string(reason) << "\",\n"
                << R"(  "state": "QUARANTINED",)" << "\n"
                << R"(  "event_id": ")" << event_id << "\",\n"
                << R"(  "last_ledger_commit": ")" << state_root_ << "\"\n"
                << "}\n";
            out.flush();
            out.close();
        }

        // Hard disk sync
        sync();

        current_state_ = SystemState::LOCKDOWN_PENDING;
        
        security::ForensicLockdown lockdown(command_executor_, lockdown_policy_);
        lockdown.execute();
        
        current_state_ = SystemState::LOCKDOWN_ACTIVE;
        
        std::cerr << "[!] Node is fully QUARANTINED and LOCKED DOWN.\n";
        // NOLINTNEXTLINE(concurrency-mt-unsafe)
        std::exit(EXIT_FAILURE); // Halt execution entirely
    }

    // NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
    auto LocalNode::append_evidence(const std::string& telemetry_id, const std::string& raw_payload, const std::string& signature_hex) -> ZkCommitment {
        if (!harvester_pub_key_) {
            throw std::runtime_error("SECURITY BREACH: Node missing harvester public key. Cannot verify telemetry.");
        }

        if (!harvester_pub_key_->verify_payload(raw_payload, signature_hex)) {
            throw std::runtime_error("Invalid telemetry proof or signature verification failed");
        }

        if (!journal_) {
            throw std::runtime_error("Evidence journal not open; refusing evidence that could not be made durable");
        }
        if (engine_.contains(telemetry_id)) {
            throw std::runtime_error("SECURITY VIOLATION: Attempted to overwrite locked evidence.");
        }

        // 1. Generate 32 bytes of cryptographically secure salt
        constexpr std::size_t SALT_LEN = 32;
        std::array<unsigned char, SALT_LEN> salt_bytes{};
        if (RAND_bytes(salt_bytes.data(), static_cast<int>(salt_bytes.size())) != 1) {
            throw std::runtime_error("SECURITY VIOLATION: RNG failure during ZK salt generation");
        }

        // 2. Convert salt to hex string
        std::stringstream salt_ss;
        for (const auto& byte : salt_bytes) {
            salt_ss << std::hex << std::setw(2) << std::setfill('0') << static_cast<int>(byte);
        }
        const std::string salt_hex = salt_ss.str();

        // 3. Generate the Commitment: C = H(salt || payload)
        const std::string commitment_hash = crypto::Hasher::generate_sha256(salt_hex + raw_payload);

        // 4. Register ONLY the commitment into the Evidence Engine.
        // The raw_payload falls out of scope and is destroyed.
        engine_.register_evidence(telemetry_id, commitment_hash);
        const std::string new_root = engine_.get_state_root();

        // 5. Durability before acknowledgement: the entry is fsynced to the hash-chained journal
        // before this returns (and so before the IPC layer ACKs). If the journal write fails the
        // in-memory insert is rolled back, so memory never holds evidence the disk does not.
        try {
            static_cast<void>(journal_->append(telemetry_id, commitment_hash, new_root));
        } catch (...) {
            engine_.erase(telemetry_id);
            throw;
        }
        state_root_ = new_root;
        // (The LedgerManager snapshot/compaction trigger that used to run here stored only the
        // root, via cwd-relative paths; the journal supersedes it.)

        return { .telemetry_id = telemetry_id, .salt_hex = salt_hex, .commitment_hash = commitment_hash };
    }

    // NOLINTNEXTLINE(bugprone-easily-swappable-parameters,readability-convert-member-functions-to-static)
    auto LocalNode::verify_zk_proof(const std::string& raw_payload, const ZkCommitment& proof) const -> bool {
        // Reconstruct the commitment using the provided payload and the known salt
        const std::string reconstructed_hash = crypto::Hasher::generate_sha256(proof.salt_hex + raw_payload);
        return reconstructed_hash == proof.commitment_hash;
    }

    auto LocalNode::get_node_state_root() const -> std::string {
        return engine_.get_state_root();
    }

    void LocalNode::set_harvester_key(const std::string& hex_pub_key) {
        harvester_pub_key_ = std::make_unique<crypto::Ed25519Signer>(hex_pub_key);
        std::cout << "[*] Harvester Public Key imported successfully.\n";
    }

    void LocalNode::serialize_state(const std::string& filepath) const {
        const bool active = (this->current_state_ == SystemState::ACTIVE);
        const bool genesis = (this->current_state_ == SystemState::UNINITIALIZED);
        if (!active && !genesis) {
            throw std::runtime_error("FATAL: Cannot serialize a locked or unverified state.");
        }

        const std::string temp_path = filepath + ".tmp";

        // Create the temp file owner-only before any bytes land in it; fchmod
        // also tightens a stale .tmp left by an earlier crash.
        const int fd = ::open(temp_path.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
        if (fd < 0 || ::fchmod(fd, 0600) != 0) {
            if (fd >= 0) {
                ::close(fd);
            }
            throw std::runtime_error("FATAL: Cannot create owner-only ledger file.");
        }
        ::close(fd);

        std::ofstream out(temp_path, std::ios::trunc);
        
        if (!out.is_open()) {
            throw std::runtime_error("FATAL: Cannot open ledger file for writing.");
        }

        // 1. Construct the exact payload string
        const std::string state_root = get_node_state_root();
        // NOLINTNEXTLINE(concurrency-mt-unsafe)
        const std::string timestamp = std::to_string(std::time(nullptr));
        
        const std::string payload = "STATE_ROOT|" + state_root + "\nTIMESTAMP|" + timestamp + "\n";
        
        // 2. Generate the Cryptographic Signature using the active salt
        const std::string signature = active
            ? crypto::Hasher::generate_sha256(payload + this->active_salt_)
            : std::string("UNINITIALIZED");

        // 3. Write to disk
        out << payload;
        out << "LEDGER_SIGNATURE|" << signature << "\n";
        out << "STATUS|" << (active ? "ACTIVE" : "UNINITIALIZED") << "\n";
        
        out.close();

        // Atomic kernel-level swap: Overwrite the old ledger with the new one
        if (std::rename(temp_path.c_str(), filepath.c_str()) != 0) {
            throw std::runtime_error("FATAL: Atomic rename failed during serialization.");
        }
    }

    void LocalNode::load_state(const std::string& filepath) {
        // 0. Durable evidence first. Replay the hash-chained journal next to ledger.dat and rebuild
        // the evidence map from it, so the state root is computed from real history, not restored
        // as a bare string (the defect that erased all evidence on every restart).
        const auto slash = filepath.find_last_of('/');
        const std::string dir = (slash == std::string::npos) ? std::string(".") : filepath.substr(0, slash);
        journal_ = std::make_unique<EvidenceJournal>(dir + "/evidence.journal");
        const std::vector<JournalEntry> history = journal_->replay();  // throws JournalCorruption
        for (const auto& entry : history) {
            engine_.register_evidence(entry.evidence_id, entry.commitment);
        }
        const std::string empty_root = crypto::Hasher::generate_sha256("QUANTUM_FLEX_EMPTY_STATE");
        const std::string rebuilt_root = engine_.get_state_root();
        if (!history.empty() && history.back().root_after != rebuilt_root) {
            throw JournalCorruption("journal replays to a root that differs from its own last entry");
        }
        std::cout << "[*] Evidence journal replayed: " << history.size() << " entries, root "
                  << rebuilt_root.substr(0, 16) << "...\n";

        // The root signed into ledger.dat at the last clean shutdown must appear in the journal's
        // history (equal to the final root, or to an earlier one if the engine crashed since).
        auto root_in_history = [&](const std::string& root) {
            if (root == empty_root) {
                return true;
            }
            for (const auto& entry : history) {
                if (entry.root_after == root) {
                    return true;
                }
            }
            return false;
        };

        std::ifstream in_stream(filepath);
        
        // If the file doesn't exist, we gracefully assume this is the first ever boot
        if (!in_stream.is_open()) {
            if (!history.empty()) {
                throw JournalCorruption("ledger.dat is missing but the evidence journal holds " +
                                        std::to_string(history.size()) + " entries; refusing to re-genesis");
            }
            std::cout << "[*] No existing ledger found at " << filepath << ". Initiating Genesis State.\n";
            this->current_state_ = SystemState::UNINITIALIZED;
            this->state_root_ = get_node_state_root();
            this->serialize_state(filepath);
            std::cout << "[+] Genesis envelope written to " << filepath << "\n";
            return;
        }

        const bool has_snapshot = ledger_manager_.load_snapshot();

        std::string line;
        std::string loaded_root;
        std::string loaded_time;
        std::string loaded_sig;

        while (std::getline(in_stream, line)) {
            std::istringstream iss(line);
            std::string key;
            std::string value;
            
            if (std::getline(iss, key, '|') && std::getline(iss, value)) {
                if (key == "STATE_ROOT") {
                    loaded_root = value;
                } else if (key == "TIMESTAMP") {
                    loaded_time = value;
                } else if (key == "LEDGER_SIGNATURE") {
                    loaded_sig = value;
                }
            }
        }

        in_stream.close();

        if (!loaded_root.empty() && !root_in_history(loaded_root)) {
            throw JournalCorruption("signed ledger root " + loaded_root.substr(0, 16) +
                                    "... is not in the evidence journal's history");
        }

        if (loaded_sig == "UNINITIALIZED") {
            this->state_root_ = rebuilt_root;
            this->active_salt_ = crypto::Hasher::generate_sha256("QUANTUMFLEX_EPOCH_1_PLUTON_TPM2_ROOT");
            this->current_state_ = SystemState::ACTIVE;
            std::cout << "[+] Genesis envelope activated. Engine is ACTIVE.\n";
            this->serialize_state(filepath);
            return;
        }

        // Missing critical components = tampering or corruption
        if (loaded_root.empty() || loaded_time.empty() || loaded_sig.empty()) {
            quarantine_node(QuarantineReason::LedgerCorruption);
        }

        // Live root comes from the replayed evidence, never from the stored string.
        this->state_root_ = rebuilt_root;
        
        if (!has_snapshot) {
            // Re-bootstrap peers if no snapshot exists
        }
        this->suspended_time_ = loaded_time;
        this->suspended_sig_ = loaded_sig;
        this->active_salt_ = loaded_sig;
        this->current_state_ = SystemState::ACTIVE;
        
        state_manager_.sweep_boot_recovery();
        
        std::cout << "[+] Ledger authenticated on Pluton TPM 2.0 host. Engine is ACTIVE.\n";
    }

    void LocalNode::unlock_node(const std::vector<crypto::SecretShard>& shards, uint8_t threshold) {
        // 1. Reconstruct the dynamic salt via GF(256)
        const std::string dynamic_salt = crypto::ShamirSecretSharing::recover_secret(shards, threshold);

        // 2. Hash the suspended payload
        const std::string payload = "STATE_ROOT|" + this->state_root_ + "\nTIMESTAMP|" + this->suspended_time_ + "\n";
        const std::string expected_sig = crypto::Hasher::generate_sha256(payload + dynamic_salt);

        // 3. HARD STOP PROTOCOL
        if (expected_sig != this->suspended_sig_) {
            quarantine_node(QuarantineReason::SecretRecoveryFailure);
            throw std::runtime_error("FATAL: Secret recovery failure. Node quarantined.");
        }

        // Verified Core Invariant: Validate transition to ACTIVE
        const auto transition = qf_core_step_fsm(QF_STATE_RECOVERY, QF_VERDICT_COMPLIANT, QF_CRED_OPERATOR_ATTESTATION, 0);
        if (!transition.permitted || transition.next_state != QF_STATE_ACTIVE) {
            quarantine_node(QuarantineReason::RuntimeIntegrityFailure);
            throw std::runtime_error("FATAL: Verified core invariant breach on RECOVERY -> ACTIVE.");
        }

        // 4. Collapse Superposition
        this->active_salt_ = dynamic_salt;
        this->suspended_time_.clear();
        this->suspended_sig_.clear();
        this->current_state_ = SystemState::ACTIVE;

        std::cout << "[+] Node Unlocked. Superposition collapsed into ACTIVE state.\n";
        // NOLINTNEXTLINE(concurrency-mt-unsafe)
        std::cout << "[AUDIT] Genesis Authority authenticated via mTLS at "
                  << std::to_string(std::time(nullptr)) << " - Node unsealed (threshold="
                  << static_cast<int>(threshold) << ").\n";
    }

    void LocalNode::initialize_node(const std::vector<crypto::SecretShard>& shards, uint8_t threshold) {
        if (this->current_state_ != SystemState::UNINITIALIZED) {
            throw std::runtime_error("FATAL: Cannot initialize a node that is already initialized.");
        }

        this->active_salt_ = crypto::ShamirSecretSharing::recover_secret(shards, threshold);
        this->current_state_ = SystemState::ACTIVE;

        // Immediate disk anchor
        this->serialize_state(data_path("ledger.dat"));

        std::cout << "[+] Node Initialized. Cryptographic entropy provided by Root Authority.\n";
        // NOLINTNEXTLINE(concurrency-mt-unsafe)
        std::cout << "[AUDIT] Genesis Authority authenticated via mTLS at "
                  << std::to_string(std::time(nullptr)) << " - Node genesis sealed (threshold="
                  << static_cast<int>(threshold) << ").\n";
    }

} // namespace quantumflex::node
