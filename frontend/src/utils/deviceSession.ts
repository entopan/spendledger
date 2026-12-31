/**
 * Device- and app-window-bound session helpers.
 *
 * - `device_id` lives in `localStorage` so each browser/device has a stable cryptographic identity.
 * - `session_proof` lives strictly in `sessionStorage` (never `localStorage` or a cookie), so it
 *   survives page reloads while the app/browser stays open and is automatically cleared when the
 *   app/tabs close or the device reboots.
 * - While at least one SpendLedger tab is open on the same device, `BroadcastChannel` lets newly
 *   opened tabs inherit the live `session_proof` seamlessly and synchronizes manual sign-out.
 */

const DEVICE_ID_STORAGE_KEY = 'spendledger:device_id';
const SESSION_PROOF_STORAGE_KEY = 'spendledger:session_proof';
const SESSION_CHANNEL_NAME = 'spendledger:device-session';

let memoryDeviceId = '';
let memorySessionProof = '';

type SessionChannelMessage =
  | { type: 'request_proof'; deviceId: string }
  | { type: 'provide_proof'; deviceId: string; proof: string }
  | { type: 'signed_out'; deviceId: string };

function generateDeviceId(): string {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return `dev_${crypto.randomUUID().replace(/-/g, '')}`;
    }
    if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
      return `dev_${hex}`;
    }
  } catch {
    // fallback below
  }
  return `dev_${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;
}

export function getOrCreateDeviceId(): string {
  if (memoryDeviceId) return memoryDeviceId;
  try {
    const existing = window.localStorage.getItem(DEVICE_ID_STORAGE_KEY)?.trim();
    if (existing && existing.length >= 8) {
      memoryDeviceId = existing;
      return existing;
    }
  } catch {
    // ignore storage errors
  }

  const fresh = generateDeviceId();
  memoryDeviceId = fresh;
  try {
    window.localStorage.setItem(DEVICE_ID_STORAGE_KEY, fresh);
  } catch {
    // ignore storage errors
  }
  return fresh;
}

export function getSessionProof(): string {
  try {
    const stored = window.sessionStorage.getItem(SESSION_PROOF_STORAGE_KEY)?.trim() ?? '';
    if (stored) {
      memorySessionProof = stored;
      return stored;
    }
  } catch {
    // fall back to in-memory copy
  }
  return memorySessionProof;
}

export function setSessionProof(proof: string | null | undefined): void {
  const clean = (proof ?? '').trim();
  memorySessionProof = clean;
  try {
    if (clean) {
      window.sessionStorage.setItem(SESSION_PROOF_STORAGE_KEY, clean);
    } else {
      window.sessionStorage.removeItem(SESSION_PROOF_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function clearSessionProof(): void {
  setSessionProof('');
}

export function hydrateSessionProofFromOpenTabs(timeoutMs = 120): Promise<string> {
  const existing = getSessionProof();
  if (existing) {
    return Promise.resolve(existing);
  }
  if (typeof window === 'undefined' || typeof BroadcastChannel === 'undefined') {
    return Promise.resolve('');
  }

  const deviceId = getOrCreateDeviceId();
  return new Promise((resolve) => {
    let settled = false;
    let channel: BroadcastChannel | null = null;
    let timer: number | null = null;

    const finish = (proof: string) => {
      if (settled) return;
      settled = true;
      if (timer !== null) window.clearTimeout(timer);
      try {
        channel?.close();
      } catch {
        // ignore close error
      }
      if (proof) {
        setSessionProof(proof);
      }
      resolve(proof);
    };

    try {
      channel = new BroadcastChannel(SESSION_CHANNEL_NAME);
      channel.onmessage = (event: MessageEvent<SessionChannelMessage>) => {
        const msg = event.data;
        if (
          msg &&
          msg.type === 'provide_proof' &&
          msg.deviceId === deviceId &&
          typeof msg.proof === 'string' &&
          msg.proof.trim()
        ) {
          finish(msg.proof.trim());
        }
      };
      channel.postMessage({ type: 'request_proof', deviceId } satisfies SessionChannelMessage);
      timer = window.setTimeout(() => finish(''), timeoutMs);
    } catch {
      finish('');
    }
  });
}

export function subscribeDeviceSessionChannel(onRemoteSignOut: () => void): () => void {
  if (typeof window === 'undefined' || typeof BroadcastChannel === 'undefined') {
    return () => {};
  }
  const deviceId = getOrCreateDeviceId();
  let channel: BroadcastChannel | null = null;
  try {
    channel = new BroadcastChannel(SESSION_CHANNEL_NAME);
    channel.onmessage = (event: MessageEvent<SessionChannelMessage>) => {
      const msg = event.data;
      if (!msg || msg.deviceId !== deviceId) return;

      if (msg.type === 'request_proof') {
        const liveProof = getSessionProof();
        if (liveProof) {
          channel?.postMessage({
            type: 'provide_proof',
            deviceId,
            proof: liveProof,
          } satisfies SessionChannelMessage);
        }
      } else if (msg.type === 'signed_out') {
        clearSessionProof();
        onRemoteSignOut();
      }
    };
  } catch {
    return () => {};
  }

  return () => {
    try {
      channel?.close();
    } catch {
      // ignore
    }
  };
}

export function broadcastDeviceSignOut(): void {
  clearSessionProof();
  if (typeof window === 'undefined' || typeof BroadcastChannel === 'undefined') {
    return;
  }
  const deviceId = getOrCreateDeviceId();
  try {
    const channel = new BroadcastChannel(SESSION_CHANNEL_NAME);
    channel.postMessage({ type: 'signed_out', deviceId } satisfies SessionChannelMessage);
    channel.close();
  } catch {
    // ignore
  }
}
