/**
 * WebCrypto AES-256-GCM DEK/KEK encrypted IndexedDB offline queue (Blueprint §8.1 + Erratum #7).
 * - Device-scoped AES-256-GCM Data Encryption Key (DEK) encrypts queued offline events.
 * - Dual-slot wrapped DEK:
 *   Slot 1: KEK derived via PBKDF2-SHA256 from user password / WebAuthn PRF secret.
 *   Slot 2: KEK derived from a printable 256-bit Recovery Key so password resets NEVER orphan records.
 * - Idle lock (30 min) zeroizes the in-memory DEK without wiping queued IndexedDB ciphertext.
 */

export interface OfflineLedgerPayload {
  id: string;
  facility_id: string;
  medicine_id: string;
  batch_id: string | null;
  movement_type: "DISPENSE" | "RECEIPT" | "ADJUSTMENT";
  quantity_delta_base: number;
  reference_id: string;
  client_occurred_at: string;
  idempotency_key: string;
}

interface WrappedSlot {
  saltB64: string;
  ivB64: string;
  wrappedDekB64: string;
}

interface EncryptedRecord {
  id: string;
  ivB64: string;
  ciphertextB64: string;
}

const DB_NAME = "aushadhipulse_offline_v1";
const STORE_KEYS = "dek_slots";
const STORE_QUEUE = "queued_events";

function toB64(buf: ArrayBuffer | Uint8Array): string {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let bin = "";
  bytes.forEach((b) => {
    bin += String.fromCharCode(b);
  });
  return btoa(bin);
}

function fromB64(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_KEYS)) db.createObjectStore(STORE_KEYS);
      if (!db.objectStoreNames.contains(STORE_QUEUE)) {
        db.createObjectStore(STORE_QUEUE, { keyPath: "id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function deriveKek(secret: string, salt: Uint8Array): Promise<CryptoKey> {
  const enc = new TextEncoder().encode(secret);
  const baseKey = await crypto.subtle.importKey("raw", enc, "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt: salt.buffer as ArrayBuffer, iterations: 120000, hash: "SHA-256" },
    baseKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["wrapKey", "unwrapKey"]
  );
}

async function wrapDekWithSecret(dek: CryptoKey, secret: string): Promise<WrappedSlot> {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const kek = await deriveKek(secret, salt);
  const wrapped = await crypto.subtle.wrapKey("raw", dek, kek, { name: "AES-GCM", iv });
  return { saltB64: toB64(salt), ivB64: toB64(iv), wrappedDekB64: toB64(wrapped) };
}

async function unwrapDekWithSecret(slot: WrappedSlot, secret: string): Promise<CryptoKey> {
  const salt = fromB64(slot.saltB64);
  const iv = fromB64(slot.ivB64);
  const wrapped = fromB64(slot.wrappedDekB64);
  const kek = await deriveKek(secret, salt);
  return crypto.subtle.unwrapKey(
    "raw",
    wrapped.buffer as ArrayBuffer,
    kek,
    { name: "AES-GCM", iv: iv.buffer as ArrayBuffer },
    { name: "AES-GCM", length: 256 },
    true,
    ["encrypt", "decrypt"]
  );
}

async function idbGet<T>(db: IDBDatabase, store: string, key: string): Promise<T | undefined> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readonly");
    const req = tx.objectStore(store).get(key);
    req.onsuccess = () => resolve(req.result as T | undefined);
    req.onerror = () => reject(req.error);
  });
}

async function idbPut(db: IDBDatabase, store: string, val: unknown, key?: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readwrite");
    const os = tx.objectStore(store);
    if (key !== undefined) os.put(val, key);
    else os.put(val);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export class EncryptedOfflineQueue {
  private activeDek: CryptoKey | null = null;
  private lastActivityMs = Date.now();
  private readonly idleTimeoutMs = 30 * 60 * 1000;

  isUnlocked(): boolean {
    if (this.activeDek !== null && Date.now() - this.lastActivityMs > this.idleTimeoutMs) {
      this.lock();
    }
    return this.activeDek !== null;
  }

  lock(): void {
    // Zeroize in-memory handle without deleting ciphertext in IndexedDB
    this.activeDek = null;
  }

  async initializeOrUnlock(passwordSecret: string): Promise<{ recoveryKey: string | null }> {
    const db = await openDb();
    const slot1 = await idbGet<WrappedSlot>(db, STORE_KEYS, "slot_password");
    if (!slot1) {
      const dek = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, true, [
        "encrypt",
        "decrypt"
      ]);
      const recoveryBytes = crypto.getRandomValues(new Uint8Array(32));
      const recoveryKey = toB64(recoveryBytes);
      const wrappedPw = await wrapDekWithSecret(dek, passwordSecret);
      const wrappedRec = await wrapDekWithSecret(dek, recoveryKey);
      await idbPut(db, STORE_KEYS, wrappedPw, "slot_password");
      await idbPut(db, STORE_KEYS, wrappedRec, "slot_recovery");
      this.activeDek = dek;
      this.lastActivityMs = Date.now();
      return { recoveryKey };
    }
    this.activeDek = await unwrapDekWithSecret(slot1, passwordSecret);
    this.lastActivityMs = Date.now();
    return { recoveryKey: null };
  }

  async unlockWithRecoveryKeyAndRewrap(
    recoveryKey: string,
    newPasswordSecret: string
  ): Promise<void> {
    const db = await openDb();
    const slotRec = await idbGet<WrappedSlot>(db, STORE_KEYS, "slot_recovery");
    if (!slotRec) throw new Error("No recovery slot found on this device.");
    const dek = await unwrapDekWithSecret(slotRec, recoveryKey);
    const rewrappedPw = await wrapDekWithSecret(dek, newPasswordSecret);
    await idbPut(db, STORE_KEYS, rewrappedPw, "slot_password");
    this.activeDek = dek;
    this.lastActivityMs = Date.now();
  }

  async enqueue(payload: OfflineLedgerPayload): Promise<void> {
    if (!this.isUnlocked() || !this.activeDek) {
      throw new Error("Offline queue is locked; authenticate to unlock DEK.");
    }
    this.lastActivityMs = Date.now();
    const db = await openDb();
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const plaintext = new TextEncoder().encode(JSON.stringify(payload));
    const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, this.activeDek, plaintext);
    const rec: EncryptedRecord = {
      id: payload.id,
      ivB64: toB64(iv),
      ciphertextB64: toB64(ct)
    };
    await idbPut(db, STORE_QUEUE, rec);
  }

  async countQueued(): Promise<number> {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_QUEUE, "readonly");
      const req = tx.objectStore(STORE_QUEUE).count();
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async drainDecrypted(): Promise<OfflineLedgerPayload[]> {
    if (!this.isUnlocked() || !this.activeDek) {
      throw new Error("Offline queue locked.");
    }
    const dek = this.activeDek;
    const db = await openDb();
    const rows = await new Promise<EncryptedRecord[]>((resolve, reject) => {
      const tx = db.transaction(STORE_QUEUE, "readonly");
      const req = tx.objectStore(STORE_QUEUE).getAll();
      req.onsuccess = () => resolve(req.result as EncryptedRecord[]);
      req.onerror = () => reject(req.error);
    });
    const out: OfflineLedgerPayload[] = [];
    for (const r of rows) {
      const iv = fromB64(r.ivB64);
      const ct = fromB64(r.ciphertextB64);
      const pt = await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: iv.buffer as ArrayBuffer },
        dek,
        ct.buffer as ArrayBuffer
      );
      out.push(JSON.parse(new TextDecoder().decode(pt)) as OfflineLedgerPayload);
    }
    return out;
  }

  async removeById(id: string): Promise<void> {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_QUEUE, "readwrite");
      tx.objectStore(STORE_QUEUE).delete(id);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }
}

export const offlineQueue = new EncryptedOfflineQueue();
