#ifndef QUANTUM_FLEX_EVIDENCE_JOURNAL_HPP
#define QUANTUM_FLEX_EVIDENCE_JOURNAL_HPP

#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace quantumflex {

    // Raised when the journal on disk is not a clean, unbroken hash chain. The engine must
    // refuse to start rather than run with history it cannot vouch for.
    class JournalCorruption : public std::runtime_error {
    public:
        using std::runtime_error::runtime_error;
    };

    struct JournalEntry {
        std::uint64_t seq{0};
        std::string evidence_id;
        std::string commitment;   // the commitment hash append_evidence registered
        std::string root_after;   // engine state root immediately after this entry
        std::string prev_hash;
        std::string entry_hash;
    };

    // Append-only, fsynced, hash-chained record of every accepted piece of evidence.
    //
    // Line format (one entry per line, '\n' terminated):
    //   QFJ1|<seq>|<evidence_id>|<commitment>|<root_after>|<prev_hash>|<entry_hash>
    //   entry_hash = sha256("QFJ1|<seq>|<evidence_id>|<commitment>|<root_after>|<prev_hash>")
    //   seq starts at 1; the first prev_hash is 64 zeros.
    //
    // append() returns only after the line is on stable storage (fsync), so evidence is never
    // acknowledged before it is durable. replay() rebuilds the history at boot; a torn final line
    // (crash mid-write, never acknowledged) is truncated away, while any other defect -- bad hash,
    // broken link, sequence gap, malformed field -- throws JournalCorruption.
    class EvidenceJournal {
    public:
        static constexpr const char* ZERO_HASH =
            "0000000000000000000000000000000000000000000000000000000000000000";

        explicit EvidenceJournal(std::string path);
        ~EvidenceJournal();
        EvidenceJournal(const EvidenceJournal&) = delete;
        EvidenceJournal& operator=(const EvidenceJournal&) = delete;

        // Reads and verifies the whole journal. Must be called once before append().
        [[nodiscard]] auto replay() -> std::vector<JournalEntry>;

        // Durably appends one entry and returns it.
        auto append(const std::string& evidence_id, const std::string& commitment,
                    const std::string& root_after) -> JournalEntry;

        [[nodiscard]] auto path() const -> const std::string& { return path_; }
        [[nodiscard]] auto size() const -> std::uint64_t { return next_seq_ - 1; }

        [[nodiscard]] static auto entry_hash_for(std::uint64_t seq, const std::string& evidence_id,
                                                 const std::string& commitment, const std::string& root_after,
                                                 const std::string& prev_hash) -> std::string;

    private:
        void open_for_append();

        std::string path_;
        int fd_{-1};
        bool replayed_{false};
        bool poisoned_{false};  // a write/fsync failed: refuse appends until restart+replay
        std::uint64_t next_seq_{1};
        std::string last_hash_{ZERO_HASH};
    };

} // namespace quantumflex

#endif // QUANTUM_FLEX_EVIDENCE_JOURNAL_HPP
