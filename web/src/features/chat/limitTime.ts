const MINUTE_MS = 60_000;
const HOUR_MINUTES = 60;
const DAY_MINUTES = 24 * HOUR_MINUTES;
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

/** "22:23" today, otherwise with the weekday: "Mon 22:23". */
export function limitClock(until: Date, now: Date): string {
  const time = `${pad(until.getHours())}:${pad(until.getMinutes())}`;
  return until.toDateString() === now.toDateString() ? time : `${WEEKDAYS[until.getDay()]} ${time}`;
}

/** How long is left, rounded up to a minute: "2 d 3 h", "1 h 12 min", "4 min". */
export function limitLeft(until: Date, now: Date): string {
  const minutes = Math.max(1, Math.ceil((until.getTime() - now.getTime()) / MINUTE_MS));
  const days = Math.floor(minutes / DAY_MINUTES);
  const hours = Math.floor((minutes % DAY_MINUTES) / HOUR_MINUTES);
  const rest = minutes % HOUR_MINUTES;
  if (days) return hours ? `${days} d ${hours} h` : `${days} d`;
  if (hours) return rest ? `${hours} h ${rest} min` : `${hours} h`;
  return `${rest} min`;
}

export function creditsLabel(count: number): string {
  return count === 1 ? "1 reset credit" : `${count} reset credits`;
}
