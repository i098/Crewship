// Time zone follow: the zone of the nearest reference city to the shared fix. The offline table keeps the fix on
// the host (no lookup service) at the cost of precision: near a zone border or far from every city the zone can
// be wrong, so a fix more than ZONE_MAX_M from every city gives no zone and times use the home zone.
// shortcut: nearest-city table, not zone polygons; swap in a boundary dataset when border errors matter.
import { metersBetween, type LocationPoint } from "./quiet-places.ts";

const ZONE_MAX_M = 400_000;
// [latitude, longitude, IANA zone]
const CITIES: readonly [number, number, string][] = [
  [37.77, -122.42, "America/Los_Angeles"], [47.61, -122.33, "America/Los_Angeles"], [34.05, -118.24, "America/Los_Angeles"],
  [39.74, -104.99, "America/Denver"], [33.45, -112.07, "America/Phoenix"], [41.88, -87.63, "America/Chicago"],
  [29.76, -95.37, "America/Chicago"], [32.78, -96.8, "America/Chicago"], [40.71, -74.01, "America/New_York"],
  [42.36, -71.06, "America/New_York"], [38.91, -77.04, "America/New_York"], [25.76, -80.19, "America/New_York"],
  [33.75, -84.39, "America/New_York"], [43.65, -79.38, "America/Toronto"], [49.28, -123.12, "America/Vancouver"],
  [61.22, -149.9, "America/Anchorage"], [21.31, -157.86, "Pacific/Honolulu"], [19.43, -99.13, "America/Mexico_City"],
  [-23.55, -46.63, "America/Sao_Paulo"], [-34.6, -58.38, "America/Argentina/Buenos_Aires"], [4.71, -74.07, "America/Bogota"],
  [51.51, -0.13, "Europe/London"], [48.86, 2.35, "Europe/Paris"], [52.52, 13.4, "Europe/Berlin"], [41.9, 12.5, "Europe/Rome"],
  [40.42, -3.7, "Europe/Madrid"], [38.72, -9.14, "Europe/Lisbon"], [53.35, -6.26, "Europe/Dublin"], [59.33, 18.07, "Europe/Stockholm"],
  [55.76, 37.62, "Europe/Moscow"], [41.01, 28.98, "Europe/Istanbul"], [37.98, 23.73, "Europe/Athens"], [30.04, 31.24, "Africa/Cairo"],
  [6.52, 3.38, "Africa/Lagos"], [-26.2, 28.05, "Africa/Johannesburg"], [-1.29, 36.82, "Africa/Nairobi"], [25.2, 55.27, "Asia/Dubai"],
  [28.61, 77.21, "Asia/Kolkata"], [19.08, 72.88, "Asia/Kolkata"], [23.81, 90.41, "Asia/Dhaka"], [13.76, 100.5, "Asia/Bangkok"],
  [1.35, 103.82, "Asia/Singapore"], [22.32, 114.17, "Asia/Hong_Kong"], [31.23, 121.47, "Asia/Shanghai"], [39.9, 116.4, "Asia/Shanghai"],
  [37.57, 126.98, "Asia/Seoul"], [35.68, 139.69, "Asia/Tokyo"], [-33.87, 151.21, "Australia/Sydney"], [-31.95, 115.86, "Australia/Perth"],
  [-36.85, 174.76, "Pacific/Auckland"],
];

export function zoneFor(loc: LocationPoint): string | undefined {
  let best: { zone: string; m: number } | undefined;
  for (const [latitude, longitude, zone] of CITIES) {
    const m = metersBetween(loc, { latitude, longitude });
    if (m <= ZONE_MAX_M && (!best || m < best.m)) best = { zone, m };
  }
  return best?.zone;
}

export const HOME_ZONE = (() => {
  const zone = process.env.FM_IMESSAGE_HOME_ZONE || "America/Los_Angeles";
  try {
    return new Intl.DateTimeFormat("en-US", { timeZone: zone }).resolvedOptions().timeZone;
  } catch {
    return "America/Los_Angeles";
  }
})();

export function clockIn(ms: number, zone = HOME_ZONE, includeDate = false): string {
  return new Date(ms).toLocaleString("en-US", {
    ...(includeDate ? { month: "short", day: "numeric" } : {}),
    timeZone: zone, hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });
}
