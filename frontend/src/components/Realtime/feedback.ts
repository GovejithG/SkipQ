import type { OrderView } from "./stream";
import { formatEscPos, type PrintKind } from "./receipt";

type ThermalCharacteristic = {
  properties: { write?: boolean; writeWithoutResponse?: boolean };
  writeValueWithResponse?: (data: Uint8Array) => Promise<void>;
  writeValueWithoutResponse?: (data: Uint8Array) => Promise<void>;
};
type Gatt = {
  connected: boolean;
  connect: () => Promise<Gatt>;
  getPrimaryService: (uuid: string) => Promise<{
    getCharacteristic: (uuid: string) => Promise<ThermalCharacteristic>;
  }>;
};
type Bluetooth = {
  requestDevice: (options: { filters: { services: string[] }[] }) => Promise<{ gatt?: Gatt }>;
};

export type ThermalProfile = { service: string; characteristic: string };
export type ThermalPrinter = (order: OrderView, kind?: PrintKind) => Promise<void>;
export const SCREEN_RECEIPT = "The receipt is still available on screen.";

export async function pairPrinter(profile: ThermalProfile): Promise<ThermalPrinter> {
  const bluetooth = (navigator as Navigator & { bluetooth?: Bluetooth }).bluetooth;
  if (!bluetooth) throw new Error("Bluetooth printing is unavailable in this browser.");
  const device = await bluetooth.requestDevice({ filters: [{ services: [profile.service] }] });
  const gatt = device.gatt;
  if (!gatt) throw new Error("This device does not expose a Bluetooth printer.");
  const server = await gatt.connect();
  const service = await server.getPrimaryService(profile.service);
  const characteristic = await service.getCharacteristic(profile.characteristic);
  const writer = characteristic.properties.write && characteristic.writeValueWithResponse
    ? characteristic.writeValueWithResponse
    : characteristic.properties.writeWithoutResponse ? characteristic.writeValueWithoutResponse : undefined;
  if (!writer) throw new Error("The printer characteristic cannot accept receipts.");

  return async (order, kind) => {
    if (!gatt.connected) throw new Error("The printer disconnected.");
    const payload = formatEscPos(order, kind);
    for (let index = 0; index < payload.length; index += 20) {
      await writer.call(characteristic, payload.slice(index, index + 20));
    }
  };
}

export class Chime {
  private context?: AudioContext;

  async enable() {
    if (typeof AudioContext === "undefined") return false;
    try {
      this.context ??= new AudioContext();
      if (this.context.state === "suspended") await this.context.resume();
      return this.context.state === "running";
    } catch {
      return false;
    }
  }

  play(kind: "paid" | "ready") {
    const context = this.context;
    if (context?.state !== "running") return false;
    try {
      const frequencies = kind === "ready" ? [622, 831] : [523, 660];
      frequencies.forEach((frequency, index) => {
        const start = context.currentTime + index * 0.13;
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.06, start);
        gain.gain.exponentialRampToValueAtTime(0.001, start + 0.12);
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(start);
        oscillator.stop(start + 0.13);
        oscillator.onended = () => {
          oscillator.disconnect();
          gain.disconnect();
        };
      });
      return true;
    } catch {
      return false;
    }
  }

  close() {
    if (this.context && this.context.state !== "closed") {
      void this.context.close().catch(() => {});
    }
    this.context = undefined;
  }
}
