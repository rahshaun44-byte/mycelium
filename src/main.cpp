#include "quantum-flex/local_node.hpp"
#include "quantum-flex/ipc_server.hpp"
#include "quantum-flex/bae_node.hpp"

#include <atomic>
#include <csignal>
#include <cstdlib>
#include <exception>
#include <fstream>
#include <stdexcept>
#include <iostream>
#include <string>

namespace {
    auto environment_value(const char* name, const std::string& fallback) -> std::string {
        const char* value = std::getenv(name);
        return value != nullptr && *value != '\0' ? std::string(value) : fallback;
    }
}

namespace {
    // Atomic flag ensures thread-safe, async-signal-safe state evaluation
    // NOLINTNEXTLINE(cppcoreguidelines-avoid-non-const-global-variables)
    std::atomic<bool> g_shutdown_requested{false};
    
    void handle_signal(int /*signum*/) {
        // ONLY set the flag. DO NOT execute complex logic or I/O here.
        g_shutdown_requested = true; 
    }
} // namespace

auto main(int argc, char* argv[]) -> int {
    // 1. Parse CLI arguments before touching SQLite, PKI load, or bind()
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--help" || arg == "-h") {
            std::cout << "Usage: quantum_flex_engine [OPTIONS]\n\n"
                      << "Options:\n"
                      << "  -h, --help    Print this help menu and exit.\n\n"
                      << "Environment Variables:\n"
                      << "  QF_DATA_DIR           Required. Path to state, PKI, and database directory.\n"
                      << "  QF_BIND_ADDRESS       IP address to bind mTLS IPC server (default: 127.0.0.1).\n"
                      << "  QF_BIND_PORT          TCP port for mTLS IPC server (default: 9443).\n"
                      << "  QF_POSTGRES_CONNINFO  Optional PostgreSQL connection string.\n"
                      << "  QF_SERVER_CERT        Path to server certificate (default: $QF_DATA_DIR/mtls/qf_server.crt).\n"
                      << "  QF_SERVER_KEY         Path to server private key (default: $QF_DATA_DIR/mtls/qf_server.key).\n"
                      << "  QF_ROOT_CA            Path to root CA certificate (default: $QF_DATA_DIR/mtls/qf_root_ca.pem).\n";
            return 0;
        } else {
            std::cerr << "quantum_flex_engine: unrecognized option '" << arg << "'\n"
                      << "Try 'quantum_flex_engine --help' for more information.\n";
            return 2;
        }
    }

    // Flush every write immediately. Under systemd, stdout isn't a TTY, so
    // glibc fully-buffers it by default — without this, log lines (including
    // the shutdown sequence) wouldn't appear until the buffer filled or the
    // process exited, making `journalctl`/log-tailing misleading.
    std::cout << std::unitbuf;

    // 2. Resolve QF_DATA_DIR or fail closed
    const char* env_data_dir = std::getenv("QF_DATA_DIR");
    if (env_data_dir == nullptr || *env_data_dir == '\0') {
        std::cerr << "[FATAL] QF_DATA_DIR environment variable is not set. Fail-closed.\n";
        return 1;
    }
    const std::string data_dir = env_data_dir;

    // Catch both terminal exits (SIGINT) and systemd shutdown calls (SIGTERM).
    // std::signal() on glibc installs handlers with SA_RESTART, which would
    // silently restart the blocking accept4() call in the ingestion loop below
    // instead of returning EINTR — the shutdown flag would then never get
    // checked and the process would hang until SIGKILL. Use sigaction()
    // directly with SA_RESTART cleared so accept4() is interrupted.
    struct sigaction shutdown_action{};
    shutdown_action.sa_handler = handle_signal;
    sigemptyset(&shutdown_action.sa_mask);
    shutdown_action.sa_flags = 0;
    sigaction(SIGINT, &shutdown_action, nullptr);
    sigaction(SIGTERM, &shutdown_action, nullptr);

    quantumflex::node::LocalNode daemon;
    const std::string postgres_conninfo = environment_value("QF_POSTGRES_CONNINFO", "");

    std::cout << "[*] Booting Quantum Flex Engine...\n";

    try {
        daemon.load_state(data_dir + "/ledger.dat");

        // Harvester (telemetry) verification key: file-only, read once at boot. It used to be
        // settable over IPC (SET_HARVESTER_KEY), which let any holder of an operator cert swap
        // the key the engine verifies evidence with. A configured but unusable file halts boot.
        const std::string harvester_file = environment_value("QF_HARVESTER_PUBKEY_FILE", "");
        if (!harvester_file.empty()) {
            std::ifstream in(harvester_file);
            std::string hex;
            in >> hex;
            if (hex.size() != 64 || hex.find_first_not_of("0123456789abcdefABCDEF") != std::string::npos) {
                throw std::runtime_error("QF_HARVESTER_PUBKEY_FILE must hold one 64-hex-char Ed25519 public key: " + harvester_file);
            }
            daemon.set_harvester_key(hex);
            std::cout << "[*] Harvester key loaded from file (" << hex.substr(0, 16) << "...).\n";
        } else {
            std::cout << "[*] No harvester key configured; TELEMETRY evidence will be refused.\n";
        }

        if (!postgres_conninfo.empty()) {
            try {
                std::cout << "[*] Executing BaeNode test sequence...\n";
                quantumflex::crypto::HybridSigner signer(
                    environment_value("QF_ED_PRIVATE_KEY", data_dir + "/ed_priv.pem"),
                    environment_value("QF_PQC_PRIVATE_KEY", data_dir + "/pqc_priv.pem"));
                quantumflex::node::BaeNode bae(postgres_conninfo, signer);
                bae.neurogenesis_purge("test_partition");
            } catch (const std::exception& e) {
                std::cerr << "[!] BaeNode test failed (Postgres unavailable): " << e.what() << "\n";
            }
        } else {
            std::cout << "[*] PostgreSQL integration disabled; QF_POSTGRES_CONNINFO is unset.\n";
        }
        
    } catch (const std::exception& e) {
        std::cerr << "[!] System Halt: " << e.what() << '\n';
        return 1;
    }

    const std::string bind_address = environment_value("QF_BIND_ADDRESS", "127.0.0.1");
    const int bind_port = std::stoi(environment_value("QF_BIND_PORT", "9443"));

    quantumflex::ipc::IpcServer server(
        bind_port,
        environment_value("QF_SERVER_CERT", data_dir + "/mtls/qf_server.crt"),
        environment_value("QF_SERVER_KEY", data_dir + "/mtls/qf_server.key"),
        environment_value("QF_ROOT_CA", data_dir + "/mtls/qf_root_ca.pem"),
        daemon,
        bind_address
    );

    std::cout << "[*] Quantum Flex Engine Online. Awaiting Telemetry...\n";
    std::cout << "[*] mTLS TCP Socket listening on " << bind_address << ":" << bind_port << "\n";
    
    // Boot Postgres Event Listener
    if (!postgres_conninfo.empty()) {
        daemon.get_state_manager().start_postgres_listener(postgres_conninfo);
    }
    
    server.start();

    // The ingestion loop. If a signal is caught, accept() fails with EINTR, 
    // the loop evaluates g_shutdown_requested, and cleanly breaks.
    while (!g_shutdown_requested.load()) {
        static_cast<void>(server.process_single_connection());
    }

    std::cout << "\n[*] Engine Halt Requested. Initiating Cryptographic Serialization...\n";
    
    server.stop();
    
    try {
        // Write to our secure data directory before collapsing the process
        daemon.serialize_state(data_dir + "/ledger.dat");
        std::cout << "[+] Ledger successfully committed to disk. Superposition collapsed.\n";
    } catch (const std::exception& e) {
        std::cerr << "[!] Serialization Failed: " << e.what() << '\n';
        return 1;
    }

    return 0;
}
