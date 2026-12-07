/** Client-side Ford As-Built checksum & bitfield utilities for instant UI sync. */

export function hexToBytes(hex: string): number[] {
  const clean = hex.replace(/[\s\-_]+/g, "").toUpperCase();
  const bytes: number[] = [];
  for (let i = 0; i < clean.length; i += 2) {
    bytes.push(parseInt(clean.slice(i, i + 2), 16));
  }
  return bytes;
}

export function bytesToHex(bytes: number[]): string {
  return bytes.map((b) => b.toString(16).padStart(2, "0").toUpperCase()).join("");
}

export function calculateFordChecksum(blockLabel: string, dataHex: string): string {
  const parts = blockLabel.split("-");
  if (parts.length !== 3) return "??";
  const modId = parseInt(parts[0], 16);
  const block = parseInt(parts[1], 16);
  const line = parseInt(parts[2], 16);
  const dataBytes = hexToBytes(dataHex);
  const sum =
    ((modId >> 8) & 0xff) +
    (modId & 0xff) +
    (block & 0xff) +
    (line & 0xff) +
    dataBytes.reduce((acc, b) => acc + b, 0);
  return (sum & 0xff).toString(16).padStart(2, "0").toUpperCase();
}

export function formatAsBuiltGroups(dataHex: string, checksumHex: string): string[] {
  const full = (dataHex + checksumHex).toUpperCase();
  const groups: string[] = [];
  for (let i = 0; i < full.length; i += 4) {
    groups.push(full.slice(i, i + 4));
  }
  return groups;
}

function maskShift(mask: number): number {
  let shift = 0;
  let m = mask;
  while (m > 0 && (m & 1) === 0) {
    m >>= 1;
    shift += 1;
  }
  return shift;
}

export function decodeBitfield(dataHex: string, byteIndex: number, mask: number): number {
  const bytes = hexToBytes(dataHex);
  if (byteIndex < 0 || byteIndex >= bytes.length) return 0;
  return (bytes[byteIndex] & mask) >> maskShift(mask);
}

export function encodeBitfield(
  dataHex: string,
  byteIndex: number,
  mask: number,
  value: number
): string {
  const bytes = hexToBytes(dataHex);
  if (byteIndex < 0 || byteIndex >= bytes.length) return dataHex;
  const shift = maskShift(mask);
  bytes[byteIndex] = (bytes[byteIndex] & (~mask & 0xff)) | ((value << shift) & mask);
  return bytesToHex(bytes);
}
