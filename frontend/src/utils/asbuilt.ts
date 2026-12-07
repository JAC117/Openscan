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
  const parts = blockLabel.trim().toUpperCase().split("-");
  if (parts.length !== 3) return "??";
  const cleanData = dataHex.replace(/[\s\-_]+/g, "").toUpperCase();
  const s = `0${parts[0]}${parts[1]}${parts[2]}${cleanData}`.slice(0, 18);
  let sum = 0;
  for (let i = 0; i < s.length; i += 2) {
    sum += parseInt(s.slice(i, i + 2), 16);
  }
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
