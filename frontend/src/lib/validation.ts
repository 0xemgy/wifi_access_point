// Client-side mirrors of the backend rules (backend/wap/core/validate.py). The server stays authoritative.

export function ssidProblem(ssid: string): string | null {
  if (ssid === "") return "SSID must not be empty.";
  if (new TextEncoder().encode(ssid).length > 32) return "SSID must be at most 32 bytes (UTF-8).";
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(ssid)) return "SSID must not contain control characters.";
  return null;
}

export function passphraseProblem(passphrase: string): string | null {
  if (passphrase.length < 8 || passphrase.length > 63) return "Password must be 8 to 63 characters long.";
  if (!/^[\x20-\x7e]*$/.test(passphrase)) {
    return "Password may only contain printable ASCII characters (no umlauts).";
  }
  return null;
}
