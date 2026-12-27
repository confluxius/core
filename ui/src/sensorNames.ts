/** Names of sensors in a report. Tasmota names a sensor by its chip (`DS18B20-1`), but a Bluetooth
 * sensor by a part of its MAC address or by the name a person gave it. Those become `sensor_1`. */

const POINT = /^(.+)_(?:temperature|humidity|pressure)$/;
/** The chips as Tasmota writes them. Only these stay: a name that merely looks like one (`anna1`,
 * `atc123456`) may be a person or a part of a MAC address. A chip missing here only becomes a number. */
const CHIPS = new Set([
  "aht1x", "aht2x", "am2301", "am2320", "analog", "bme280", "bme680", "bme688", "bmp085", "bmp180", "bmp280", "bmp388", "bmp390",
  "chirp", "dht11", "dht12", "dht22", "dps310", "ds1822", "ds18b20", "ds18s20", "ds3231", "ens210", "esp32", "hdc1080", "hdc2010",
  "hp303b", "htu21", "hyt271", "hyt221", "hyt939", "lm75ad", "lmt01", "lps25hb", "lps35hw", "max31850", "max31855", "max31865",
  "max6675", "mcp9808", "mhz19b", "mlx90614", "mpu6050", "ms5611", "qmp6988", "scd30", "scd40", "scd41", "senseair", "shtc1", "shtc3",
  "sht1x", "sht3x", "sht4x", "si7006", "si7013", "si7020", "si7021", "spl06", "tmp117",
]);
/** What Tasmota adds to a chip that is there more than once: a number, or the address on the bus. */
const COUNTED = /_(?:\d{1,2}|(?:0x)?[0-9a-f]{2})$/;

/** The sensors among the points of a device whose names say more than the chip. */
export function privateSensors(plugin: string, points: readonly string[]): string[] {
  if (plugin !== "tasmota") return [];
  const names = points.map((point) => POINT.exec(point)?.[1]).filter((name) => name !== undefined);
  return [...new Set(names)].filter((name) => !CHIPS.has(name.replace(COUNTED, "")));
}

/** `text` with each of these sensors under a number, as a point (`atc_a1b2c3_…`) and in a path of
 * the device (`ATC-a1b2c3`), where other characters may stand for the underscore. */
export function hideSensors(text: string, sensors: readonly string[]): string {
  let out = text;
  for (const [at, name] of sensors.entries()) {
    const parts = name.split("_").map((part) => part.replaceAll(/[^\p{L}\p{N}]/gu, String.raw`\$&`));
    const sensor = parts.join(String.raw`[^\p{L}\p{N}]+`);
    const whole = String.raw`(?<![\p{L}\p{N}_])${sensor}(?![\p{L}\p{N}])`;
    out = out.replaceAll(new RegExp(whole, "giu"), `sensor_${at + 1}`);
  }
  return out;
}
