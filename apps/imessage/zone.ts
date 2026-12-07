// The time zone that every time sent to the owner is shown in: the zone of his shared location while he travels,
// the home zone when the location is unknown, too old or unreadable. It changes only how a time is shown;
// a stored trigger time stays the same instant. Coordinates stay in memory for one lookup; only the zone name is kept.

type Fix = { latitude: number; longitude: number };
export type ZoneLookup = (lat: number, lon: number) => string | Promise<string>;

// tz-lookup is installed beside the bridge (blueprint/ansible/tasks/imessage.yml); without it the home zone stays.
export const tzLookup: ZoneLookup = async (lat, lon) => (await import("tz-lookup")).default(lat, lon);

export const DEFAULT_HOME_ZONE = "America/Los_Angeles";
export const HYSTERESIS_MS = 600_000; // a zone other than the shown one must be read again this long after its first read

export class ZoneFollower {
  private shown: string;
  private other?: { zone: string; since: number };

  constructor(private home: string, private read: () => Promise<Fix | undefined>, private lookup: ZoneLookup = tzLookup, private hysteresisMs = HYSTERESIS_MS) {
    this.shown = home;
  }

  get zone() { return this.shown; }

  // One read of the location; the shown zone changes only on a second read of the same other zone, HYSTERESIS_MS later.
  async refresh(now = Date.now()): Promise<string> {
    let seen = this.home;
    try {
      const fix = await this.read();
      if (fix) seen = await this.lookup(fix.latitude, fix.longitude);
    } catch { /* an unreadable location or a missing library reads as unknown */ }
    if (seen === this.shown) this.other = undefined;
    else if (this.other?.zone === seen && now - this.other.since >= this.hysteresisMs) { this.shown = seen; this.other = undefined; }
    else if (this.other?.zone !== seen) this.other = { zone: seen, since: now };
    return this.shown;
  }
}

// "4:51 PM PST": the time in the zone, with the zone's short name next to it.
export const zoned = (ms: number, zone: string) =>
  new Date(ms).toLocaleTimeString("en-US", { timeZone: zone, hour: "numeric", minute: "2-digit", timeZoneName: "short" });
