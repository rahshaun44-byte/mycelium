// Standalone tests for the durable evidence journal (no CTest in this repo; run the binary).
//   cmake --build build_ipcfix --target test_evidence_journal && build_ipcfix/test_evidence_journal
#include "quantum-flex/evidence_journal.hpp"

#include <sys/stat.h>
#include <unistd.h>

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;
using quantumflex::EvidenceJournal;
using quantumflex::JournalCorruption;

namespace {
    int failures = 0;
    int passes = 0;

    void check(bool ok, const std::string& name) {
        std::cout << (ok ? "PASS  " : "FAIL  ") << name << '\n';
        ok ? ++passes : ++failures;
    }

    template <typename Ex>
    void expect_throw(const std::function<void()>& fn, const std::string& name) {
        try {
            fn();
            check(false, name + " (no exception)");
        } catch (const Ex&) {
            check(true, name);
        } catch (const std::exception& e) {
            check(false, name + " (wrong exception: " + e.what() + ")");
        }
    }

    const std::string H1(64, 'a');
    const std::string H2(64, 'b');
    const std::string H3(64, 'c');

    auto fresh_dir() -> fs::path {
        std::string tmpl = (fs::temp_directory_path() / "qfj-test-XXXXXX").string();
        const char* d = ::mkdtemp(tmpl.data());
        if (d == nullptr) {
            std::abort();
        }
        return fs::path(d);
    }

    auto read_all(const fs::path& p) -> std::string {
        std::ifstream in(p, std::ios::binary);
        std::ostringstream ss;
        ss << in.rdbuf();
        return ss.str();
    }

    void write_all(const fs::path& p, const std::string& s) {
        std::ofstream out(p, std::ios::binary | std::ios::trunc);
        out << s;
    }

    auto lines_of(const std::string& s) -> std::vector<std::string> {
        std::vector<std::string> v;
        std::istringstream iss(s);
        std::string l;
        while (std::getline(iss, l)) {
            v.push_back(l);
        }
        return v;
    }

    auto three_entries(const fs::path& p) -> void {
        EvidenceJournal j(p.string());
        static_cast<void>(j.replay());
        j.append("ev-1", H1, H2);
        j.append("ev-2", H2, H3);
        j.append("ev-3", H3, H1);
    }
} // namespace

int main() {
    {
        const auto d = fresh_dir();
        const auto p = d / "evidence.journal";
        EvidenceJournal j(p.string());
        check(j.replay().empty(), "missing journal replays as empty");
        const auto e1 = j.append("ev-1", H1, H2);
        check(e1.seq == 1 && e1.prev_hash == EvidenceJournal::ZERO_HASH, "first entry: seq 1, zero prev");
        const auto e2 = j.append("ev-2", H2, H3);
        check(e2.prev_hash == e1.entry_hash, "second entry links to first");
        struct stat st {};
        ::stat(p.c_str(), &st);
        check((st.st_mode & 0777) == 0600, "journal file is mode 0600");

        EvidenceJournal again(p.string());
        const auto r = again.replay();
        check(r.size() == 2 && r[1].evidence_id == "ev-2" && r[1].root_after == H3, "replay returns what was appended");
        const auto e3 = again.append("ev-3", H3, H1);
        check(e3.seq == 3 && e3.prev_hash == e2.entry_hash, "append after replay continues the chain");
        fs::remove_all(d);
    }
    {
        const auto d = fresh_dir();
        const auto p = d / "evidence.journal";
        three_entries(p);
        const auto good = read_all(p);
        write_all(p, good + "QFJ1|4|ev-4|" + H1.substr(0, 10));   // crash mid-write
        EvidenceJournal j(p.string());
        const auto r = j.replay();
        check(r.size() == 3, "torn final line is discarded");
        check(read_all(p) == good, "torn tail truncated on disk");
        const auto e4 = j.append("ev-4", H1, H2);
        check(e4.seq == 4, "append continues after torn-tail recovery");
        EvidenceJournal j2(p.string());
        check(j2.replay().size() == 4, "journal clean after recovery");
        fs::remove_all(d);
    }
    {
        const auto d = fresh_dir();
        const auto p = d / "evidence.journal";
        three_entries(p);
        const auto good = read_all(p);
        auto l = lines_of(good);

        auto with_lines = [&](const std::vector<std::string>& ls) {
            std::string s;
            for (const auto& x : ls) {
                s += x + "\n";
            }
            write_all(p, s);
        };
        auto replay = [&]() { EvidenceJournal j(p.string()); static_cast<void>(j.replay()); };

        auto t = l;
        t[1].replace(t[1].find(H2), 64, H3);                       // edit a commitment in the middle
        with_lines(t);
        expect_throw<JournalCorruption>(replay, "edited middle entry is detected");

        with_lines({l[0], l[2]});                                  // delete an entry
        expect_throw<JournalCorruption>(replay, "deleted entry is detected");

        with_lines({l[1], l[0], l[2]});                            // reorder
        expect_throw<JournalCorruption>(replay, "reordered entries are detected");

        with_lines({l[0], "garbage", l[1], l[2]});
        expect_throw<JournalCorruption>(replay, "injected malformed line is detected");

        // Recompute entry_hash for a forged middle entry: the link to the next entry still breaks.
        {
            auto f = l;
            const std::string forged_commit(64, 'f');
            const auto prev = lines_of(good)[0].substr(lines_of(good)[0].rfind('|') + 1);
            const auto h = EvidenceJournal::entry_hash_for(2, "ev-2", forged_commit, H3, prev);
            f[1] = "QFJ1|2|ev-2|" + forged_commit + "|" + H3 + "|" + prev + "|" + h;
            with_lines(f);
            expect_throw<JournalCorruption>(replay, "re-hashed forged entry still breaks the next link");
        }
        fs::remove_all(d);
    }
    {
        const auto d = fresh_dir();
        const auto p = d / "evidence.journal";
        EvidenceJournal j(p.string());
        expect_throw<std::logic_error>([&] { j.append("ev", H1, H2); }, "append before replay is refused");
        static_cast<void>(j.replay());
        expect_throw<std::invalid_argument>([&] { j.append("a|b", H1, H2); }, "id containing '|' is refused");
        expect_throw<std::invalid_argument>([&] { j.append("a\nb", H1, H2); }, "id containing newline is refused");
        expect_throw<std::invalid_argument>([&] { j.append("", H1, H2); }, "empty id is refused");
        expect_throw<std::invalid_argument>([&] { j.append("ev", "xyz", H2); }, "non-hex commitment is refused");
        check(j.size() == 0, "refused appends wrote nothing");
        fs::remove_all(d);
    }

    std::cout << "---\npassed " << passes << ", failed " << failures << '\n';
    return failures == 0 ? 0 : 1;
}
