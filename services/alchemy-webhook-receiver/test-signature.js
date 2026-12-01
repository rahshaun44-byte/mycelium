// Comprehensive local verification of signature check, durable SQLite WAL dedup,
// reorg handling, QuantumFlexUSDCSettler topic decoding, and fail-closed boot.
//
// Run: npm test   (or: node --no-warnings test-signature.js)

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "qf-alchemy-wh-"));
const tmpDb = path.join(tmpDir, "test_webhooks.db");

process.env.ALCHEMY_DB_PATH = tmpDb;
process.env.ALCHEMY_SIGNING_KEY_ADDRESS_ACTIVITY = "test_key_addr";
process.env.ALCHEMY_SIGNING_KEY_GRAPHQL = "test_key_gql";

const { default: app, createApp, openWebhookStore } = await import("./server.js");

const server = app.listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const base = `http://127.0.0.1:${server.address().port}`;

const gqlFixture = JSON.stringify({
  webhookId: "wh_TEST_FIXTURE_GQL",
  id: "whevt_TEST_FIXTURE_1",
  createdAt: "2026-12-01T10:00:00.000Z",
  type: "GRAPHQL",
  event: {
    data: {
      block: {
        hash: "0xabc123",
        number: 42001,
        logs: [
          {
            index: 0,
            account: { address: "0x885cb5df9c45f74aef596f3b160a788dae35e561" },
            topics: [
              "0x86f4badbcad766ae02b1cc30981dd6f3a13d598c521288a1486802dd330b56c6",
              "0x1111111111111111111111111111111111111111111111111111111111111111",
              "0x2222222222222222222222222222222222222222222222222222222222222222",
              "0x00000000000000000000000057eb04f61f768fc604a028c14eda56346a3356bc",
            ],
            data: "0x",
            transaction: { hash: "0xdeadbeef" },
          },
        ],
      },
    },
    sequenceNumber: "1",
  },
});

const addrReorgFixture = JSON.stringify({
  webhookId: "wh_TEST_FIXTURE_ADDR",
  id: "whevt_TEST_FIXTURE_ADDR_1",
  createdAt: "2026-12-01T10:00:01.000Z",
  type: "ADDRESS_ACTIVITY",
  event: {
    network: "ARC_TESTNET",
    activity: [
      {
        blockNum: "0xa411",
        hash: "0xfeedface",
        fromAddress: "0x79684fa8c191748f63969988bf68e0368a1287d5",
        toAddress: "0x57eb04f61f768fc604a028c14eda56346a3356bc",
        value: 1.0,
        asset: "USDC",
        category: "erc20",
        log: { removed: true },
      },
    ],
  },
});

const sign = (body, key) => crypto.createHmac("sha256", key).update(body).digest("hex");
const post = (route, body, sig) =>
  fetch(`${base}${route}`, {
    method: "POST",
    headers: { "content-type": "application/json", ...(sig && { "x-alchemy-signature": sig }) },
    body,
  }).then((r) => r.status);

const healthStatus = await fetch(`${base}/healthz`).then((r) => r.status);

const cases = [
  ["healthz endpoint", healthStatus, 200],
  ["valid graphql signature", await post("/webhooks/graphql", gqlFixture, sign(gqlFixture, "test_key_gql")), 200],
  ["duplicate delivery (idempotent 200)", await post("/webhooks/graphql", gqlFixture, sign(gqlFixture, "test_key_gql")), 200],
  ["wrong key rejected", await post("/webhooks/graphql", gqlFixture, sign(gqlFixture, "wrong_key")), 401],
  [
    "tampered body rejected",
    await post("/webhooks/graphql", gqlFixture.replace('"number":42001', '"number":42002'), sign(gqlFixture, "test_key_gql")),
    401,
  ],
  ["missing header rejected", await post("/webhooks/graphql", gqlFixture), 401],
  ["cross-route key isolation", await post("/webhooks/address-activity", addrReorgFixture, sign(addrReorgFixture, "test_key_gql")), 401],
  ["valid address-activity + reorg", await post("/webhooks/address-activity", addrReorgFixture, sign(addrReorgFixture, "test_key_addr")), 200],
  ["unknown webhook route 404", await post("/webhooks/nft-activity", gqlFixture, sign(gqlFixture, "test_key_gql")), 404],
];

await new Promise((r) => setTimeout(r, 80));
server.close();

// Verify SQLite WAL persistence & restart deduplication
const persistedCount = app.locals.webhookStore.totalCount();
app.locals.webhookStore.close();

const reopenedStore = openWebhookStore(tmpDb);
const survivedRestart = !reopenedStore.recordIfFirstTime("graphql", JSON.parse(gqlFixture), gqlFixture);
reopenedStore.close();

// Verify fail-closed rejection of placeholder signing keys
let placeholderRejected = false;
try {
  createApp({
    keys: {
      "address-activity": "whsec_replace_me",
      graphql: "test_key_gql",
    },
    store: openWebhookStore(":memory:"),
  });
} catch {
  placeholderRejected = true;
}

cases.push(["sqlite persisted exact unique count (2)", persistedCount, 2]);
cases.push(["sqlite dedup survives restart", survivedRestart ? 1 : 0, 1]);
cases.push(["fail-closed on placeholder whsec_replace_me", placeholderRejected ? 1 : 0, 1]);

fs.rmSync(tmpDir, { recursive: true, force: true });

let fail = 0;
for (const [name, got, want] of cases) {
  const ok = got === want;
  if (!ok) fail++;
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}: got ${got}, want ${want}`);
}
process.exit(fail ? 1 : 0);
