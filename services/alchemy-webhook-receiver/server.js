// QuantumFlex Hardened Alchemy Webhook Receiver
// Two isolated routes, one per webhook, because each Alchemy webhook has its own signing key:
//   POST /webhooks/address-activity  <- ADDRESS_ACTIVITY webhook (wallet in/out, ETH/USDC/ERC-20/721/1155)
//   POST /webhooks/graphql           <- GRAPHQL (Custom) webhook (QuantumFlexUSDCSettler + ERC events + block)
//
// Security & Reliability Invariants:
// 1. Fail-closed boot if signing keys are missing or left as placeholder values.
// 2. Raw-byte HMAC-SHA256 verification via express.raw + crypto.timingSafeEqual.
// 3. Bound strictly to 127.0.0.1 (public ingress only via isolated Tailscale Funnel port).
// 4. Persist-then-200 (500 on store failure so Alchemy retries); handlers run after via setImmediate.
// 6. Source-IP allowlist of Alchemy's published IPs (ALCHEMY_IP_MODE observe|enforce|off).
// 5. Durable SQLite WAL deduplication & raw payload archive (node:sqlite) for restart survival & replay.

import express from "express";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT ?? 3000);
const DB_PATH = process.env.ALCHEMY_DB_PATH ?? path.join(__dirname, "data", "alchemy_webhooks.db");

export const TOPIC_NAMES = Object.freeze({
  "0x86f4badbcad766ae02b1cc30981dd6f3a13d598c521288a1486802dd330b56c6": "SettlementExecuted",
  "0x85e097789c3ac56c0d1376d977138b099d5ccbdf055680a82bb03e6fb52bcbe8": "EscrowDeposited",
  "0x894ce7cc354d2a39de53f8dab6b0ad8c5ac65641e68aa2154fdb88bcc387e3dd": "EscrowRefunded",
  "0x457e4fe0c9f161a0c6f3bfb8d7809a4ac19f6291bd81b03b86b0d00f9af3717b": "EmergencyWithdrawn",
  "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef": "Transfer",
  "0xc3d58168c5ae7397731d063d5bbf3d657854427343f4c083240f7aacaa2d0f62": "TransferSingle",
  "0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb": "TransferBatch",
  "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925": "Approval",
});

export function validateBootKeys(keys) {
  for (const [name, key] of Object.entries(keys)) {
    if (!key || key === "whsec_replace_me" || key.trim() === "") {
      throw new Error(`[fatal] missing or placeholder signing key for ${name}; check .env`);
    }
  }
}

// HMAC-SHA256(key = signing key, message = RAW body bytes), hex digest,
// compared against the X-Alchemy-Signature header in constant time.
export function isValidSignature(rawBody, signatureHeader, signingKey) {
  if (typeof signatureHeader !== "string" || !signingKey) return false;
  const expected = crypto.createHmac("sha256", signingKey).update(rawBody).digest("hex");
  const a = Buffer.from(expected, "utf8");
  const b = Buffer.from(signatureHeader.trim().toLowerCase(), "utf8");
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

// Alchemy's published webhook source IPs (docs "Webhooks IP addresses", Notify quickstart).
export const ALCHEMY_WEBHOOK_IPS = Object.freeze(["54.236.136.17", "34.237.24.169"]);

// Source-IP policy, layered on top of the signature check (which stays mandatory):
//   off     - no IP check
//   observe - accept, but log every delivery's source and whether it is allowlisted (default)
//   enforce - refuse (403) any request whose source is not allowlisted, before any parsing
export function parseIpPolicy(env = process.env) {
  const mode = String(env.ALCHEMY_IP_MODE ?? "observe").trim().toLowerCase();
  if (!["off", "observe", "enforce"].includes(mode)) {
    throw new Error(`[fatal] ALCHEMY_IP_MODE must be off|observe|enforce, got "${mode}"`);
  }
  const raw = env.ALCHEMY_ALLOWED_IPS ?? ALCHEMY_WEBHOOK_IPS.join(",");
  const allowed = new Set(raw.split(",").map((s) => s.trim()).filter(Boolean));
  if (mode === "enforce" && allowed.size === 0) {
    throw new Error("[fatal] ALCHEMY_IP_MODE=enforce with an empty ALCHEMY_ALLOWED_IPS");
  }
  return { mode, allowed };
}

function clientIp(req) {
  return String(req.ip ?? "").replace(/^::ffff:/, "");
}

export function openWebhookStore(dbPath = DB_PATH) {
  if (dbPath !== ":memory:") {
    fs.mkdirSync(path.dirname(dbPath), { recursive: true, mode: 0o700 });
  }
  const db = new DatabaseSync(dbPath);
  if (dbPath !== ":memory:") {
    db.exec("PRAGMA journal_mode = WAL;");
    db.exec("PRAGMA synchronous = NORMAL;");
  }
  db.exec(`
    CREATE TABLE IF NOT EXISTS webhook_deliveries (
      event_id TEXT PRIMARY KEY,
      webhook_id TEXT,
      kind TEXT NOT NULL,
      network TEXT,
      sequence_number TEXT,
      block_number INTEGER,
      block_hash TEXT,
      reorg_removed INTEGER NOT NULL DEFAULT 0,
      log_count INTEGER NOT NULL DEFAULT 0,
      raw_payload TEXT NOT NULL,
      received_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_block
      ON webhook_deliveries(kind, network, block_number);
  `);

  const insertStmt = db.prepare(`
    INSERT INTO webhook_deliveries (
      event_id, webhook_id, kind, network, sequence_number,
      block_number, block_hash, reorg_removed, log_count, raw_payload, received_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(event_id) DO NOTHING
  `);

  const countStmt = db.prepare("SELECT COUNT(*) AS total FROM webhook_deliveries");

  return {
    db,
    recordIfFirstTime(kind, payload, rawBodyString) {
      const eventId = payload?.id;
      if (typeof eventId !== "string" || eventId.length === 0) return false;

      let network = payload?.event?.network ?? null;
      let seq = payload?.event?.sequenceNumber != null ? String(payload.event.sequenceNumber) : null;
      let blockNum = null;
      let blockHash = null;
      let reorgRemoved = 0;
      let logCount = 0;

      if (kind === "address-activity") {
        const activity = payload?.event?.activity ?? [];
        logCount = activity.length;
        if (activity.length > 0) {
          const parsedBlk = Number(activity[0].blockNum);
          blockNum = Number.isFinite(parsedBlk) ? parsedBlk : null;
          reorgRemoved = activity.some((a) => a?.log?.removed === true) ? 1 : 0;
        }
      } else if (kind === "graphql") {
        const block = payload?.event?.data?.block;
        blockNum = typeof block?.number === "number" ? block.number : null;
        blockHash = block?.hash ?? null;
        logCount = Array.isArray(block?.logs) ? block.logs.length : 0;
      }

      const result = insertStmt.run(
        eventId,
        payload?.webhookId ?? null,
        kind,
        network,
        seq,
        blockNum,
        blockHash,
        reorgRemoved,
        logCount,
        rawBodyString,
        new Date().toISOString()
      );
      return result.changes === 1;
    },
    totalCount() {
      return Number(countStmt.get().total);
    },
    close() {
      db.close();
    },
  };
}

function unpadAddress(topicHex) {
  if (typeof topicHex !== "string" || !topicHex.startsWith("0x") || topicHex.length !== 66) {
    return topicHex ?? "";
  }
  return `0x${topicHex.slice(26)}`;
}

function handleAddressActivity(payload) {
  const { network, activity = [] } = payload.event ?? {};
  for (const a of activity) {
    const removed = a.log?.removed === true;
    console.log(
      `[addr] ${network ?? "UNKNOWN"} blk=${a.blockNum} ${a.category} ${a.asset ?? ""} ` +
        `${a.value ?? ""} ${a.fromAddress} -> ${a.toAddress} tx=${a.hash}` +
        (removed ? " REMOVED(reorg)" : "")
    );
  }
}

function handleGraphql(payload) {
  const block = payload.event?.data?.block;
  const seq = payload.event?.sequenceNumber;
  if (!block) return;
  const logs = block.logs ?? [];
  if (logs.length === 0) {
    // Guard for blocks where block metadata is present but no logs matched
    console.log(`[gql-empty] blk=${block.number} hash=${block.hash} seq=${seq} (0 matching logs)`);
    return;
  }
  console.log(`[gql] blk=${block.number} hash=${block.hash} seq=${seq} logs=${logs.length}`);
  for (const l of logs) {
    const topic0 = l.topics?.[0]?.toLowerCase();
    const eventName = TOPIC_NAMES[topic0] ?? topic0 ?? "UnknownEvent";
    let extra = "";
    if (eventName === "SettlementExecuted") {
      const recipient = unpadAddress(l.topics?.[3]);
      extra = ` settlementBlockHash=${l.topics?.[1]} proofKey=${l.topics?.[2]} recipient=${recipient}`;
    } else if (eventName === "Transfer") {
      extra = ` from=${unpadAddress(l.topics?.[1])} to=${unpadAddress(l.topics?.[2])}`;
    }
    console.log(
      `  log#${l.index} event=${eventName} contract=${l.account?.address} tx=${l.transaction?.hash}${extra}`
    );
  }
}

const HANDLERS = {
  "address-activity": handleAddressActivity,
  graphql: handleGraphql,
};

export function createApp({
  keys = {
    "address-activity": process.env.ALCHEMY_SIGNING_KEY_ADDRESS_ACTIVITY,
    graphql: process.env.ALCHEMY_SIGNING_KEY_GRAPHQL,
  },
  store = null,
  ipPolicy = parseIpPolicy(process.env),
} = {}) {
  validateBootKeys(keys);
  const activeStore = store ?? openWebhookStore(DB_PATH);

  const app = express();
  app.disable("x-powered-by");
  // Only tailscaled (on loopback) can reach this listener, so trust its X-Forwarded-For
  // for logging the real sender address. Never widen this beyond loopback.
  app.set("trust proxy", "loopback");
  app.locals.webhookStore = activeStore;

  app.get("/healthz", (_req, res) => res.status(200).send("ok"));

  // express.raw keeps req.body as a Buffer (the exact bytes Alchemy signed).
  // Do NOT mount express.json() ahead of this route.
  app.post("/webhooks/:kind", express.raw({ type: "*/*", limit: "5mb" }), (req, res) => {
    const kind = req.params.kind;
    const key = keys[kind];
    if (!key || !HANDLERS[kind]) return res.sendStatus(404);

    const ip = clientIp(req);
    const allowlisted = ipPolicy.allowed.has(ip);
    if (ipPolicy.mode === "enforce" && !allowlisted) {
      console.warn(`[reject] source ${ip} not allowlisted on /webhooks/${kind}`);
      return res.sendStatus(403);
    }

    if (!Buffer.isBuffer(req.body) || !isValidSignature(req.body, req.get("x-alchemy-signature"), key)) {
      console.warn(`[reject] bad signature on /webhooks/${kind} from ${ip}`);
      return res.sendStatus(401);
    }

    if (ipPolicy.mode === "observe") {
      console.log(`[ip-observe] signed delivery on /webhooks/${kind} from ${ip} allowlisted=${allowlisted}`);
    }

    const rawString = req.body.toString("utf8");
    let payload;
    try {
      payload = JSON.parse(rawString);
    } catch {
      return res.sendStatus(400);
    }

    if (typeof payload?.id !== "string" || payload.id.length === 0) {
      return res.sendStatus(400);
    }

    // Persist first, ack second: Alchemy only retries on non-200, so a 200 sent before the
    // durable insert would lose the event if the insert failed. The insert is one synchronous
    // SQLite statement (sub-millisecond), so this does not slow the ack. Handlers stay async.
    let isFirst = false;
    try {
      isFirst = activeStore.recordIfFirstTime(kind, payload, rawString);
    } catch (err) {
      console.error(`[store-error] ${kind} ${payload.id}:`, err);
      return res.sendStatus(500); // Alchemy retries with backoff
    }
    res.sendStatus(200);

    if (!isFirst) {
      console.log(`[dup] ${payload.id} ignored`);
      return;
    }

    setImmediate(() => {
      try {
        HANDLERS[kind](payload);
      } catch (err) {
        console.error(`[handler-error] ${kind} ${payload.id}:`, err);
      }
    });
  });

  return app;
}

const KEYS = {
  "address-activity": process.env.ALCHEMY_SIGNING_KEY_ADDRESS_ACTIVITY,
  graphql: process.env.ALCHEMY_SIGNING_KEY_GRAPHQL,
};

let defaultApp = null;
try {
  defaultApp = createApp({ keys: KEYS });
} catch (err) {
  console.error(err.message);
  process.exit(1);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  defaultApp.listen(PORT, "127.0.0.1", () => {
    console.log(`listening on http://127.0.0.1:${PORT} (sqlite=${DB_PATH})`);
  });
}

export default defaultApp;
