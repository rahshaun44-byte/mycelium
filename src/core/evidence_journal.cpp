#include "quantum-flex/evidence_journal.hpp"

#include "quantum-flex/crypto_hasher.hpp"

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <utility>

namespace quantumflex {

    namespace {
        constexpr const char* MAGIC = "QFJ1";

        auto is_hex64(const std::string& s) -> bool {
            return s.size() == 64 && s.find_first_not_of("0123456789abcdef") == std::string::npos;
        }

        // Evidence ids come from the IPC line (text before the first '|'). Anything that could
        // break the line format, or hide in a terminal, is refused.
        auto is_safe_id(const std::string& s) -> bool {
            if (s.empty() || s.size() > 256) {
                return false;
            }
            for (const unsigned char c : s) {
                if (c < 0x21 || c > 0x7e || c == '|') {
                    return false;
                }
            }
            return true;
        }

        auto split(const std::string& line, char sep) -> std::vector<std::string> {
            std::vector<std::string> out;
            std::string cur;
            std::istringstream iss(line);
            while (std::getline(iss, cur, sep)) {
                out.push_back(cur);
            }
            if (!line.empty() && line.back() == sep) {
                out.emplace_back();
            }
            return out;
        }

        void fsync_parent_dir(const std::string& path) {
            const auto slash = path.find_last_of('/');
            const std::string dir = (slash == std::string::npos) ? "." : path.substr(0, slash);
            const int dfd = ::open(dir.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
            if (dfd >= 0) {
                static_cast<void>(::fsync(dfd));
                ::close(dfd);
            }
        }
    } // namespace

    EvidenceJournal::EvidenceJournal(std::string path) : path_(std::move(path)) {}

    EvidenceJournal::~EvidenceJournal() {
        if (fd_ >= 0) {
            ::close(fd_);
        }
    }

    auto EvidenceJournal::entry_hash_for(std::uint64_t seq, const std::string& evidence_id,
                                         const std::string& commitment, const std::string& root_after,
                                         const std::string& prev_hash) -> std::string {
        std::ostringstream body;
        body << MAGIC << '|' << seq << '|' << evidence_id << '|' << commitment << '|' << root_after << '|' << prev_hash;
        return crypto::Hasher::generate_sha256(body.str());
    }

    auto EvidenceJournal::replay() -> std::vector<JournalEntry> {
        std::vector<JournalEntry> entries;
        std::string data;
        {
            std::ifstream in(path_, std::ios::binary);
            if (in) {
                std::ostringstream ss;
                ss << in.rdbuf();
                data = ss.str();
            }
        }

        // A final fragment without '\n' is a write torn by a crash. append() fsyncs before the
        // evidence is acknowledged, so a torn line was never acknowledged: drop it.
        const auto last_nl = data.find_last_of('\n');
        const std::size_t complete_len = (last_nl == std::string::npos) ? 0 : last_nl + 1;
        if (complete_len < data.size()) {
            std::cerr << "[!] Evidence journal: discarding torn final line (" << (data.size() - complete_len)
                      << " bytes, never acknowledged).\n";
            if (::truncate(path_.c_str(), static_cast<off_t>(complete_len)) != 0) {
                throw JournalCorruption("cannot truncate torn journal tail: " + std::string(std::strerror(errno)));
            }
            data.resize(complete_len);
        }

        std::istringstream lines(data);
        std::string line;
        std::uint64_t expected_seq = 1;
        std::string prev = ZERO_HASH;
        while (std::getline(lines, line)) {
            const auto f = split(line, '|');
            if (f.size() != 7 || f[0] != MAGIC) {
                throw JournalCorruption("malformed journal line at seq " + std::to_string(expected_seq));
            }
            JournalEntry e;
            try {
                std::size_t used = 0;
                e.seq = std::stoull(f[1], &used);
                if (used != f[1].size()) {
                    throw std::invalid_argument("trailing");
                }
            } catch (const std::exception&) {
                throw JournalCorruption("bad sequence number at seq " + std::to_string(expected_seq));
            }
            e.evidence_id = f[2];
            e.commitment = f[3];
            e.root_after = f[4];
            e.prev_hash = f[5];
            e.entry_hash = f[6];
            if (e.seq != expected_seq) {
                throw JournalCorruption("sequence gap: expected " + std::to_string(expected_seq) +
                                        ", found " + std::to_string(e.seq));
            }
            if (!is_safe_id(e.evidence_id) || !is_hex64(e.commitment) || !is_hex64(e.root_after) ||
                !is_hex64(e.prev_hash) || !is_hex64(e.entry_hash)) {
                throw JournalCorruption("malformed field at seq " + std::to_string(e.seq));
            }
            if (e.prev_hash != prev) {
                throw JournalCorruption("broken chain link at seq " + std::to_string(e.seq));
            }
            if (entry_hash_for(e.seq, e.evidence_id, e.commitment, e.root_after, e.prev_hash) != e.entry_hash) {
                throw JournalCorruption("entry hash mismatch at seq " + std::to_string(e.seq));
            }
            prev = e.entry_hash;
            ++expected_seq;
            entries.push_back(std::move(e));
        }

        next_seq_ = expected_seq;
        last_hash_ = prev;
        replayed_ = true;
        return entries;
    }

    void EvidenceJournal::open_for_append() {
        const bool existed = (::access(path_.c_str(), F_OK) == 0);
        fd_ = ::open(path_.c_str(), O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
        if (fd_ < 0) {
            throw std::runtime_error("cannot open evidence journal " + path_ + ": " + std::strerror(errno));
        }
        static_cast<void>(::fchmod(fd_, 0600));
        if (!existed) {
            fsync_parent_dir(path_);  // make the new file's directory entry durable too
        }
    }

    auto EvidenceJournal::append(const std::string& evidence_id, const std::string& commitment,
                                 const std::string& root_after) -> JournalEntry {
        if (!replayed_) {
            throw std::logic_error("evidence journal: replay() must run before append()");
        }
        if (poisoned_) {
            throw std::runtime_error("evidence journal unavailable after a failed write; restart to recover");
        }
        if (!is_safe_id(evidence_id)) {
            throw std::invalid_argument("evidence id is not journal-safe (printable ASCII, no '|', <=256)");
        }
        if (!is_hex64(commitment) || !is_hex64(root_after)) {
            throw std::invalid_argument("commitment and root must be lowercase 64-hex");
        }
        if (fd_ < 0) {
            open_for_append();
        }

        JournalEntry e;
        e.seq = next_seq_;
        e.evidence_id = evidence_id;
        e.commitment = commitment;
        e.root_after = root_after;
        e.prev_hash = last_hash_;
        e.entry_hash = entry_hash_for(e.seq, evidence_id, commitment, root_after, e.prev_hash);

        std::ostringstream line;
        line << MAGIC << '|' << e.seq << '|' << evidence_id << '|' << commitment << '|' << root_after << '|'
             << e.prev_hash << '|' << e.entry_hash << '\n';
        const std::string bytes = line.str();

        std::size_t written = 0;
        while (written < bytes.size()) {
            const ssize_t n = ::write(fd_, bytes.data() + written, bytes.size() - written);
            if (n < 0) {
                if (errno == EINTR) {
                    continue;
                }
                poisoned_ = true;
                throw std::runtime_error("evidence journal write failed: " + std::string(std::strerror(errno)));
            }
            written += static_cast<std::size_t>(n);
        }
        if (::fsync(fd_) != 0) {
            poisoned_ = true;
            throw std::runtime_error("evidence journal fsync failed: " + std::string(std::strerror(errno)));
        }

        ++next_seq_;
        last_hash_ = e.entry_hash;
        return e;
    }

} // namespace quantumflex
